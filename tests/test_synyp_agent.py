import asyncio
import pytest
import io
import json

from PIL import Image

from synyp_agent.common import load_config, ws_url
from synyp_agent.hosts import BEGIN, END, apply_block
from synyp_agent.user_agent import UserAgent, encode_jpeg, matches


ORIGINAL = "# Copyright Microsoft\n127.0.0.1 localhost\n"


def test_hosts_block_and_unblock_keeps_other_lines():
    text = apply_block(ORIGINAL, ["tiktok.com", "www.vk.com"], True)
    assert text.startswith(ORIGINAL.rstrip("\n"))
    assert "0.0.0.0 tiktok.com" in text and "0.0.0.0 www.tiktok.com" in text
    assert "0.0.0.0 vk.com" in text and "0.0.0.0 www.vk.com" in text
    assert text.count(BEGIN) == 1
    again = apply_block(text, ["vk.com"], True)
    assert again.count(BEGIN) == 1 and "tiktok.com" not in again
    assert apply_block(again, [], False).strip() == ORIGINAL.strip()


def test_hosts_ignores_garbage_domains():
    text = apply_block("", ["ok.ru", "bad domain", "a;b", "-x.com", "ok.ru"], True)
    assert text.count("0.0.0.0 ok.ru\n") == 1 and "bad" not in text and "a;b" not in text


def test_process_match():
    rules = ["steam.exe", "Roblox", "minecraft*"]
    assert matches("Steam.exe", rules) and matches("RobloxPlayerBeta.exe", rules) is False
    assert matches("Roblox.exe", rules) and matches("MinecraftLauncher.exe", rules)
    assert not matches("chrome.exe", rules)


def test_config_and_url(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"hub": "10.10.1.2", "room": "3", "token": "t"}), encoding="utf-8")
    cfg = load_config(str(p))
    assert cfg["port"] == 8090 and ws_url(cfg) == "ws://10.10.1.2:8090/ws/agent"


def test_encode_jpeg_scales_down():
    img = Image.new("RGB", (1920, 1080), (10, 110, 158))
    data = encode_jpeg(img, 360, 60)
    assert data[:2] == b"\xff\xd8" and Image.open(io.BytesIO(data)).size == (360, 202)


class FakeUI:
    def __init__(self):
        self.calls = []

    def lock(self, on, text=""):
        self.calls.append(("lock", on, text))

    def message(self, text):
        self.calls.append(("msg", text))


class FakeWS:
    def __init__(self):
        self.sent, self.bytes = [], []

    async def send_json(self, d):
        self.sent.append(d)

    async def send_bytes(self, b):
        self.bytes.append(b)


async def test_user_agent_dispatch():
    ui, opened, killed, powered = FakeUI(), [], [], []
    a = UserAgent(ui=ui, capture=lambda w, q: b"\xff\xd8JPEG", opener=opened.append,
                  killer=lambda rules: killed.append(list(rules)) or 0, power=powered.append,
                  title=lambda: "Paint")
    ws = FakeWS()
    a.ws = ws
    await a.handle({"t": "lock", "on": True, "text": "Тыңдаңыз"})
    await a.handle({"t": "msg", "text": "Сәлем"})
    await a.handle({"t": "open", "url": "https://bilimland.kz"})
    await a.handle({"t": "open", "url": "file:///C:/Windows"})  # тек http/https
    await a.handle({"t": "power", "action": "restart"})
    await a.handle({"t": "block", "on": True, "procs": ["steam.exe"]})
    assert ui.calls == [("lock", True, "Тыңдаңыз"), ("msg", "Сәлем")]
    assert opened == ["https://bilimland.kz"] and powered == ["restart"]
    assert a.procs == ["steam.exe"] and a.block_on
    assert ws.sent[-1]["t"] == "state" and ws.sent[-1]["locked"] is True
    await a.handle({"t": "thumbs", "on": True, "every": 0.05, "w": 360})
    await asyncio.sleep(0.12)
    await a.handle({"t": "thumbs", "on": False})
    assert ws.bytes and ws.bytes[0][0] == 1 and ws.bytes[0][1:] == b"\xff\xd8JPEG"
    n = len(ws.bytes)
    await asyncio.sleep(0.1)
    assert len(ws.bytes) == n  # тоқтады
    await a.stop()


