"""Мұғалім экранын оқушыларға көрсету (трансляция)."""
import asyncio
import io

import pytest
from aiohttp.test_utils import TestClient, TestServer

from synyp.hub import Hub, make_app
from synyp.store import SynypStore
from tests.test_synyp_hub import TOKEN, agent, console, next_json


class FakeCaster:
    def __init__(self):
        self.running = False
        self.starts = 0

    def start(self):
        self.running, self.starts = True, self.starts + 1

    def stop(self):
        self.running = False


@pytest.fixture
async def senv(tmp_path):
    store = SynypStore(str(tmp_path / "synyp.json"))
    store.set_room_password("1", "room1")
    caster = FakeCaster()
    hub = Hub(store, token=TOKEN, caster=caster, brand=lambda: {"school": "№7 мектеп", "room": "", "logo_path": ""})
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    yield client, hub, caster
    await client.close()


async def next_bin(ws, timeout=2):
    while True:
        msg = await asyncio.wait_for(ws.receive(), timeout)
        if msg.type.name == "BINARY":
            return msg.data


async def test_show_screen_to_whole_class(senv):
    client, hub, caster = senv
    u1, u2 = await agent(client, "PC-01"), await agent(client, "PC-02")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "show", "on": True})
    assert (await next_json(u1, "show"))["on"] is True and (await next_json(u2, "show"))["on"] is True
    assert caster.running
    await hub.push_screen(b"JPEG-1")
    assert await next_bin(u1) == b"\x03JPEG-1" and await next_bin(u2) == b"\x03JPEG-1"
    late = await agent(client, "PC-03")  # кейін қосылған оқушы да көреді
    assert (await next_json(late, "show"))["on"] is True
    assert hub.status("1")["showing"] is True
    await c.send_json({"t": "cmd", "action": "show", "on": False})
    assert (await next_json(u1, "show"))["on"] is False
    assert not caster.running and hub.status("1")["showing"] is False


async def test_show_only_to_selected(senv):
    client, hub, caster = senv
    u1, u2 = await agent(client, "PC-01"), await agent(client, "PC-02")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "show", "on": True, "hosts": ["PC-02"]})
    assert (await next_json(u2, "show"))["on"] is True
    await hub.push_screen(b"J")
    assert await next_bin(u2) == b"\x03J"
    with pytest.raises(asyncio.TimeoutError):
        await next_bin(u1, timeout=0.3)


async def test_show_without_teacher_app_is_refused(tmp_path):
    store = SynypStore(str(tmp_path / "s.json"))
    store.set_room_password("1", "room1")
    hub = Hub(store, token=TOKEN)  # caster жоқ
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    try:
        u1 = await agent(client, "PC-01")
        c = await console(client)
        await c.send_json({"t": "cmd", "action": "show", "on": True})
        assert (await next_json(c, "done"))["count"] == 0
        with pytest.raises(asyncio.TimeoutError):
            await next_json(u1, "show", timeout=0.3)
    finally:
        await client.close()


async def test_agent_gets_school_name(senv):
    client, hub, caster = senv
    u1 = await agent(client, "PC-01")
    assert (await next_json(u1, "brand"))["school"] == "№7 мектеп"


async def test_user_agent_shows_frames():
    from synyp_agent.user_agent import UserAgent

    class UI:
        def __init__(self):
            self.calls = []

        def show(self, on):
            self.calls.append(("show", on))

        def frame(self, data):
            self.calls.append(("frame", data))

        def set_school(self, name):
            self.calls.append(("school", name))

        def lock(self, on, text=""):
            pass

    ui = UI()
    a = UserAgent(ui=ui, capture=lambda w, q: b"", opener=lambda u: None, killer=lambda r: 0,
                  power=lambda x: None, title=lambda: "")
    await a.handle({"t": "show", "on": True})
    await a.handle_binary(b"\x03JPEG")
    await a.handle_binary(b"\x09junk")
    await a.handle({"t": "brand", "school": "№7 мектеп"})
    await a.handle({"t": "show", "on": False})
    assert ui.calls == [("show", True), ("frame", b"JPEG"), ("school", "№7 мектеп"), ("show", False)]
    await a.stop()


def test_encode_frame_scales_and_draws_cursor():
    from PIL import Image

    from synyp_teacher.caster import encode_frame
    img = Image.new("RGB", (2560, 1440), "white")
    data = encode_frame(img, width=1280, quality=60, cursor=(1280, 720))
    out = Image.open(io.BytesIO(data))
    assert out.format == "JPEG" and out.size == (1280, 720)
    assert out.getpixel((641, 362))[0] < 100  # курсор (қара нұсқағыш) салынған
    small = encode_frame(Image.new("RGB", (800, 600), "white"), width=1280, quality=60, cursor=None)
    assert Image.open(io.BytesIO(small)).size == (800, 600)  # кішкентай экран үлкейтілмейді


async def test_caster_sends_only_changes_and_keepalive():
    from synyp_teacher.caster import ScreenCaster
    frames = [b"A", b"A", b"A", b"B"]
    sent = []

    async def push(data):
        sent.append(data)

    c = ScreenCaster(push, grab=lambda: frames.pop(0) if frames else b"B", fps=50, keepalive=0.05)
    c.loop = asyncio.get_running_loop()
    c.start()
    await asyncio.sleep(0.25)
    c.stop()
    await asyncio.sleep(0.05)
    assert sent[0] == b"A" and b"B" in sent
    assert sent.count(b"A") < 3 + 1  # бірдей кадрлар үздіксіз жіберілмейді (тек сирек «тірі» кадр)


