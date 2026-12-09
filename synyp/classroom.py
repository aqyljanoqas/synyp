"""Сабақ барысына арналған функциялар (Hub-қа қосылатын бөлік).

қол көтеру · чат · таймер · сауалнама · тіркеу және қатысу · белсенділік журналы · бағдарлама ашу ·
дыбысты өшіру · тек рұқсат етілген бағдарламалар/сайттар · оқушы экранын көрсету · кабинет картасы ·
үзілісте автоматты бұғаттау
"""
import asyncio
import csv
import os
import re
import secrets
import time
from collections import deque
from datetime import datetime
from urllib.parse import urlparse

BREAK_TEXT = "Үзіліс. Компьютер сабақ басталғанда ашылады."
EXE_RE = re.compile(r"^[\w .+()-]{1,60}\.(exe|bin)$", re.IGNORECASE)
DOMAIN_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")


# ---------------- таза функциялар ----------------
def parse_lessons(text: str) -> list[tuple[str, str]]:
    """«08:00-08:45, 08:50-09:35» → [("08:00","08:45"), ...]."""
    out = []
    for part in re.split(r"[,;\n]+", text or ""):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})", part)
        if not m:
            raise ValueError(f"Түсініксіз уақыт: «{part}». Мысалы: 08:00-08:45")
        h1, m1, h2, m2 = map(int, m.groups())
        if not (h1 < 24 and h2 < 24 and m1 < 60 and m2 < 60) or (h1, m1) >= (h2, m2):
            raise ValueError(f"Қате уақыт: «{part}»")
        out.append((f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}"))
    out.sort()
    return out


def lesson_state(now: datetime, lessons: list) -> str:
    """'lesson' — сабақ уақыты, 'break' — сабақтар арасындағы үзіліс, 'outside' — сабақтан тыс/демалыс."""
    if not lessons or now.weekday() >= 6:  # жексенбі
        return "outside"
    hm = now.strftime("%H:%M")
    if hm < lessons[0][0] or hm >= lessons[-1][1]:
        return "outside"
    return "lesson" if any(a <= hm < b for a, b in lessons) else "break"


def clean_apps(items) -> list[str]:
    return [str(x).strip() for x in (items or []) if isinstance(x, str) and EXE_RE.fullmatch(x.strip())][:60]


def clean_domains(items) -> list[str]:
    out = []
    for x in items or []:
        x = str(x).strip().lower()
        if "://" in x:
            x = urlparse(x).hostname or ""
        x = x.removeprefix("www.").strip(".")
        if DOMAIN_RE.fullmatch(x) and x not in out:
            out.append(x)
    return out[:60]


def clean_name(name) -> str:
    return " ".join(str(name or "").split())[:60]


class ClassroomMixin:
    """Hub-қа қосылады. self.store, self.agents, self.consoles, self._send, self._agent, self.pcs т.б. бар деп есептейді."""

    def _classroom_init(self, log_dir: str) -> None:
        self.log_dir = log_dir
        self.chats: dict[str, deque] = {}
        self.activity: dict[str, deque] = {}
        self.timers: dict[str, dict] = {}          # кабинет → {"end": float, "text": str}
        self.polls: dict[str, dict] = {}           # кабинет → сауалнама
        self.auto_locked: set[str] = set()         # үзіліс үшін бұғатталған кабинеттер
        self._break_task = None

    # ---------------- журнал файлдары ----------------
    def _csv(self, prefix: str, header: list[str], row: list) -> None:
        if not self.log_dir:
            return
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            path = os.path.join(self.log_dir, f"{prefix}-{datetime.now():%Y-%m-%d}.csv")
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
                w = csv.writer(f, delimiter=";")
                if new:
                    w.writerow(header)
                w.writerow(row)
        except OSError:
            pass

    async def _to_room_consoles(self, room: str, msg: dict) -> None:
        for ws, c in list(self.consoles.items()):
            if c["watch"] == room:
                await self._send(ws, msg)

    # ---------------- пульттің қосымша командалары ----------------
    async def classroom_command(self, room: str, action: str, targets: list[str], hosts, text: str,
                                on, extra: dict) -> int | None:
        """Жаңа командалар. Бұл модульге жатпаса None қайтарады."""
        st = self.store.room_extra(room)
        n = 0
        if action == "hand_down":
            for h in targets:
                self._agent(h)["hand"] = False
                n += await self._send(self._agent(h)["user"], {"t": "hand_down"})
            await self._push_pcs(room)
        elif action == "timer":
            secs = max(0, min(4 * 3600, int(extra.get("seconds") or 0)))
            if secs:
                self.timers[room] = {"end": time.time() + secs, "text": text[:80]}
            else:
                self.timers.pop(room, None)
            for h in targets:
                n += await self._send(self._agent(h)["user"], self._timer_msg(room))
            await self._push_pcs(room)
        elif action == "poll":
            options = [str(o).strip()[:60] for o in (extra.get("options") or []) if str(o).strip()][:6]
            if len(options) < 2 or not text.strip():
                return 0
            pid = secrets.token_hex(4)
            self.polls[room] = {"id": pid, "question": text.strip()[:200], "options": options, "answers": {},
                                "hosts": set(targets)}
            for h in targets:
                n += await self._send(self._agent(h)["user"], self._poll_msg(room))
            await self._poll_result(room)
        elif action == "poll_close":
            p = self.polls.pop(room, None)
            for h in (p["hosts"] if p else targets):
                n += await self._send(self._agent(h)["user"], {"t": "poll_close"})
        elif action == "register":
            for h in targets:
                n += await self._send(self._agent(h)["user"], {"t": "register"})
        elif action == "run":
            target = text.strip()[:260]
            if not target:
                return 0
            for h in targets:
                n += await self._send(self._agent(h)["user"], {"t": "run", "target": target})
        elif action == "mute":
            st["muted"] = bool(on)
            self.store.save()
            for h in [p["host"] for p in self.store.pcs_in(room)]:
                n += await self._send(self._agent(h)["user"], {"t": "mute", "on": bool(on)})
            await self._push_pcs(room)
        elif action == "apps":
            st["apps_on"] = bool(on)
            if "allow" in extra:
                st["apps_allow"] = clean_apps(extra.get("allow"))
            self.store.save()
            for h in [p["host"] for p in self.store.pcs_in(room)]:
                n += await self._send(self._agent(h)["user"], self._apps_msg(room))
            await self._push_pcs(room)
        elif action == "exhibit":
            return await self._exhibit(room, str(extra.get("host", "")), bool(on))
        elif action == "breaklock":
            if on:
                try:
                    lessons = parse_lessons(text)
                except ValueError:
                    return 0
                if not lessons:
                    return 0
                st["lessons"] = lessons
            st["breaklock"] = bool(on)
            self.store.save()
            if not on and room in self.auto_locked:
                self.auto_locked.discard(room)
                await self.command(room, "unlock")
            await self._push_pcs(room)
            return 1
        else:
            return None
        return n

    # ---------------- күйлер ----------------
    def _timer_msg(self, room: str) -> dict:
        t = self.timers.get(room)
        if not t or t["end"] <= time.time():
            return {"t": "timer", "seconds": 0, "text": ""}
        return {"t": "timer", "seconds": int(t["end"] - time.time() + 0.5), "text": t["text"]}

    def _poll_msg(self, room: str) -> dict:
        p = self.polls[room]
        return {"t": "poll", "id": p["id"], "question": p["question"], "options": p["options"]}

    def _apps_msg(self, room: str) -> dict:
        st = self.store.room_extra(room)
        return {"t": "apps", "on": bool(st.get("apps_on")), "allow": list(st.get("apps_allow", []))}

    def room_flags(self, room: str) -> dict:
        st = self.store.room_extra(room)
        t = self.timers.get(room)
        return {"muted": bool(st.get("muted")), "apps_on": bool(st.get("apps_on")),
                "apps_allow": list(st.get("apps_allow", [])), "net_allow": list(st.get("net_allow", [])),
                "breaklock": bool(st.get("breaklock")), "lessons": [list(x) for x in st.get("lessons", [])],
                "cols": int(st.get("cols", 0)), "exhibit": (self.showing.get(room) or {}).get("source", ""),
                "timer_end": t["end"] if t and t["end"] > time.time() else 0,
                "poll": self.polls[room]["id"] if room in self.polls else ""}

    async def on_user_connect(self, host: str, room: str, ws) -> None:
        st = self.store.room_extra(room)
        if room in self.timers:
            await self._send(ws, self._timer_msg(room))
        if st.get("muted"):
            await self._send(ws, {"t": "mute", "on": True})
        if st.get("apps_on"):
            await self._send(ws, self._apps_msg(room))
        p = self.polls.get(room)
        if p and host not in p["answers"]:
            p["hosts"].add(host)
            await self._send(ws, self._poll_msg(room))

    # ---------------- оқушыдан келетін хабарлар ----------------
    async def on_agent_msg(self, host: str, room: str, kind: str, d: dict) -> None:
        a = self._agent(host)
        t = d.get("t")
        if t == "hand":
            a["hand"] = bool(d.get("up"))
            await self._to_room_consoles(room, {"t": "hand", "host": host, "up": a["hand"],
                                                "student": a.get("student", "")})
            await self._push_pcs(room)
        elif t == "chat":
            text = str(d.get("text", "")).strip()[:500]
            if text:
                await self._chat_add(room, host, "student", text)
        elif t == "answer":
            p = self.polls.get(room)
            if p and d.get("id") == p["id"] and isinstance(d.get("choice"), int) \
                    and 0 <= d["choice"] < len(p["options"]):
                p["answers"][host] = d["choice"]
                await self._poll_result(room)
        elif t == "name":
            name = clean_name(d.get("name"))
            if name:
                a["student"] = name
                self._csv("қатысу", ["Уақыт", "Кабинет", "Компьютер", "Оқушы"],
                          [datetime.now().strftime("%H:%M:%S"), self.store.room_name(room), host, name])
                await self._push_pcs(room)

    def note_state(self, host: str, room: str, d: dict) -> None:
        """state хабарындағы оқушы аты мен белсенді терезені журналға жазады."""
        a = self._agent(host)
        if d.get("student"):
            a["student"] = clean_name(d["student"])
        exe = str(d.get("exe", ""))[:60]
        title = str(d.get("title", ""))[:160]
        a["exe"] = exe
        if not (exe or title):
            return
        log = self.activity.setdefault(host, deque(maxlen=300))
        if log and log[-1]["exe"] == exe and log[-1]["title"] == title:
            return
        item = {"time": datetime.now().strftime("%H:%M:%S"), "exe": exe, "title": title}
        log.append(item)
        self._csv("белсенділік", ["Уақыт", "Кабинет", "Компьютер", "Оқушы", "Бағдарлама", "Терезе"],
                  [item["time"], self.store.room_name(room), host, a.get("student", ""), exe, title])

    # ---------------- пульттен келетін қосымша хабарлар ----------------
    async def on_console_msg(self, ws, c: dict, d: dict) -> None:
        t = d.get("t")
        room = c["watch"]
        host = str(d.get("host", ""))
        if not room:
            return
        if t == "chat":
            text = str(d.get("text", "")).strip()[:500]
            a = self.agents.get(host)
            if text and a and a.get("room") == room:
                await self._send(a["user"], {"t": "chat", "text": text})
                await self._chat_add(room, host, "teacher", text)
        elif t == "chat_history":
            await self._send(ws, {"t": "chat_history", "host": host, "items": list(self.chats.get(host, []))})
        elif t == "history":
            await self._send(ws, {"t": "history", "host": host, "items": list(self.activity.get(host, []))[-150:]})
        elif t == "order":
            st = self.store.room_extra(room)
            known = {p["host"] for p in self.store.pcs_in(room)}
            st["order"] = [h for h in d.get("hosts", []) if isinstance(h, str) and h in known]
            if "cols" in d:
                st["cols"] = max(0, min(12, int(d.get("cols") or 0)))
            self.store.save()
            await self._push_pcs(room)

    async def _chat_add(self, room: str, host: str, who: str, text: str) -> None:
        item = {"from": who, "text": text, "time": datetime.now().strftime("%H:%M")}
        self.chats.setdefault(host, deque(maxlen=100)).append(item)
        await self._to_room_consoles(room, {"t": "chat", "host": host, **item})

    async def _poll_result(self, room: str) -> None:
        p = self.polls.get(room)
        if not p:
            return
        counts = [0] * len(p["options"])
        for ch in p["answers"].values():
            counts[ch] += 1
        await self._to_room_consoles(room, {"t": "poll_result", "id": p["id"], "question": p["question"],
                                            "options": p["options"], "counts": counts,
                                            "answers": dict(p["answers"]), "total": len(p["hosts"])})

    # ---------------- оқушы экранын бүкіл сыныпқа көрсету ----------------
    async def _exhibit(self, room: str, source: str, on: bool) -> int:
        n = 0
        cur = self.showing.pop(room, None)
        if cur:  # алдыңғы көрсетуді (мұғалім экраны не басқа оқушы) тоқтатамыз
            for h in cur["hosts"]:
                await self._send(self._agent(h)["user"], {"t": "show", "on": False})
            if cur.get("source"):
                await self._live(cur["source"], False)
            elif self.caster is not None and not any(not s.get("source") for s in self.showing.values()):
                self.caster.stop()
        if not on:
            await self._push_pcs(room)
            return 1
        if source not in {p["host"] for p in self.store.pcs_in(room)}:
            return 0
        others = [p["host"] for p in self.store.pcs_in(room) if p["host"] != source]
        self.showing[room] = {"all": True, "hosts": set(others), "source": source}
        await self._send(self._agent(source)["user"], {"t": "live", "on": True, "w": 1366, "fps": 6})
        for h in others:
            n += await self._send(self._agent(h)["user"], {"t": "show", "on": True})
        await self._push_pcs(room)
        return n

    def exhibit_source(self, room: str) -> str:
        return (self.showing.get(room) or {}).get("source", "")

    # ---------------- үзілісте бұғаттау ----------------
    async def tick_breaks(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        for r in [x["id"] for x in self.store.rooms()]:
            st = self.store.room_extra(r)
            if not st.get("breaklock"):
                continue
            state = lesson_state(now, [tuple(x) for x in st.get("lessons", [])])
            if state == "break" and r not in self.auto_locked and not self.room_lock.get(r):
                self.auto_locked.add(r)
                await self.command(r, "lock", text=BREAK_TEXT)
            elif state != "break" and r in self.auto_locked:
                self.auto_locked.discard(r)
                if self.room_lock.get(r) == BREAK_TEXT:
                    await self.command(r, "unlock")

    async def break_loop(self) -> None:
        while True:
            try:
                await self.tick_breaks()
            except Exception:
                pass
            await asyncio.sleep(15)
