import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from synyp.auth import agent_proof, derive_token, hub_public, hub_verify, new_nonce
from synyp.hub import Hub, make_app
from synyp.store import SynypStore

TOKEN = derive_token("room1", "1-кабинет")
ADMIN = "admin-pass"


@pytest.fixture
async def env(tmp_path):
    store = SynypStore(str(tmp_path / "synyp.json"))
    store.set_room_password("1", "room1")
    woken = []
    hub = Hub(store, token=TOKEN, admin_password=ADMIN, wake=lambda pcs: woken.extend(pcs) or len(pcs))
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    yield client, hub, store, woken
    await client.close()


async def agent(client, host, kind="user", room="1", mac="AA:BB:CC:DD:EE:01", token=TOKEN):
    a = new_nonce()
    ws = await client.ws_connect("/ws/agent", headers={"X-Synyp-Nonce": a})
    ch = await next_json(ws, "challenge")
    await ws.send_json({"t": "hello", "kind": kind, "host": host, "room": room, "mac": mac, "ip": "10.10.1.21",
                        "auth": agent_proof(token, a, ch["n"])})
    return ws


async def next_json(ws, t=None, timeout=2):
    while True:
        msg = await asyncio.wait_for(ws.receive(), timeout)
        if msg.type.name == "TEXT":
            d = json.loads(msg.data)
            if t is None or d.get("t") == t:
                return d
        elif msg.type.name in ("CLOSE", "CLOSED", "ERROR"):
            raise AssertionError(f"closed: {msg}")


async def console(client, room="1", password="room1"):
    r = await client.post("/api/login", json={"room": room, "password": password})
    assert r.status == 200, await r.text()
    ws = await client.ws_connect("/ws/console")
    await ws.send_json({"t": "watch", "room": room})
    return ws


async def test_agent_needs_token(env):
    client, hub, store, _ = env
    ws = await agent(client, "PC-01", token=derive_token("wrong", "1-кабинет"))
    msg = await ws.receive()
    assert msg.type.name in ("CLOSE", "CLOSED")
    assert store.pcs_in("1") == []


async def test_login_rules(env):
    client, *_ = env
    assert (await client.post("/api/login", json={"room": "1", "password": "bad"})).status == 403
    assert (await client.post("/api/login", json={"room": "2", "password": "room1"})).status == 403
    assert (await client.post("/api/login", json={"room": "2", "password": ADMIN})).status == 200
    ws = await (TestClient(client.server)).ws_connect("/ws/console") if False else None
    fresh = TestClient(client.server)
    r = await fresh.ws_connect("/ws/console")
    assert (await r.receive()).type.name in ("CLOSE", "CLOSED")  # кукисіз кіргізбейді


async def test_console_sees_pcs_and_lock_reaches_agent(env):
    client, hub, store, _ = env
    a = await agent(client, "PC-01")
    await asyncio.sleep(0.05)
    c = await console(client)
    pcs = await next_json(c, "pcs")
    assert [p["host"] for p in pcs["list"]] == ["PC-01"] and pcs["list"][0]["online"] is True
    assert (await next_json(a, "thumbs"))["on"] is True  # мұғалім қарап отыр — экран суреттерін жібер
    await c.send_json({"t": "cmd", "action": "lock", "text": "Назар аударыңыз"})
    m = await next_json(a, "lock")
    assert m == {"t": "lock", "on": True, "text": "Назар аударыңыз"}
    await c.close()
    assert (await next_json(a, "thumbs"))["on"] is False  # ешкім қарамаса — тоқтат


async def test_thumbnail_forwarded_to_console(env):
    client, *_ = env
    a = await agent(client, "PC-01")
    c = await console(client)
    await next_json(a, "thumbs")
    await a.send_bytes(b"\x01JPEGDATA")
    while True:
        msg = await asyncio.wait_for(c.receive(), 2)
        if msg.type.name == "BINARY":
            break
    data = msg.data
    n = data[1]
    assert data[0] == 1 and data[2:2 + n].decode() == "PC-01" and data[2 + n:] == b"JPEGDATA"


async def test_console_only_controls_own_room(env):
    client, hub, store, _ = env
    a2 = await agent(client, "PC-21", room="2")
    c = await console(client)  # 1-кабинеттің құпиясөзі
    await c.send_json({"t": "watch", "room": "2"})
    await c.send_json({"t": "cmd", "room": "2", "action": "lock"})
    with pytest.raises(asyncio.TimeoutError):
        await next_json(a2, "lock", timeout=0.3)