def test_student_viewer_window_renders_frame():
    """Оқушы экранындағы толық терезе кадрды көрсетеді (Windows-та тексеріледі)."""
    import sys
    if sys.platform != "win32":
        pytest.skip("тек Windows")
    tk = pytest.importorskip("tkinter")
    from PIL import Image

    from synyp_agent.user_agent import TkUI
    try:
        ui = TkUI()
    except tk.TclError:
        pytest.skip("экран жоқ")
    try:
        ui._show(True)
        assert ui.show_win is not None and ui.keys.active
        buf = io.BytesIO()
        Image.new("RGB", (1366, 768), "red").save(buf, "JPEG")
        ui.frame(buf.getvalue())
        ui._render()
        assert ui.show_label.cget("image")
        ui.set_school("№7 мектеп")
        ui._lock(True, "")
        ui._show(False)
        assert ui.show_win is None and ui.keys.active  # бұғаттау әлі тұр
        ui._lock(False, "")
        assert not ui.keys.active
    finally:
        ui.root.destroy()


def test_screen_grabber_is_created_per_thread():
    """Windows-та экранды түсіру құралын басқа ағыннан қолдануға болмайды (BitBlt қатесі)."""
    import threading

    from synyp_teacher.caster import per_thread
    made = []
    get = per_thread(lambda: made.append(object()) or made[-1])
    a = get()
    assert get() is a  # бір ағында — бір құрал
    other = []
    t = threading.Thread(target=lambda: other.append(get()))
    t.start()
    t.join()
    assert other[0] is not a and len(made) == 2


async def test_caster_restarts_immediately_after_stop():
    """Өшіріп, бірден қайта қосқанда трансляция жалғасуы керек."""
    import asyncio

    from synyp_teacher.caster import ScreenCaster
    frames = []

    async def push(f):
        frames.append(f)

    n = iter(range(10 ** 6))
    c = ScreenCaster(push, grab=lambda: str(next(n)).encode(), fps=50)
    c.loop = asyncio.get_running_loop()
    c.start()
    await asyncio.sleep(0.1)
    c.stop()
    c.start()  # ескі ағын әлі тірі болуы мүмкін
    frames.clear()
    await asyncio.sleep(0.3)
    c.stop()
    assert len(frames) > 3


def test_grab_failure_resets_the_grabber():
    """Түсіру қатесінен кейін құрал қайта жасалады (мысалы, экран ажыратылып-қосылса)."""
    from synyp_teacher.caster import per_thread
    made = []
    get = per_thread(lambda: made.append(object()) or made[-1])
    first = get()
    get.reset()
    assert get() is not first


async def test_caster_releases_grabber_when_thread_ends():
    import asyncio

    from synyp_teacher.caster import ScreenCaster

    async def push(f):
        pass

    released = []
    grab = lambda: b"x"  # noqa: E731
    grab.reset = lambda: released.append(1)
    c = ScreenCaster(push, grab=grab, fps=50)
    c.loop = asyncio.get_running_loop()
    c.start()
    await asyncio.sleep(0.05)
    c.stop()
    await asyncio.to_thread(c._thread.join, 2)
    assert released == [1]


def test_frame_keeps_full_hd_and_sharp_frame_keeps_full_colour():
    """1920 экран кішірейтілмейді; «анық» кадрда түс жартыламай сақталады (ұсақ мәтін, код анық)."""
    import io

    from PIL import Image, JpegImagePlugin

    from synyp_teacher.caster import encode_frame
    img = Image.new("RGB", (1920, 1080), (250, 250, 250))
    normal = Image.open(io.BytesIO(encode_frame(img)))
    assert normal.size == (1920, 1080)
    sharp_bytes = encode_frame(img, sharp=True)
    sharp = Image.open(io.BytesIO(sharp_bytes))
    assert JpegImagePlugin.get_sampling(sharp) == 0  # 4:4:4
    big = Image.new("RGB", (2560, 1440))
    assert Image.open(io.BytesIO(encode_frame(big))).size == (1920, 1080)


async def test_caster_sends_one_sharp_frame_when_screen_stops_changing():
    import asyncio

    from synyp_teacher.caster import ScreenCaster
    frames = []

    async def push(f):
        frames.append(f)

    screen = {"v": b"A"}
    grab = lambda: screen["v"]  # noqa: E731
    grab.sharp = lambda: screen["v"] + b"-sharp"
    c = ScreenCaster(push, grab=grab, fps=50, keepalive=0.15, sharp_after=0.1)
    c.loop = asyncio.get_running_loop()
    c.start()
    await asyncio.sleep(0.4)
    assert frames[0] == b"A" and frames.count(b"A-sharp") >= 1
    assert all(f == b"A-sharp" for f in frames[frames.index(b"A-sharp"):])  # «тірі» кадр да анық нұсқа
    screen["v"] = b"B"
    await asyncio.sleep(0.4)
    c.stop()
    i = frames.index(b"B")
    assert b"B-sharp" in frames[i:] and b"A-sharp" not in frames[i:]


def test_student_viewer_does_not_stretch_same_size_frame():
    from PIL import Image

    from synyp_agent.user_agent import fit_frame
    img = Image.new("RGB", (1920, 1080))
    assert fit_frame(img, 1920, 1080) is img  # өлшем бірдей — созылмайды
    assert fit_frame(img, 1366, 768).size == (1365, 768)
    assert fit_frame(Image.new("RGB", (1920, 1080)), 1280, 1024).size == (1280, 720)
