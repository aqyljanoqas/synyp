import pytest
from aiohttp.test_utils import TestClient, TestServer

from synyp.auth import derive_keys, derive_token
from synyp.hub import Hub, make_app
from synyp.store import SynypStore
from synyp_teacher.settings import TeacherSettings


def test_store_can_have_a_single_room(tmp_path):
    store = SynypStore(str(tmp_path / "s.json"), rooms=["1"])
    assert [r["id"] for r in store.rooms()] == ["1"]
    assert not store.register_pc("PC", "2", "", "")


def test_settings_configure_and_reload(tmp_path):
    s = TeacherSettings(str(tmp_path))
    assert not s.configured
    with pytest.raises(ValueError):
        s.configure("Информатика 1", "123", "№7 мектеп")  # құпиясөз тым қысқа
    with pytest.raises(ValueError):
        s.configure("   ", "құпиясөз1", "№7 мектеп")
    s.configure("  Информатика 1 ", "құпиясөз1", "№7 мектеп")
    assert s.configured and s.room_name == "Информатика 1" and s.school == "№7 мектеп"
    assert s.token == derive_token("құпиясөз1", "Информатика 1")
    assert s.hub_seed == derive_keys("құпиясөз1", "Информатика 1")["hub_seed"]
    assert s.store.check_password("1", "құпиясөз1")
    assert s.store.room_name("1") == "Информатика 1"
    again = TeacherSettings(str(tmp_path))
    assert again.configured and again.token == s.token and again.store.check_password("1", "құпиясөз1")
    assert "құпиясөз1" not in (tmp_path / "settings.json").read_text(encoding="utf-8")


def test_settings_school_change_keeps_key(tmp_path):
    s = TeacherSettings(str(tmp_path))
    s.configure("Каб-1", "құпиясөз1", "А мектебі")
    tok = s.token
    s.set_school("Б мектебі")
    assert s.school == "Б мектебі" and s.token == tok


@pytest.fixture
async def local_client(tmp_path):
    s = TeacherSettings(str(tmp_path))
    s.configure("Каб-1", "құпиясөз1", "№7 мектеп")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG fake")
    hub = Hub(s.store, token=s.token, local_trust=True, brand=s.brand)
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    yield client
    await client.close()


async def test_teacher_pc_itself_needs_no_password(local_client):
    r = await local_client.get("/api/me")
    assert r.status == 200
    d = await r.json()
    assert d["ok"] and [x["id"] for x in d["rooms"]] == ["1"]
    ws = await local_client.ws_connect("/ws/console")  # cookie қойылды
    await ws.send_json({"t": "watch", "room": "1"})
    msg = await ws.receive_json(timeout=2)
    assert msg["t"] == "pcs"
    await ws.close()


async def test_other_devices_still_need_password(tmp_path):
    store = SynypStore(str(tmp_path / "s.json"), rooms=["1"])
    hub = Hub(store, token=derive_token("x", "y"))  # local_trust әдепкіде өшірулі
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    try:
        assert (await client.get("/api/me")).status == 401
    finally:
        await client.close()


async def test_brand_endpoint(local_client):
    d = await (await local_client.get("/api/brand")).json()
    assert d == {"school": "№7 мектеп", "room": "Каб-1", "logo": True}
    r = await local_client.get("/brand/logo")
    assert r.status == 200 and (await r.read()).startswith(b"\x89PNG")


def test_apply_form_first_time_and_edits(tmp_path):
    from synyp_teacher.app import apply_form
    s = TeacherSettings(str(tmp_path))
    with pytest.raises(ValueError, match="сәйкес"):
        apply_form(s, "Мектеп", "Каб-1", "құпиясөз1", "басқа", "")
    assert apply_form(s, "Мектеп", "Каб-1", "құпиясөз1", "құпиясөз1", "") is True  # кілт жаңа
    tok = s.token
    assert apply_form(s, "Жаңа мектеп", "Каб-1", "", "", "") is False  # тек мектеп атауы
    assert s.school == "Жаңа мектеп" and s.token == tok
    with pytest.raises(ValueError, match="құпиясөз"):
        apply_form(s, "Жаңа мектеп", "Каб-2", "", "", "")  # атау өзгерсе, кілт те өзгереді
    assert apply_form(s, "Жаңа мектеп", "Каб-2", "жаңақұпия", "жаңақұпия", "") is True
    assert s.token != tok