async def test_block_goes_to_user_and_sys_and_is_remembered(env):
    client, hub, store, _ = env
    u = await agent(client, "PC-01", kind="user")
    s = await agent(client, "PC-01", kind="sys")
    assert (await next_json(s, "block"))["on"] is False  # қосылғанда ағымдағы күйі келеді
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "block", "on": True})
    mu = await next_json(u, "block")
    ms = await next_json(s, "block")
    assert mu["on"] and "steam.exe" in mu["procs"]
    assert ms["on"] and "tiktok.com" in ms["sites"]
    assert store.block("1") is True
    late = await agent(client, "PC-02", kind="sys")  # кейін қосылған компьютер де бұғатталады
    assert (await next_json(late, "block"))["on"] is True


async def test_power_and_open_link_and_selected_hosts(env):
    client, hub, store, woken = env
    s1 = await agent(client, "PC-01", kind="sys")
    s2 = await agent(client, "PC-02", kind="sys", mac="AA:BB:CC:DD:EE:02")
    u1 = await agent(client, "PC-01")
    u2 = await agent(client, "PC-02", mac="AA:BB:CC:DD:EE:02")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "open", "url": "https://bilimland.kz/x", "hosts": ["PC-02"]})
    assert (await next_json(u2, "open"))["url"] == "https://bilimland.kz/x"
    with pytest.raises(asyncio.TimeoutError):
        await next_json(u1, "open", timeout=0.3)
    await c.send_json({"t": "cmd", "action": "open", "url": "javascript:alert(1)"})
    with pytest.raises(asyncio.TimeoutError):
        await next_json(u1, "open", timeout=0.3)
    await c.send_json({"t": "cmd", "action": "shutdown", "hosts": ["PC-01"]})
    assert (await next_json(s1, "power"))["action"] == "shutdown"
    await c.send_json({"t": "cmd", "action": "wake"})
    await asyncio.sleep(0.1)
    assert {p["host"] for p in woken} == {"PC-01", "PC-02"}


async def test_hub_api_for_bot(env):
    client, hub, store, woken = env
    u = await agent(client, "PC-01")
    await asyncio.sleep(0.05)
    st = hub.status("1")
    assert {k: st[k] for k in ("total", "online", "locked", "block", "internet_off", "showing")} == \
        {"total": 1, "online": 1, "locked": 0, "block": False, "internet_off": False, "showing": False}
    n = await hub.command("1", "lock")
    assert n == 1 and (await next_json(u, "lock"))["on"] is True
    assert hub.status("1")["locked"] == 1
    await u.close()
    await asyncio.sleep(0.05)
    assert hub.status("1")["online"] == 0


async def test_bad_hostname_rejected(env):
    client, hub, store, _ = env
    ws = await agent(client, '<img src=x onerror=alert(1)>')
    msg = await ws.receive()
    assert msg.type.name in ("CLOSE", "CLOSED") and store.pcs_in("1") == []


async def test_console_page_served(env):
    client, *_ = env
    r = await client.get("/")
    assert r.status == 200 and "Сынып" in await r.text()


async def test_close_apps_and_logoff_go_to_user_agent(env):
    client, hub, store, woken = env
    s1 = await agent(client, "PC-01", kind="sys")
    u1 = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "close"})
    d = await next_json(u1, "close")
    assert "chrome.exe" in d["procs"] and "msedge.exe" in d["procs"] and "steam.exe" in d["procs"]
    assert "explorer.exe" not in d["procs"]
    await c.send_json({"t": "cmd", "action": "logoff", "hosts": ["PC-01"]})
    assert (await next_json(u1, "power"))["action"] == "logoff"
    with pytest.raises(asyncio.TimeoutError):  # жүйелік агент пайдаланушы сессиясынан шығара алмайды
        await next_json(s1, "power", timeout=0.3)
    assert (await next_json(c, "done"))["count"] == 1


