"""«Сынып» орталығы: оқушы компьютерлері (агенттер) мен мұғалім пульті осы жерде түйіседі.

Агент — әр оқушы компьютерінде екеу:
  user — оқушының сессиясында: экран суреті, бұғаттау экраны, хабарлама, сілтеме, ойындарды жабу;
  sys  — SYSTEM ретінде: сайттарды бұғаттау (hosts), өшіру/қайта қосу.
Пульт — браузердегі бет (/), WebSocket арқылы.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import time
from datetime import datetime
from urllib.parse import unquote, urlparse

from aiohttp import WSMsgType, web

from synyp import wol
from synyp.classroom import ClassroomMixin, clean_domains
from synyp.auth import agent_proof, hub_sign, new_nonce, same, sign
from synyp.files import safe_extract

log = logging.getLogger(__name__)
STATIC = os.path.join(os.path.dirname(__file__), "static")
COOKIE = "synyp"
MAX_TEXT = 500
MAX_SEND = 100 * 1024 * 1024
MAX_COLLECT = 210 * 1024 * 1024
BROWSERS = ["chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "browser.exe", "brave.exe", "iexplore.exe"]


BUTTONS = ("left", "right", "middle")
MODS = ("ctrl", "shift", "alt", "win")


def clean_input(ev) -> dict | None:
    """Пульттен келген тінтуір/пернетақта оқиғасын тексеріп, тек рұқсат етілген өрістерді қалдырады."""
    if not isinstance(ev, dict):
        return None
    k = ev.get("k")
    try:
        if k in ("move", "down", "up"):
            x, y = (min(1.0, max(0.0, float(ev.get(n)))) for n in ("x", "y"))
            if k == "move":
                return {"k": k, "x": x, "y": y}
            if ev.get("b") not in BUTTONS:
                return None
            return {"k": k, "b": ev["b"], "x": x, "y": y}
        if k == "wheel":
            return {"k": k, "d": max(-10, min(10, int(ev.get("d", 0))))}
        if k == "text":
            text = str(ev.get("s", ""))[:32]
            return {"k": k, "s": text} if text else None
        if k == "key":
            vk = int(ev.get("vk", 0))
            if not 1 <= vk <= 254:
                return None
            mods = [m for m in ev.get("mods", []) if m in MODS] if isinstance(ev.get("mods"), list) else []
            return {"k": k, "vk": vk, "mods": mods}
    except (TypeError, ValueError):
        return None
    return None


class Hub(ClassroomMixin):
    def __init__(self, store, token: str, admin_password: str = "", wake=wol.wake, local_trust: bool = False,
                 brand=None, collect_dir: str = "", caster=None, log_dir: str = "", hub_seed: str | None = None,
                 cert_fp: str = ""):
        self.store, self.token, self.admin, self.wake = store, token, admin_password, wake
        self.local_trust = local_trust  # мұғалім компьютерінің өзінен (127.0.0.1) құпиясөзсіз кіру
        # мұғалімнің жеке кілті (оқушы компьютерлерінде жоқ) және TLS сертификатының ізі
        self.hub_seed = hub_seed or hashlib.sha256(("synyp-test-seed|" + (token or "")).encode()).hexdigest()
        self.cert_fp = cert_fp
        self.fails: dict[str, list[float]] = {}
        self.login_delay = 0.5
        self.collect_dir = collect_dir or os.path.join(tempfile.gettempdir(), "synyp-collect")
        self.outbox: dict[str, dict] = {}       # мұғалім жіберген файлдар
        self.collections: dict[str, dict] = {}  # жұмыс жинау сеанстары
        self.last_collect = ""
        self.caster = caster  # мұғалім экранын түсіретін объект (тек мұғалім бағдарламасында)
        self.showing: dict[str, dict] = {}  # кабинет → {"all": bool, "hosts": set}
        self._screen_sends: dict[str, asyncio.Task] = {}
        self._classroom_init(log_dir)
        self.brand = brand or (lambda: {"school": "", "room": "", "logo_path": ""})
        self.agents: dict[str, dict] = {}     # host → {"room", "user", "sys", "locked", "title", "thumbs"}
        self.consoles: dict[web.WebSocketResponse, dict] = {}  # ws → {"rooms", "watch", "live"}
        self.sessions: dict[str, set] = {}    # cookie → рұқсат етілген кабинеттер ({"*"} — бәрі)
        self.thumbs: dict[str, bytes] = {}
        self.room_lock: dict[str, str | None] = {}  # кабинет бұғатталса — мәтіні
        self.url = ""  # пульттің мекенжайы (ботта көрсетіледі)

    # ---------------- көмекшілер ----------------
    @staticmethod
    async def _send(ws, obj) -> bool:
        if ws is None or ws.closed:
            return False
        try:
            await ws.send_json(obj)
            return True
        except (ConnectionResetError, RuntimeError):
            return False

    def _agent(self, host: str) -> dict:
        return self.agents.setdefault(host, {"room": "", "user": None, "sys": None, "locked": False,
                                             "title": "", "thumbs": False})

    def pcs(self, room: str) -> list[dict]:
        out = []
        for pc in self.store.pcs_in(room):
            a = self.agents.get(pc["host"], {})
            out.append({"host": pc["host"], "ip": pc.get("ip", ""), "online": bool(a.get("user")),
                        "sys": bool(a.get("sys")), "locked": bool(a.get("locked")), "title": a.get("title", ""),
                        "hand": bool(a.get("hand")), "student": a.get("student", ""), "exe": a.get("exe", "")})
        order = {h: i for i, h in enumerate(self.store.room_extra(room).get("order", []))}
        out.sort(key=lambda p: order.get(p["host"], len(order)))
        return out

    def status(self, room: str) -> dict:
        p = self.pcs(room)
        return {"total": len(p), "online": sum(x["online"] or x["sys"] for x in p),
                "locked": sum(x["locked"] for x in p), "block": self.store.block(room),
                "internet_off": self.store.internet_off(room), "showing": self._teacher_showing(room),
                **self.room_flags(room)}

    async def _push_pcs(self, room: str) -> None:
        msg = {"t": "pcs", "room": room, "list": self.pcs(room), "block": self.store.block(room),
               "internet_off": self.store.internet_off(room), "showing": self._teacher_showing(room),
               **self.room_flags(room)}
        for ws, c in list(self.consoles.items()):
            if c["watch"] == room:
                await self._send(ws, msg)

    async def _sync_thumbs(self) -> None:
        watched = {c["watch"] for c in self.consoles.values() if c["watch"]}
        for a in self.agents.values():
            want = a["room"] in watched and a["user"] is not None
            if want != a["thumbs"] and a["user"] is not None:
                if await self._send(a["user"], {"t": "thumbs", "on": want, "every": 2, "w": 360}):
                    a["thumbs"] = want

    # ---------------- командалар (пульт пен бот ортақ) ----------------
    async def command(self, room: str, action: str, hosts=None, text: str = "", url: str = "", on=None,
                      extra: dict | None = None) -> int:
        """Кабинетке (не таңдалған компьютерлерге) команда. Қанша компьютерге жеткенін қайтарады."""
        targets = [p["host"] for p in self.store.pcs_in(room) if not hosts or p["host"] in hosts]
        extra = extra or {}
        r = await self.classroom_command(room, action, targets, hosts, text, on, extra)
        if r is not None:
            return r
        text = (text or "").strip()[:MAX_TEXT]
        n = 0
        if action in ("lock", "unlock"):
            locked = action == "lock"
            msg = {"t": "lock", "on": locked, "text": text or "Назар аударыңыз! Мұғалімді тыңдаңыз."} if locked \
                else {"t": "lock", "on": False}
            if not hosts:
                self.room_lock[room] = msg.get("text") if locked else None
            for h in targets:
                a = self._agent(h)
                if await self._send(a["user"], msg):
                    a["locked"] = locked
                    n += 1
        elif action == "msg":
            if not text:
                return 0
            for h in targets:
                n += await self._send(self._agent(h)["user"], {"t": "msg", "text": text})
        elif action == "open":
            u = urlparse((url or "").strip())
            if u.scheme not in ("http", "https") or not u.netloc:
                return 0
            for h in targets:
                n += await self._send(self._agent(h)["user"], {"t": "open", "url": u.geturl()})
        elif action == "block":
            on = bool(on)
            self.store.set_block(room, on)
            for h in [p["host"] for p in self.store.pcs_in(room)]:
                a = self._agent(h)
                ok_u = await self._send(a["user"], {"t": "block", "on": on, "procs": self.store.procs()})
                ok_s = await self._send(a["sys"], {"t": "block", "on": on, "sites": self.store.sites()})
                n += ok_u or ok_s
        elif action == "forget":
            # тек өшірулі компьютерлер: қосулысы бірден қайта тіркеледі
            for h in targets:
                a = self.agents.get(h, {})
                if not a.get("user") and not a.get("sys") and self.store.forget_pc(h):
                    self.agents.pop(h, None)
                    n += 1
            if n:
                log.info("«Сынып»: %s компьютер тізімнен өшірілді (%s)", n, room)
                await self._push_pcs(room)
        elif action == "show":
            if self.caster is None:
                return 0
            if on:
                if (self.showing.get(room) or {}).get("source"):
                    await self._exhibit(room, "", False)
                self.showing[room] = {"all": not hosts, "hosts": set(targets)}
                for h in targets:
                    n += await self._send(self._agent(h)["user"], {"t": "show", "on": True})
                self.caster.start()
            else:
                st = self.showing.pop(room, None)
                for h in (st["hosts"] if st else targets):
                    n += await self._send(self._agent(h)["user"], {"t": "show", "on": False})
                if not self.showing:
                    self.caster.stop()
        elif action == "internet":
            off = not bool(on)
            self.store.set_internet_off(room, off)
            if "allow" in extra:
                self.store.room_extra(room)["net_allow"] = clean_domains(extra.get("allow"))
                self.store.save()
            for h in [p["host"] for p in self.store.pcs_in(room)]:
                n += await self._send(self._agent(h)["sys"], self._internet_msg(room))
            await self._push_pcs(room)
        elif action in ("shutdown", "restart"):
            for h in targets:
                a = self._agent(h)
                msg = {"t": "power", "action": action}
                n += await self._send(a["sys"], msg) or await self._send(a["user"], msg)
        elif action == "close":
            msg = {"t": "close", "procs": BROWSERS + self.store.procs()}
            for h in targets:
                n += await self._send(self._agent(h)["user"], msg)
        elif action == "logoff":
            for h in targets:
                n += await self._send(self._agent(h)["user"], {"t": "power", "action": "logoff"})
        elif action == "collect":
            cid = secrets.token_hex(8)
            folder = os.path.join(self.collect_dir, datetime.now().strftime("%Y-%m-%d %H-%M-%S"))
            self.collections[cid] = {"room": room, "dir": folder}
            self.last_collect = folder
            for h in targets:
                n += await self._send(self._agent(h)["user"], {"t": "collect", "id": cid, "path": f"/collect/{cid}"})
        elif action == "wake":
            pcs = [p for p in self.store.pcs_in(room) if p["host"] in targets]
            n = self.wake(pcs)
        else:
            return 0
        await self._push_pcs(room)
        return int(n)

    # ---------------- агент ----------------
    async def agent_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)
        a_nonce = request.headers.get("X-Synyp-Nonce", "")
        if not self.token or not re.fullmatch(r"[0-9a-f]{32}", a_nonce):
            await ws.close(code=4001, message=b"bad handshake")
            return ws
        b_nonce = new_nonce()
        await ws.send_json({"t": "challenge", "n": b_nonce, "sig": hub_sign(self.hub_seed, a_nonce, b_nonce, self.cert_fp)})
        host = kind = room = None
        try:
            first = await asyncio.wait_for(ws.receive(), 15)
            hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
            host, kind, room = str(hello.get("host", ""))[:64], hello.get("kind"), str(hello.get("room", ""))
            if hello.get("t") != "hello" or not same(hello.get("auth", ""), agent_proof(self.token, a_nonce, b_nonce, self.cert_fp)):
                log.warning("«Сынып»: %s (%s) қабылданбады — кабинет атауы не құпиясөзі сәйкес емес",
                            host or "?", request.remote)
                host = kind = None
                await ws.close(code=4001, message=b"bad key")
                return ws
            if not re.fullmatch(r"[\w.-]{1,64}", host) or kind not in ("user", "sys") \
                    or not self.store.register_pc(host, room, hello.get("mac", ""), hello.get("ip", "")):
                log.warning("«Сынып»: %s (%s) қабылданбады — компьютер аты не кабинет нөмірі «%s» жарамсыз",
                            host, request.remote, room)
                host = kind = None
                await ws.close(code=4002, message=b"bad hello")
                return ws
            a = self._agent(host)
            old = a[kind]
            a[kind], a["room"] = ws, room
            if old is not None and old is not ws:
                await old.close()
            if kind == "user":
                a["thumbs"] = False
                a["locked"] = False
                if self.store.block(room):
                    await self._send(ws, {"t": "block", "on": True, "procs": self.store.procs()})
                await self._send(ws, {"t": "brand", "school": self.brand().get("school", "")})
                st = self.showing.get(room)
                if st and (st["all"] or host in st["hosts"]):
                    st["hosts"].add(host)
                    await self._send(ws, {"t": "show", "on": True})
                await self.on_user_connect(host, room, ws)
                if self.room_lock.get(room):
                    await self._send(ws, {"t": "lock", "on": True, "text": self.room_lock[room]})
                    a["locked"] = True
            else:
                await self._send(ws, {"t": "block", "on": self.store.block(room), "sites": self.store.sites()})
                await self._send(ws, self._internet_msg(room))
            await self._sync_thumbs()
            await self._push_pcs(room)
            async for msg in ws:
                if msg.type == WSMsgType.BINARY and kind == "user" and msg.data:
                    await self._frame(host, room, msg.data)
                elif msg.type == WSMsgType.TEXT:
                    d = json.loads(msg.data)
                    if d.get("t") == "got" and str(d.get("id")) in self.outbox:
                        await self._to_room(room, {"t": "file_got", "id": str(d["id"]), "host": host})
                    elif d.get("t") == "state":
                        a["locked"] = bool(d.get("locked", a["locked"]))
                        a["title"] = str(d.get("title", ""))[:120]
                        self.note_state(host, room, d)
                        await self._push_pcs(room)
                    else:
                        await self.on_agent_msg(host, room, kind, d)
        except (asyncio.TimeoutError, ValueError, ConnectionResetError):
            pass
        finally:
            if host and kind:
                a = self.agents.get(host)
                if a and a.get(kind) is ws:
                    a[kind] = None
                    if kind == "user":
                        a["thumbs"] = a["locked"] = False
                    await self._push_pcs(room)
        return ws

    def _teacher_showing(self, room: str) -> bool:
        st = self.showing.get(room)
        return bool(st) and not st.get("source")

    def _internet_msg(self, room: str) -> dict:
        return {"t": "internet", "on": not self.store.internet_off(room),
                "allow": list(self.store.room_extra(room).get("net_allow", []))}

    async def push_screen(self, jpeg: bytes, room: str | None = None) -> None:
        """Мұғалім экранының кадрын көрсетіліп жатқан оқушыларға жібереді. Алдыңғы кадры әлі
        жетпеген компьютерге жаңасы жіберілмейді (баяу желі бүкіл сыныпты тежемесін)."""
        data = b"\x03" + jpeg
        for r, st in list(self.showing.items()):
            if (room is None and st.get("source")) or (room is not None and r != room):
                continue  # мұғалім экраны тек мұғалім трансляциясына, оқушы экраны тек өз кабинетіне
            for h in list(st["hosts"]):
                ws = self.agents.get(h, {}).get("user")
                busy = self._screen_sends.get(h)
                if ws is None or (busy and not busy.done()):
                    continue
                self._screen_sends[h] = asyncio.ensure_future(self._send_bin(ws, data))
        pending = [t for t in self._screen_sends.values() if not t.done()]
        if pending:
            await asyncio.wait(pending, timeout=0.05)

    async def _send_bin(self, ws, data: bytes) -> None:
        try:
            await ws.send_bytes(data)
        except (ConnectionResetError, RuntimeError):
            pass

    async def _to_room(self, room: str, msg: dict) -> None:
        for ws, c in list(self.consoles.items()):
            if c["watch"] == room:
                await self._send(ws, msg)

    # ---------------- файлдар ----------------
    async def send_file(self, request: web.Request) -> web.Response:
        rooms = self.sessions.get(request.cookies.get(COOKIE, ""))
        room = request.query.get("room", "")
        if not rooms or not ("*" in rooms or room in rooms):
            return web.json_response({"ok": False}, status=401)
        hosts = [h for h in request.query.get("hosts", "").split(",") if h]
        reader = await request.multipart()
        field = await reader.next()
        if field is None or field.name != "file":
            return web.json_response({"ok": False, "error": "файл жоқ"}, status=400)
        fid = secrets.token_hex(8)
        folder = os.path.join(tempfile.gettempdir(), "synyp-outbox")
        os.makedirs(folder, exist_ok=True)
        path, size = os.path.join(folder, fid), 0
        with open(path, "wb") as f:
            while chunk := await field.read_chunk(1 << 20):
                size += len(chunk)
                if size > MAX_SEND:
                    f.close()
                    os.remove(path)
                    return web.json_response({"ok": False, "error": "файл 100 МБ-тан үлкен"}, status=413)
                f.write(chunk)
        name = os.path.basename(unquote(field.filename or "файл").replace("\\", "/"))[:150]
        self._prune_outbox()
        self.outbox[fid] = {"path": path, "name": name, "size": size, "time": time.time()}
        msg = {"t": "file", "id": fid, "name": name, "size": size, "path": f"/files/{fid}"}
        n = 0
        for h in [p["host"] for p in self.store.pcs_in(room) if not hosts or p["host"] in hosts]:
            n += await self._send(self._agent(h)["user"], msg)
        return web.json_response({"ok": True, "id": fid, "count": n})

    def _prune_outbox(self, keep: int = 30) -> None:
        old = sorted(self.outbox, key=lambda k: self.outbox[k]["time"])[:max(0, len(self.outbox) - keep + 1)]
        for fid in old:
            try:
                os.remove(self.outbox.pop(fid)["path"])
            except OSError:
                pass

    async def get_file(self, request: web.Request) -> web.StreamResponse:
        fid = request.match_info["fid"]
        f = self.outbox.get(fid)
        if not f or not self.token or not same(request.query.get("sig", ""), sign(self.token, "file", fid)):
            raise web.HTTPForbidden()
        return web.FileResponse(f["path"])

    async def upload_collect(self, request: web.Request) -> web.Response:
        cid, host = request.match_info["cid"], request.query.get("host", "")
        col = self.collections.get(cid)
        if not col or not re.fullmatch(r"[\w.-]{1,64}", host) or not self.token \
                or not same(request.query.get("sig", ""), sign(self.token, "up", cid, host)):
            raise web.HTTPForbidden()
        if (request.content_length or 0) > MAX_COLLECT:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_COLLECT, actual_size=request.content_length)
        data = bytearray()
        async for chunk in request.content.iter_chunked(1 << 20):
            data += chunk
            if len(data) > MAX_COLLECT:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_COLLECT, actual_size=len(data))
        try:
            count = await asyncio.to_thread(safe_extract, bytes(data), os.path.join(col["dir"], host)) if data else 0
        except Exception as e:
            log.warning("«Сынып»: %s жұмысы ашылмады: %s", host, e)
            count = 0
        await self._to_room(col["room"], {"t": "collected", "host": host, "count": count, "dir": col["dir"]})
        return web.json_response({"ok": True, "count": count})

    async def open_logs(self, request: web.Request) -> web.Response:
        if request.remote not in ("127.0.0.1", "::1") or not self.log_dir:
            return web.json_response({"ok": False}, status=403)
        os.makedirs(self.log_dir, exist_ok=True)
        if os.name == "nt":
            os.startfile(self.log_dir)  # noqa: S606 — мұғалімнің өз компьютерінде папканы ашу
        return web.json_response({"ok": True, "dir": self.log_dir})

    async def open_collect(self, request: web.Request) -> web.Response:
        if request.remote not in ("127.0.0.1", "::1") or not self.last_collect:
            return web.json_response({"ok": False}, status=403)
        os.makedirs(self.last_collect, exist_ok=True)
        if os.name == "nt":
            os.startfile(self.last_collect)  # noqa: S606 — мұғалімнің өз компьютерінде папканы ашу
        return web.json_response({"ok": True, "dir": self.last_collect})

    async def _frame(self, host: str, room: str, data: bytes) -> None:
        kind, jpeg = data[0], data[1:]
        name = host.encode()
        packet = bytes([kind, len(name)]) + name + jpeg
        if kind == 1:
            self.thumbs[host] = jpeg
        elif kind == 2 and self.exhibit_source(room) == host:
            await self.push_screen(jpeg, room=room)
        for ws, c in list(self.consoles.items()):
            if (kind == 1 and c["watch"] == room) or (kind == 2 and c["live"] == host):
                try:
                    await ws.send_bytes(packet)
                except (ConnectionResetError, RuntimeError):
                    pass

    # ---------------- пульт ----------------
    def _allowed(self, c: dict, room: str) -> bool:
        return "*" in c["rooms"] or room in c["rooms"]

    async def login(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        room, pw = str(body.get("room", "")), str(body.get("password", ""))
        ip, now = request.remote or "?", time.time()
        recent = [t for t in self.fails.get(ip, []) if now - t < 600]
        self.fails[ip] = recent
        if len(recent) >= 5:  # 10 минутта 5 қате — уақытша бұғаттау
            return web.json_response({"ok": False, "error": "Қате құпиясөз тым көп енгізілді. 10 минуттан кейін қайталаңыз."},
                                     status=429)
        if (self.admin and hmac.compare_digest(pw.encode(), self.admin.encode())) or self.store.check_admin(pw):
            rooms = {"*"}
        elif self.store.check_password(room, pw):
            rooms = {room}
        else:
            self.fails[ip].append(now)
            log.warning("«Сынып»: пультке қате құпиясөз (%s)", ip)
            await asyncio.sleep(self.login_delay)  # құпиясөзді іріктеуді баяулату
            return web.json_response({"ok": False, "error": "Құпиясөз қате"}, status=403)
        self.fails.pop(ip, None)
        sid = secrets.token_urlsafe(24)
        self.sessions[sid] = rooms
        resp = web.json_response({"ok": True, **self._me(rooms)})
        resp.set_cookie(COOKIE, sid, httponly=True, samesite="Strict", max_age=12 * 3600, secure=request.secure)
        return resp

    def _me(self, rooms: set) -> dict:
        return {"admin": "*" in rooms,
                "rooms": [r for r in self.store.rooms() if "*" in rooms or r["id"] in rooms]}

    async def me(self, request: web.Request) -> web.Response:
        rooms = self.sessions.get(request.cookies.get(COOKIE, ""))
        if not rooms and self.local_trust and request.remote in ("127.0.0.1", "::1"):
            sid = secrets.token_urlsafe(24)
            self.sessions[sid] = rooms = {r["id"] for r in self.store.rooms()}
            resp = web.json_response({"ok": True, "local": True, **self._me(rooms)})
            resp.set_cookie(COOKIE, sid, httponly=True, samesite="Strict", max_age=12 * 3600, secure=request.secure)
            return resp
        if not rooms:
            return web.json_response({"ok": False}, status=401)
        return web.json_response({"ok": True, **self._me(rooms)})

    async def brand_info(self, request: web.Request) -> web.Response:
        b = self.brand()
        return web.json_response({"school": b.get("school", ""), "room": b.get("room", ""),
                                  "logo": bool(b.get("logo_path") and os.path.exists(b["logo_path"]))})

    async def brand_logo(self, request: web.Request) -> web.StreamResponse:
        path = self.brand().get("logo_path", "")
        if not path or not os.path.exists(path):
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    async def logout(self, request: web.Request) -> web.Response:
        self.sessions.pop(request.cookies.get(COOKIE, ""), None)
        resp = web.json_response({"ok": True})
        resp.del_cookie(COOKIE)
        return resp

    async def console_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        rooms = self.sessions.get(request.cookies.get(COOKIE, ""))
        if not rooms:
            await ws.close(code=4001, message=b"login")
            return ws
        c = self.consoles[ws] = {"rooms": rooms, "watch": None, "live": None}
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                d = json.loads(msg.data)
                t = d.get("t")
                if t == "watch" and self._allowed(c, str(d.get("room"))):
                    c["watch"] = str(d["room"])
                    await self._sync_thumbs()
                    await self._send(ws, {"t": "pcs", "room": c["watch"], "list": self.pcs(c["watch"]),
                                          "block": self.store.block(c["watch"]),
                                          "internet_off": self.store.internet_off(c["watch"]),
                                          "showing": self._teacher_showing(c["watch"]),
                                          **self.room_flags(c["watch"])})
                    for h, jpeg in list(self.thumbs.items()):
                        if self.agents.get(h, {}).get("room") == c["watch"]:
                            await ws.send_bytes(bytes([1, len(h.encode())]) + h.encode() + jpeg)
                elif t == "cmd":
                    room = str(d.get("room") or c["watch"] or "")
                    if not self._allowed(c, room):
                        continue
                    hosts = d.get("hosts") if isinstance(d.get("hosts"), list) else None
                    try:
                        n = await self.command(room, str(d.get("action")), hosts=hosts,
                                               text=str(d.get("text", "")), url=str(d.get("url", "")),
                                               on=d.get("on"), extra=d)
                    except (TypeError, ValueError):
                        n = 0
                    await self._send(ws, {"t": "done", "action": d.get("action"), "count": n})
                elif t == "input":
                    host = str(d.get("host", ""))
                    ev = clean_input(d.get("ev"))
                    a = self.agents.get(host)
                    if ev and a and c["live"] == host and self._allowed(c, a["room"]):
                        await self._send(a["user"], {"t": "input", **ev})
                elif t == "live":
                    host = str(d.get("host", ""))
                    a = self.agents.get(host)
                    prev = c["live"]
                    if prev and prev != host:
                        await self._live(prev, False)
                    if d.get("on") and a and self._allowed(c, a["room"]):
                        c["live"] = host
                        await self._live(host, True)
                    else:
                        c["live"] = None
                        await self._live(host, False)
                else:
                    await self.on_console_msg(ws, c, d)
        except (ValueError, ConnectionResetError):
            pass
        finally:
            self.consoles.pop(ws, None)
            if c["live"]:
                await self._live(c["live"], False)
            await self._sync_thumbs()
        return ws

    async def _live(self, host: str, on: bool) -> None:
        still = any(c["live"] == host for c in self.consoles.values()) or \
            any(st.get("source") == host for st in self.showing.values())
        a = self.agents.get(host)
        if a:
            await self._send(a["user"], {"t": "live", "on": on or still, "w": 1280, "fps": 6})

    async def index(self, request: web.Request) -> web.FileResponse:
        return web.FileResponse(os.path.join(STATIC, "console.html"), headers={"Cache-Control": "no-cache"})


def make_app(hub: Hub) -> web.Application:
    app = web.Application(client_max_size=4 * 1024 * 1024)
    app.add_routes([
        web.get("/", hub.index),
        web.post("/api/login", hub.login),
        web.get("/api/me", hub.me),
        web.get("/api/brand", hub.brand_info),
        web.post("/api/send-file", hub.send_file),
        web.post("/api/open-collect", hub.open_collect),
        web.post("/api/open-logs", hub.open_logs),
        web.get("/files/{fid}", hub.get_file),
        web.post("/collect/{cid}", hub.upload_collect),
        web.get("/brand/logo", hub.brand_logo),
        web.post("/api/logout", hub.logout),
        web.get("/ws/agent", hub.agent_ws),
        web.get("/ws/console", hub.console_ws),
        web.static("/static", STATIC),
    ])

    async def start_breaks(app):
        hub._break_task = asyncio.create_task(hub.break_loop())

    async def stop_breaks(app):
        if hub._break_task:
            hub._break_task.cancel()

    app.on_startup.append(start_breaks)
    app.on_cleanup.append(stop_breaks)
    return app
