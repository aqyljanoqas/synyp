"""«Сынып» орталығы: оқушы компьютерлері (агенттер) мен мұғалім пульті осы жерде түйіседі.

Агент — әр оқушы компьютерінде екеу:
  user — оқушының сессиясында: экран суреті, бұғаттау экраны, хабарлама, сілтеме, ойындарды жабу;
  sys  — SYSTEM ретінде: сайттарды бұғаттау (hosts), өшіру/қайта қосу.
Пульт — браузердегі бет (/), WebSocket арқылы.
"""
import asyncio
import hmac
import json
import logging
import os
import re
import secrets
from urllib.parse import urlparse

from aiohttp import WSMsgType, web

from synyp import wol
from synyp.auth import agent_proof, hub_proof, new_nonce, same

log = logging.getLogger(__name__)
STATIC = os.path.join(os.path.dirname(__file__), "static")
COOKIE = "synyp"
MAX_TEXT = 500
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


class Hub:
    def __init__(self, store, token: str, admin_password: str = "", wake=wol.wake, local_trust: bool = False,
                 brand=None):
        self.store, self.token, self.admin, self.wake = store, token, admin_password, wake
        self.local_trust = local_trust  # мұғалім компьютерінің өзінен (127.0.0.1) құпиясөзсіз кіру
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
                        "sys": bool(a.get("sys")), "locked": bool(a.get("locked")), "title": a.get("title", "")})
        return out

    def status(self, room: str) -> dict:
        p = self.pcs(room)
        return {"total": len(p), "online": sum(x["online"] or x["sys"] for x in p),
                "locked": sum(x["locked"] for x in p), "block": self.store.block(room)}

    async def _push_pcs(self, room: str) -> None:
        msg = {"t": "pcs", "room": room, "list": self.pcs(room), "block": self.store.block(room)}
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
    async def command(self, room: str, action: str, hosts=None, text: str = "", url: str = "", on=None) -> int:
        """Кабинетке (не таңдалған компьютерлерге) команда. Қанша компьютерге жеткенін қайтарады."""
        targets = [p["host"] for p in self.store.pcs_in(room) if not hosts or p["host"] in hosts]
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
        await ws.send_json({"t": "challenge", "n": b_nonce, "proof": hub_proof(self.token, a_nonce, b_nonce)})
        host = kind = room = None
        try:
            first = await asyncio.wait_for(ws.receive(), 15)
            hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
            host, kind, room = str(hello.get("host", ""))[:64], hello.get("kind"), str(hello.get("room", ""))
            if hello.get("t") != "hello" or not same(hello.get("auth", ""), agent_proof(self.token, a_nonce, b_nonce)):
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
                if self.room_lock.get(room):
                    await self._send(ws, {"t": "lock", "on": True, "text": self.room_lock[room]})
                    a["locked"] = True
            else:
                await self._send(ws, {"t": "block", "on": self.store.block(room), "sites": self.store.sites()})
            await self._sync_thumbs()
            await self._push_pcs(room)
            async for msg in ws:
                if msg.type == WSMsgType.BINARY and kind == "user" and msg.data:
                    await self._frame(host, room, msg.data)
                elif msg.type == WSMsgType.TEXT:
                    d = json.loads(msg.data)
                    if d.get("t") == "state":
                        a["locked"] = bool(d.get("locked", a["locked"]))
                        a["title"] = str(d.get("title", ""))[:120]
                        await self._push_pcs(room)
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

    async def _frame(self, host: str, room: str, data: bytes) -> None:
        kind, jpeg = data[0], data[1:]
        name = host.encode()
        packet = bytes([kind, len(name)]) + name + jpeg
        if kind == 1:
            self.thumbs[host] = jpeg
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
        if (self.admin and hmac.compare_digest(pw.encode(), self.admin.encode())) or self.store.check_admin(pw):
            rooms = {"*"}
        elif self.store.check_password(room, pw):
            rooms = {room}
        else:
            await asyncio.sleep(0.5)  # құпиясөзді іріктеуді баяулату
            return web.json_response({"ok": False, "error": "Құпиясөз қате"}, status=403)
        sid = secrets.token_urlsafe(24)
        self.sessions[sid] = rooms
        resp = web.json_response({"ok": True, **self._me(rooms)})
        resp.set_cookie(COOKIE, sid, httponly=True, samesite="Strict", max_age=12 * 3600)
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
            resp.set_cookie(COOKIE, sid, httponly=True, samesite="Strict", max_age=12 * 3600)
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
                                          "block": self.store.block(c["watch"])})
                    for h, jpeg in list(self.thumbs.items()):
                        if self.agents.get(h, {}).get("room") == c["watch"]:
                            await ws.send_bytes(bytes([1, len(h.encode())]) + h.encode() + jpeg)
                elif t == "cmd":
                    room = str(d.get("room") or c["watch"] or "")
                    if not self._allowed(c, room):
                        continue
                    hosts = d.get("hosts") if isinstance(d.get("hosts"), list) else None
                    n = await self.command(room, str(d.get("action")), hosts=hosts, text=str(d.get("text", "")),
                                           url=str(d.get("url", "")), on=d.get("on"))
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
        except (ValueError, ConnectionResetError):
            pass
        finally:
            self.consoles.pop(ws, None)
            if c["live"]:
                await self._live(c["live"], False)
            await self._sync_thumbs()
        return ws

    async def _live(self, host: str, on: bool) -> None:
        still = any(c["live"] == host for c in self.consoles.values())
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
        web.get("/brand/logo", hub.brand_logo),
        web.post("/api/logout", hub.logout),
        web.get("/ws/agent", hub.agent_ws),
        web.get("/ws/console", hub.console_ws),
        web.static("/static", STATIC),
    ])
    return app