async def test_remote_control_only_while_watching_live(env):
    client, hub, store, woken = env
    u1 = await agent(client, "PC-01")
    c = await console(client)
    # тікелей көріп отырмаса — басқару жоқ
    await c.send_json({"t": "input", "host": "PC-01", "ev": {"k": "down", "b": "left", "x": 0.5, "y": 0.5}})
    with pytest.raises(asyncio.TimeoutError):
        await next_json(u1, "input", timeout=0.3)
    await c.send_json({"t": "live", "host": "PC-01", "on": True})
    await next_json(u1, "live")
    await c.send_json({"t": "input", "host": "PC-01", "ev": {"k": "down", "b": "left", "x": 1.7, "y": -3}})
    d = await next_json(u1, "input")
    assert d == {"t": "input", "k": "down", "b": "left", "x": 1.0, "y": 0.0}
    await c.send_json({"t": "input", "host": "PC-01", "ev": {"k": "text", "s": "Сәлем" * 20}})
    assert (await next_json(u1, "input"))["s"] == ("Сәлем" * 20)[:32]
    await c.send_json({"t": "input", "host": "PC-01", "ev": {"k": "key", "vk": 13, "mods": ["ctrl", "hack"]}})
    assert (await next_json(u1, "input")) == {"t": "input", "k": "key", "vk": 13, "mods": ["ctrl"]}
    await c.send_json({"t": "input", "host": "PC-01", "ev": {"k": "wheel", "d": 99}})
    assert (await next_json(u1, "input"))["d"] == 10
    for bad in ({"k": "key", "vk": 999}, {"k": "down", "b": "evil", "x": 0, "y": 0}, {"k": "exec", "cmd": "x"}):
        await c.send_json({"t": "input", "host": "PC-01", "ev": bad})
    with pytest.raises(asyncio.TimeoutError):
        await next_json(u1, "input", timeout=0.3)


def test_clean_input():
    from synyp.hub import clean_input
    assert clean_input({"k": "move", "x": "0.25", "y": 0.5}) == {"k": "move", "x": 0.25, "y": 0.5}
    assert clean_input({"k": "up", "b": "right", "x": 0, "y": 1}) == {"k": "up", "b": "right", "x": 0.0, "y": 1.0}
    assert clean_input({"k": "text", "s": ""}) is None
    assert clean_input({"k": "move", "x": "nan?", "y": 0}) is None
    assert clean_input("x") is None


async def test_hub_proves_it_knows_the_room_key(env):
    client, hub, *_ = env
    a = new_nonce()
    ws = await client.ws_connect("/ws/agent", headers={"X-Synyp-Nonce": a})
    ch = await next_json(ws, "challenge")
    assert hub_verify(hub_public(hub.hub_seed), ch["sig"], a, ch["n"], "")
    assert TOKEN not in json.dumps(ch)


async def test_agent_without_nonce_is_rejected(env):
    client, hub, store, _ = env
    ws = await client.ws_connect("/ws/agent")
    msg = await ws.receive()
    assert msg.type.name in ("CLOSE", "CLOSED")


async def test_internet_toggle_goes_to_system_agents_and_persists(env):
    client, hub, store, woken = env
    s1 = await agent(client, "PC-01", kind="sys")
    assert (await next_json(s1, "internet"))["on"] is True  # қосылғанда ағымдағы күй келеді
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "internet", "on": False})
    assert (await next_json(s1, "internet"))["on"] is False
    assert store.internet_off("1") is True
    assert hub.status("1")["internet_off"] is True
    s2 = await agent(client, "PC-02", kind="sys")  # кейін қосылған компьютер де интернетсіз
    assert (await next_json(s2, "internet"))["on"] is False
    await c.send_json({"t": "cmd", "action": "internet", "on": True})
    assert (await next_json(s1, "internet"))["on"] is True
    assert store.internet_off("1") is False


async def test_forget_removes_only_offline_computers(env):
    """«Тізімнен өшіру»: бұрын қосылған, қазір өшірулі компьютерлер тізімнен алынады."""
    client, hub, store, *_ = env
    store.register_pc("OLD-PC", "1", "", "10.0.0.9")
    store.register_pc("OLD-PC2", "1", "", "10.0.0.10")
    ws = await agent(client, "LIVE-PC")
    await asyncio.sleep(0.05)
    # белгіленгенде — тек белгіленген өшірулілер
    assert await hub.command("1", "forget", hosts=["OLD-PC", "LIVE-PC"]) == 1
    assert {p["host"] for p in store.pcs_in("1")} == {"OLD-PC2", "LIVE-PC"}
    # ештеңе белгіленбесе — барлық өшірулілер; қосулы компьютер қалады
    assert await hub.command("1", "forget") == 1
    assert {p["host"] for p in store.pcs_in("1")} == {"LIVE-PC"}
    await ws.close()