async def test_sys_agent_writes_hosts_once_and_power(tmp_path):
    from synyp_agent.sys_agent import SysAgent
    hosts = tmp_path / "hosts"
    hosts.write_text(ORIGINAL, encoding="utf-8")
    ran = []
    a = SysAgent(str(hosts), run=ran.append)
    await a.handle({"t": "block", "on": True, "sites": ["tiktok.com"]})
    assert "0.0.0.0 tiktok.com" in hosts.read_text(encoding="utf-8") and ran == [["ipconfig", "/flushdns"]]
    await a.handle({"t": "block", "on": True, "sites": ["tiktok.com"]})  # өзгеріс жоқ — қайта жазбайды
    assert len(ran) == 1
    await a.handle({"t": "block", "on": False, "sites": ["tiktok.com"]})
    assert hosts.read_text(encoding="utf-8").strip() == ORIGINAL.strip()
    await a.handle({"t": "power", "action": "shutdown"})
    assert ran[-1][:2] == ["shutdown", "/s"]


async def test_real_agent_talks_to_real_hub(tmp_path):
    """Агенттің шын байланыс циклі мен орталық бір-бірін түсінеді."""
    from aiohttp.test_utils import TestClient, TestServer

    from synyp.hub import Hub, make_app
    from synyp.store import SynypStore
    from synyp_agent.common import serve_forever

    store = SynypStore(str(tmp_path / "s.json"))
    store.set_room_password("2", "pw")
    from synyp.auth import derive_token
    tok = derive_token("pw", "2-кабинет")
    hub = Hub(store, token=tok)
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    ui = FakeUI()
    agent = UserAgent(ui=ui, capture=lambda w, q: b"\xff\xd8X", opener=lambda u: None,
                      killer=lambda r: 0, power=lambda a: None, title=lambda: "Word")
    from synyp.auth import hub_public
    cfg = {"hub": "127.0.0.1", "port": client.port, "room": "2", "token": tok, "hub_pub": hub_public(hub.hub_seed)}
    task = asyncio.create_task(serve_forever(cfg, "user", agent))
    try:
        for _ in range(50):
            if hub.status("2")["online"]:
                break
            await asyncio.sleep(0.05)
        assert hub.status("2")["online"] == 1
        assert await hub.command("2", "lock", text="Тыңда") == 1
        for _ in range(50):
            if ui.calls:
                break
            await asyncio.sleep(0.05)
        assert ui.calls == [("lock", True, "Тыңда")]
        await asyncio.sleep(0.1)
        assert hub.status("2")["locked"] == 1
    finally:
        task.cancel()
        await agent.stop()
        await client.close()


async def test_serve_forever_logs_wrong_token(tmp_path, caplog):
    import logging

    from aiohttp.test_utils import TestClient, TestServer

    from synyp.hub import Hub, make_app
    from synyp.store import SynypStore
    from synyp_agent.common import serve_forever

    from synyp.auth import derive_token
    hub = Hub(SynypStore(str(tmp_path / "s.json")), token=derive_token("right", "1"))
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()

    class Dummy:
        ws = None

        async def handle(self, d):
            pass

    from synyp.auth import hub_public
    cfg = {"hub": "127.0.0.1", "port": client.port, "room": "1", "token": derive_token("wrong", "1"),
           "hub_pub": hub_public(hub.hub_seed)}
    caplog.set_level(logging.INFO, logger="synyp")
    task = asyncio.create_task(serve_forever(cfg, "user", Dummy()))
    try:
        for _ in range(50):
            if any("құпиясөз" in r.getMessage() for r in caplog.records):
                break
            await asyncio.sleep(0.05)
        assert any(r.levelno == logging.ERROR and "құпиясөз" in r.getMessage() for r in caplog.records)
    finally:
        task.cancel()
        await client.close()


async def test_hub_logs_rejected_agent(tmp_path, caplog):
    import logging

    from aiohttp.test_utils import TestClient, TestServer

    from synyp.auth import agent_proof, derive_token, new_nonce
    from synyp.hub import Hub, make_app
    from synyp.store import SynypStore

    right = derive_token("right", "1")
    hub = Hub(SynypStore(str(tmp_path / "s.json")), token=right)
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    caplog.set_level(logging.INFO)

    async def connect(token, room):
        a = new_nonce()
        ws = await client.ws_connect("/ws/agent", headers={"X-Synyp-Nonce": a})
        ch = json.loads((await ws.receive()).data)
        await ws.send_json({"t": "hello", "kind": "user", "host": "PC-1", "room": room,
                            "auth": agent_proof(token, a, ch["n"])})
        await ws.receive()

    try:
        await connect(derive_token("wrong", "1"), "1")
        await connect(right, "9")
        text = "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING)
        assert "құпиясөз" in text and right not in text
        assert "PC-1" in text and "9" in text
    finally:
        await client.close()