def test_save_logo_makes_small_png(tmp_path):
    from PIL import Image

    from synyp_teacher.app import save_logo
    src = tmp_path / "big.jpg"
    Image.new("RGB", (2000, 1000), "red").save(src)
    dst = tmp_path / "logo.png"
    save_logo(str(src), str(dst))
    im = Image.open(dst)
    assert im.format == "PNG" and max(im.size) <= 256


async def test_server_serves_console_and_announces(tmp_path):
    import asyncio
    import socket

    from synyp.discovery import parse_beacon
    from synyp_teacher.app import start_server

    s = TeacherSettings(str(tmp_path))
    s.configure("Каб-1", "құпиясөз1", "Мектеп")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        bport = probe.getsockname()[1]
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", bport))
    rx.setblocking(False)
    runner, tasks = await start_server(s, port=0, local_port=0, beacon_targets=(("127.0.0.1", bport),))
    try:
        port, local = runner.addresses[0][1], runner.addresses[1][1]
        from aiohttp import ClientError, ClientSession
        async with ClientSession() as c:
            # желіге — тек HTTPS (шифрланған)
            assert "Сынып" in await (await c.get(f"https://127.0.0.1:{port}/", ssl=False)).text()
            with pytest.raises(ClientError):
                await c.get(f"http://127.0.0.1:{port}/")
            # мұғалімнің өз компьютеріндегі пульт — жергілікті HTTP
            assert "Сынып" in await (await c.get(f"http://127.0.0.1:{local}/")).text()
        assert runner.addresses[1][0] == "127.0.0.1"
        data = await asyncio.wait_for(asyncio.get_running_loop().sock_recv(rx, 2048), 3)
        assert parse_beacon(data) == {"room": "Каб-1", "port": port, "id": parse_beacon(data)["id"]}
    finally:
        for t in tasks:
            t.cancel()
        await runner.cleanup()
        rx.close()


def _tk_or_skip():
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("экран жоқ")


@pytest.mark.parametrize("configured", [False, True])
def test_settings_dialog_builds(tmp_path, configured):
    """Баптау терезесі қатесіз құрылуы керек (бірінші ашылу және кейінгі баптау)."""
    _tk_or_skip()
    from synyp_teacher.app import settings_dialog
    s = TeacherSettings(str(tmp_path))
    if configured:
        s.configure("Каб-1", "құпиясөз1", "Мектеп")
    assert settings_dialog(s, wait=False) is None


def test_tray_icon_builds():
    """Сағат қасындағы белгіше мен мәзір құрылады (Windows-та тексеріледі)."""
    import sys
    if sys.platform != "win32":
        pytest.skip("тек Windows")
    import pystray

    from synyp_teacher.app import tray_image
    icon = pystray.Icon("synyp-test", tray_image(), "Сынып", menu=pystray.Menu(
        pystray.MenuItem("Пультті ашу", lambda i, it: None, default=True),
        pystray.MenuItem("Шығу", lambda i, it: None)))
    assert icon.menu is not None


def test_old_settings_without_teacher_key_must_be_reconfigured(tmp_path):
    """Ескі нұсқаның баптауы (тек ортақ кілт) — қайта баптауды сұрайды."""
    import json
    (tmp_path / "settings.json").write_text(json.dumps({"room_name": "Каб", "school": "", "token": "ab" * 32}),
                                            encoding="utf-8")
    s = TeacherSettings(str(tmp_path))
    assert not s.configured and s.room_name == "Каб"
