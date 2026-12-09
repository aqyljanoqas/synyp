"""Сабақ барысына арналған функциялар: қол көтеру, чат, таймер, сауалнама, тіркеу, бағдарламалар т.б."""
import asyncio
import csv
import os
from datetime import datetime

import pytest
from aiohttp.test_utils import TestClient, TestServer

from synyp.classroom import lesson_state, parse_lessons
from synyp.hub import Hub, make_app
from synyp.store import SynypStore
from tests.test_synyp_hub import TOKEN, agent, console, next_json


@pytest.fixture
async def cenv(tmp_path):
    store = SynypStore(str(tmp_path / "synyp.json"))
    store.set_room_password("1", "room1")
    hub = Hub(store, token=TOKEN, log_dir=str(tmp_path / "журнал"))
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    yield client, hub, tmp_path
    await client.close()


async def until(cond, timeout=2):
    for _ in range(int(timeout / 0.02)):
        if cond():
            return True
        await asyncio.sleep(0.02)
    return False


# ---------------- таза функциялар ----------------
def test_parse_lessons():
    assert parse_lessons("08:00-08:45, 08:50 - 09:35\n9:45-10:30") == [("08:00", "08:45"), ("08:50", "09:35"),
                                                                       ("09:45", "10:30")]
    with pytest.raises(ValueError):
        parse_lessons("08:00-07:00")
    with pytest.raises(ValueError):
        parse_lessons("сабақ")
    assert parse_lessons("") == []


def test_lesson_state():
    lessons = [("08:00", "08:45"), ("08:50", "09:35")]
    at = lambda hm: datetime(2026, 12, 10, int(hm[:2]), int(hm[3:]))  # noqa: E731
    assert lesson_state(at("07:30"), lessons) == "outside"
    assert lesson_state(at("08:10"), lessons) == "lesson"
    assert lesson_state(at("08:47"), lessons) == "break"
    assert lesson_state(at("09:35"), lessons) == "outside"
    assert lesson_state(datetime(2026, 12, 13, 8, 47), lessons) == "outside"  # жексенбі


# ---------------- қол көтеру ----------------
async def test_hand_raise_and_lower(cenv):
    client, hub, _ = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await u.send_json({"t": "hand", "up": True})
    assert (await next_json(c, "hand"))["host"] == "PC-01"
    assert await until(lambda: hub.pcs("1")[0]["hand"])
    await c.send_json({"t": "cmd", "action": "hand_down", "hosts": ["PC-01"]})
    await next_json(u, "hand_down")
    assert not hub.pcs("1")[0]["hand"]


# ---------------- чат ----------------
async def test_chat_both_ways_with_history(cenv):
    client, hub, _ = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "chat", "host": "PC-01", "text": "Сәлем, көмек керек пе?"})
    assert (await next_json(u, "chat"))["text"] == "Сәлем, көмек керек пе?"
    assert (await next_json(c, "chat"))["from"] == "teacher"  # пульттегі барлық терезеге көрінеді
    await u.send_json({"t": "chat", "text": "Иә, 3-тапсырма"})
    m = await next_json(c, "chat")
    assert m["host"] == "PC-01" and m["from"] == "student" and m["text"] == "Иә, 3-тапсырма"
    await c.send_json({"t": "chat_history", "host": "PC-01"})
    h = await next_json(c, "chat_history")
    assert [x["from"] for x in h["items"]] == ["teacher", "student"]


# ---------------- таймер ----------------
async def test_timer_reaches_students_and_late_joiners(cenv):
    client, hub, _ = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "timer", "seconds": 600, "text": "1-тапсырма"})
    d = await next_json(u, "timer")
    assert 598 <= d["seconds"] <= 600 and d["text"] == "1-тапсырма"
    late = await agent(client, "PC-02")
    assert 590 <= (await next_json(late, "timer"))["seconds"] <= 600
    await c.send_json({"t": "cmd", "action": "timer", "seconds": 0})
    assert (await next_json(u, "timer"))["seconds"] == 0


# ---------------- сауалнама ----------------
async def test_poll_collects_answers(cenv):
    client, hub, _ = cenv
    u1, u2 = await agent(client, "PC-01"), await agent(client, "PC-02")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "poll", "text": "Түсіндіңдер ме?", "options": ["Иә", "Жоқ"]})
    p = await next_json(u1, "poll")
    assert p["question"] == "Түсіндіңдер ме?" and p["options"] == ["Иә", "Жоқ"]
    await next_json(u2, "poll")
    await u1.send_json({"t": "answer", "id": p["id"], "choice": 0})
    await u2.send_json({"t": "answer", "id": p["id"], "choice": 1})
    await u2.send_json({"t": "answer", "id": p["id"], "choice": 0})  # жауабын өзгертті
    await u1.send_json({"t": "answer", "id": "басқа", "choice": 1})  # ескі сауалнама — есептелмейді
    for _ in range(5):
        r = await next_json(c, "poll_result")
        if sum(r["counts"]) == 2 and r["counts"] == [2, 0]:
            break
    assert r["counts"] == [2, 0] and r["total"] == 2 and r["answers"] == {"PC-01": 0, "PC-02": 0}
    await c.send_json({"t": "cmd", "action": "poll_close"})
    await next_json(u1, "poll_close")