async def test_agent_refuses_a_fake_hub(tmp_path, caplog):
    """Кабинет құпиясөзін білмейтін «орталық» оқушы компьютеріне команда бере алмауы керек."""
    import logging

    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from synyp.auth import derive_token
    from synyp_agent.common import serve_forever

    async def fake(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"t": "challenge", "n": "ab" * 16, "proof": "00" * 32})
        await ws.send_json({"t": "lock", "on": True, "text": "hack"})
        await asyncio.sleep(1)
        return ws

    app = web.Application()
    app.router.add_get("/ws/agent", fake)
    server = TestServer(app)
    await server.start_server()
    handled = []

    class Dummy:
        ws = None

        async def handle(self, d):
            handled.append(d)

    caplog.set_level(logging.INFO, logger="synyp")
    cfg = {"hub": "127.0.0.1", "port": server.port, "room": "1", "token": derive_token("pw", "1")}
    task = asyncio.create_task(serve_forever(cfg, "user", Dummy()))
    try:
        for _ in range(40):
            if any("бөтен" in r.getMessage() for r in caplog.records):
                break
            await asyncio.sleep(0.05)
        assert handled == []
        assert any("бөтен" in r.getMessage() for r in caplog.records)
    finally:
        task.cancel()
        await server.close()


def test_main_makes_process_dpi_aware_before_tk(monkeypatch):
    """150% масштабта бұғаттау экраны бүкіл экранды жабуы үшін Tk-дан бұрын DPI-aware болу керек."""
    import synyp_agent.common as common
    import synyp_agent.user_agent as ua

    order = []
    monkeypatch.setattr(ua, "make_dpi_aware", lambda: order.append("dpi"))

    class StopUI(Exception):
        pass

    def fake_ui():
        order.append("tk")
        raise StopUI

    monkeypatch.setattr(ua, "TkUI", fake_ui)
    monkeypatch.setattr(common, "setup_logging", lambda name: None)
    monkeypatch.setattr(common, "load_config", lambda: {})
    with pytest.raises(StopUI):
        ua.main()
    assert order == ["dpi", "tk"]
    assert ua.make_dpi_aware.__name__  # бар екенін тексереміз


def test_make_dpi_aware_is_safe_off_windows():
    from synyp_agent.user_agent import make_dpi_aware
    assert make_dpi_aware() in (True, False)


async def test_user_agent_close_and_logoff():
    ui, killed, powered = FakeUI(), [], []
    a = UserAgent(ui=ui, capture=lambda w, q: b"", opener=lambda u: None,
                  killer=lambda rules: killed.append(list(rules)) or 2, power=powered.append, title=lambda: "")
    a.ws = FakeWS()
    await a.handle({"t": "close", "procs": ["chrome.exe", "steam.exe"]})
    await a.handle({"t": "power", "action": "logoff"})
    assert killed == [["chrome.exe", "steam.exe"]] and powered == ["logoff"]
    await a.stop()


def test_power_args():
    from synyp_agent.user_agent import power_args
    assert power_args("shutdown")[:2] == ["shutdown", "/s"]
    assert power_args("restart")[:2] == ["shutdown", "/r"]
    assert power_args("logoff") == ["shutdown", "/l"]


async def test_user_agent_passes_input_to_injector():
    got = []
    a = UserAgent(ui=FakeUI(), capture=lambda w, q: b"", opener=lambda u: None, killer=lambda r: 0,
                  power=lambda x: None, title=lambda: "", inject=got.append)
    a.ws = FakeWS()
    await a.handle({"t": "input", "k": "down", "b": "left", "x": 0.5, "y": 0.5})
    await a.handle({"t": "input", "k": "text", "s": "Сәлем"})
    assert got == [{"k": "down", "b": "left", "x": 0.5, "y": 0.5}, {"k": "text", "s": "Сәлем"}]
    await a.stop()


def test_input_plan_maps_events_to_windows_calls():
    from synyp_agent.user_agent import input_plan
    mon = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    assert input_plan({"k": "move", "x": 0.5, "y": 0.5}, mon) == [("pos", 960, 540)]
    assert input_plan({"k": "down", "b": "right", "x": 1.0, "y": 1.0}, mon) == [("pos", 1919, 1079), ("mouse", 0x8, 0)]
    assert input_plan({"k": "up", "b": "left", "x": 0, "y": 0}, mon) == [("pos", 0, 0), ("mouse", 0x4, 0)]
    assert input_plan({"k": "wheel", "d": -2}, mon) == [("mouse", 0x800, -240)]
    assert input_plan({"k": "text", "s": "Аб"}, mon) == [("uni", "А"), ("uni", "б")]
    assert input_plan({"k": "key", "vk": 67, "mods": ["ctrl"]}, mon) == [
        ("key", 0x11, True), ("key", 67, True), ("key", 67, False), ("key", 0x11, False)]