# ---------------- тіркеу және қатысу ----------------
async def test_register_names_and_attendance(cenv):
    client, hub, tmp = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "register"})
    await next_json(u, "register")
    await u.send_json({"t": "name", "name": "  Әлихан   Серікұлы "})
    assert await until(lambda: hub.pcs("1")[0]["student"] == "Әлихан Серікұлы")
    files = os.listdir(tmp / "журнал")
    att = [f for f in files if f.startswith("қатысу")]
    assert len(att) == 1
    with open(tmp / "журнал" / att[0], encoding="utf-8-sig") as f:
        rows = list(csv.reader(f, delimiter=";"))
    assert rows[0][:4] == ["Уақыт", "Кабинет", "Компьютер", "Оқушы"] and rows[1][2:4] == ["PC-01", "Әлихан Серікұлы"]


# ---------------- белсенділік журналы ----------------
async def test_activity_log(cenv):
    client, hub, tmp = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await u.send_json({"t": "state", "title": "YouTube — Google Chrome", "exe": "chrome.exe", "student": "Аружан"})
    await u.send_json({"t": "state", "title": "YouTube — Google Chrome", "exe": "chrome.exe", "student": "Аружан"})
    await u.send_json({"t": "state", "title": "Thonny", "exe": "thonny.exe", "student": "Аружан"})
    assert await until(lambda: len(hub.activity.get("PC-01", [])) == 2)  # қайталанған жол жазылмайды
    await c.send_json({"t": "history", "host": "PC-01"})
    h = await next_json(c, "history")
    assert [x["exe"] for x in h["items"]] == ["chrome.exe", "thonny.exe"]
    log = [f for f in os.listdir(tmp / "журнал") if f.startswith("белсенділік")]
    with open(tmp / "журнал" / log[0], encoding="utf-8-sig") as f:
        rows = list(csv.reader(f, delimiter=";"))
    assert rows[-1][2:6] == ["PC-01", "Аружан", "thonny.exe", "Thonny"]


# ---------------- бағдарлама, дыбыс, шектеулер ----------------
async def test_run_mute_and_app_allowlist(cenv):
    client, hub, _ = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "run", "text": "thonny"})
    assert (await next_json(u, "run"))["target"] == "thonny"
    await c.send_json({"t": "cmd", "action": "mute", "on": True})
    assert (await next_json(u, "mute"))["on"] is True
    await c.send_json({"t": "cmd", "action": "apps", "on": True, "allow": ["thonny.exe", "python.exe", "../x"]})
    d = await next_json(u, "apps")
    assert d["on"] is True and d["allow"] == ["thonny.exe", "python.exe"]
    late = await agent(client, "PC-02")  # кейін қосылған компьютерге де қолданылады
    assert (await next_json(late, "mute"))["on"] is True
    assert (await next_json(late, "apps"))["allow"] == ["thonny.exe", "python.exe"]
    assert hub.status("1")["muted"] is True and hub.status("1")["apps_on"] is True


async def test_site_allowlist_goes_to_system_agent(cenv):
    client, hub, _ = cenv
    s = await agent(client, "PC-01", kind="sys")
    await next_json(s, "internet")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "internet", "on": False, "allow": ["bilimclass.kz", "https://x.kz/a", "ж"]})
    d = await next_json(s, "internet")
    assert d["on"] is False and d["allow"] == ["bilimclass.kz", "x.kz"]
    assert hub.status("1")["net_allow"] == ["bilimclass.kz", "x.kz"]


# ---------------- оқушы экранын көрсету ----------------
async def test_exhibit_student_screen(cenv):
    client, hub, _ = cenv
    src, other = await agent(client, "PC-01"), await agent(client, "PC-02")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "exhibit", "on": True, "host": "PC-01"})
    live = await next_json(src, "live")
    assert live["on"] is True
    assert (await next_json(other, "show"))["on"] is True
    await src.send_bytes(b"\x02FRAME")
    msg = await asyncio.wait_for(other.receive(), 2)
    while msg.type.name != "BINARY":
        msg = await asyncio.wait_for(other.receive(), 2)
    assert msg.data == b"\x03FRAME"
    assert hub.status("1")["exhibit"] == "PC-01"
    await c.send_json({"t": "cmd", "action": "exhibit", "on": False})
    assert (await next_json(other, "show"))["on"] is False
    assert (await next_json(src, "live"))["on"] is False


# ---------------- кабинет картасы ----------------
async def test_room_layout_order(cenv):
    client, hub, _ = cenv
    for h in ("PC-01", "PC-02", "PC-03"):
        await agent(client, h)
    c = await console(client)
    await c.send_json({"t": "order", "hosts": ["PC-03", "PC-01", "PC-02"], "cols": 4})
    assert await until(lambda: [p["host"] for p in hub.pcs("1")] == ["PC-03", "PC-01", "PC-02"])
    assert hub.status("1")["cols"] == 4


# ---------------- үзілісте бұғаттау ----------------
async def test_break_lock_follows_schedule(cenv):
    client, hub, _ = cenv
    u = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "breaklock", "on": True, "text": "08:00-08:45, 08:50-09:35"})
    await next_json(c, "done")
    await hub.tick_breaks(datetime(2026, 12, 10, 8, 47))
    d = await next_json(u, "lock")
    assert d["on"] is True and "Үзіліс" in d["text"]
    await hub.tick_breaks(datetime(2026, 12, 10, 8, 51))
    assert (await next_json(u, "lock"))["on"] is False
    hub.room_lock["1"] = "мұғалім бұғаттады"  # мұғалім өзі бұғаттаса, кесте оны ашпайды
    await hub.tick_breaks(datetime(2026, 12, 10, 8, 55))
    with pytest.raises(asyncio.TimeoutError):
        await next_json(u, "lock", timeout=0.3)


async def test_breaklock_rejects_bad_schedule(cenv):
    client, hub, _ = cenv
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "breaklock", "on": True, "text": "қате"})
    assert (await next_json(c, "done"))["count"] == 0
    assert hub.status("1")["breaklock"] is False