async def test_agent_finds_hub_by_room_name(tmp_path, monkeypatch):
    """Оқушы конфигінде IP жоқ — тек кабинет атауы; агент маяк арқылы тауып қосылады."""
    from aiohttp.test_utils import TestClient, TestServer

    import synyp.discovery as disc
    from synyp.auth import derive_token
    from synyp.hub import Hub, make_app
    from synyp.store import SynypStore
    from synyp_agent.common import serve_forever

    tok = derive_token("pw", "Информатика-1")
    hub = Hub(SynypStore(str(tmp_path / "s.json")), token=tok)
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()

    async def fake_find(room, timeout=6, port=8091):
        assert room == "Информатика-1"
        return "127.0.0.1", client.port

    monkeypatch.setattr(disc, "find_hub", fake_find)

    class Dummy:
        ws = None

        async def handle(self, d):
            pass

    from synyp.auth import hub_public
    cfg = {"room_name": "Информатика-1", "room": "1", "token": tok, "hub_pub": hub_public(hub.hub_seed)}
    task = asyncio.create_task(serve_forever(cfg, "sys", Dummy()))
    try:
        for _ in range(60):
            if hub.store.pcs_in("1"):
                break
            await asyncio.sleep(0.05)
        assert len(hub.store.pcs_in("1")) == 1
        assert cfg["hub"] == "127.0.0.1"
    finally:
        task.cancel()
        await client.close()


async def test_sys_agent_internet_rule():
    from synyp_agent.sys_agent import INTERNET_RULE, SysAgent
    calls = []
    a = SysAgent(hosts_path="unused", run=lambda args: calls.append(args))
    await a.handle({"t": "internet", "on": False})
    add = [c for c in calls if "add" in c]
    assert len(add) == 1 and f"name={INTERNET_RULE}" in add[0] and "action=block" in add[0] and "dir=out" in add[0]
    remote = [x for x in add[0] if x.startswith("remoteip=")][0]
    for private in ("10.", "192.168.", "172.16."):
        assert not any(r.startswith(private) for r in remote[9:].split(","))
    assert "2000::/3" in remote
    calls.clear()
    await a.handle({"t": "internet", "on": False})  # өзгеріс жоқ — қайта жазбайды
    assert calls == []
    await a.handle({"t": "internet", "on": True})
    assert any("delete" in c for c in calls) and not any("add" in c for c in calls)


def test_internet_ranges_skip_private_networks():
    import ipaddress

    from synyp_agent.sys_agent import PUBLIC_V4
    def covered(ip):
        ip = ipaddress.ip_address(ip)
        for r in PUBLIC_V4:
            lo, hi = (ipaddress.ip_address(x) for x in r.split("-"))
            if lo <= ip <= hi:
                return True
        return False
    for ip in ("192.168.101.21", "10.0.0.5", "172.20.1.1", "127.0.0.1", "169.254.1.1", "224.0.0.251", "255.255.255.255"):
        assert not covered(ip), ip
    for ip in ("8.8.8.8", "1.1.1.1", "93.184.216.34", "172.32.0.1", "192.169.0.1", "100.100.1.1", "11.0.0.1"):
        assert covered(ip), ip


def test_subtract_ips_opens_holes_for_allowed_sites():
    import ipaddress

    from synyp_agent.sys_agent import PUBLIC_V4, subtract_ips
    ranges = subtract_ips(PUBLIC_V4, ["93.184.216.34", "8.8.8.8", "192.168.1.5"])

    def covered(ip):
        ip = ipaddress.ip_address(ip)
        return any(ipaddress.ip_address(r.split("-")[0]) <= ip <= ipaddress.ip_address(r.split("-")[1]) for r in ranges)
    assert not covered("93.184.216.34") and not covered("8.8.8.8")
    assert covered("93.184.216.33") and covered("93.184.216.35") and covered("1.1.1.1")
    assert not covered("192.168.1.5")


async def test_sys_agent_allow_mode_resolves_sites():
    from synyp_agent.sys_agent import SysAgent
    calls = []
    a = SysAgent(hosts_path="unused", run=lambda args: calls.append(args),
                 resolve=lambda domains: {"bilimclass.kz": ["93.184.216.34"]}.get(domains[0], []) if domains else [])
    await a.handle({"t": "internet", "on": False, "allow": ["bilimclass.kz"]})
    adds = [c for c in calls if "add" in c]
    assert len(adds) == 2  # TCP + UDP (DNS сұрауы ашық қалады)
    tcp = [c for c in adds if "protocol=TCP" in c][0]
    remote = [x for x in tcp if x.startswith("remoteip=")][0]
    assert "93.184.216.33" in remote and "93.184.216.35" in remote
    udp = [c for c in adds if "protocol=UDP" in c][0]
    assert any(x.startswith("remoteport=") and "53" not in x.split("=")[1].split(",") for x in udp)
