import asyncio
import io
import json
import os
import zipfile

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from synyp.auth import sign
from synyp.files import safe_extract
from synyp_agent.files import build_collect_zip, record_received, safe_name, unique_path

from tests.test_synyp_hub import TOKEN, agent, console, next_json


# ---------------- таза функциялар ----------------
def test_safe_name():
    assert safe_name(r"..\..\Windows\evil.exe") == "evil.exe"
    assert safe_name("a/b/тапсырма:1?.docx") == "тапсырма_1_.docx"
    assert safe_name("   ") == "файл"
    assert safe_name("CON") == "_CON"


def test_unique_path(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "a (2).txt").write_text("x")
    assert unique_path(str(tmp_path), "a.txt") == str(tmp_path / "a (3).txt")
    assert unique_path(str(tmp_path), "b.txt") == str(tmp_path / "b.txt")


def test_collect_skips_unchanged_teacher_files(tmp_path):
    f = tmp_path / "тапсырма.docx"
    f.write_bytes(b"teacher")
    record_received(str(tmp_path), "тапсырма.docx")
    (tmp_path / "жауап.py").write_text("print(1)")
    sub = tmp_path / "сурет"
    sub.mkdir()
    (sub / "1.png").write_bytes(b"png")
    data, count = build_collect_zip(str(tmp_path))
    names = sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert names == ["жауап.py", "сурет/1.png"] and count == 2
    f.write_bytes(b"teacher + student edits")  # оқушы өзгертсе — жиналады
    os.utime(f, (1, 2_000_000_000))
    names = zipfile.ZipFile(io.BytesIO(build_collect_zip(str(tmp_path))[0])).namelist()
    assert "тапсырма.docx" in names


def test_safe_extract_blocks_path_escape(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ok/жауап.txt", "1")
        z.writestr("../../evil.txt", "x")
        z.writestr("/abs.txt", "x")
    dest = tmp_path / "PC-01"
    assert safe_extract(buf.getvalue(), str(dest)) == 1
    assert (dest / "ok" / "жауап.txt").read_text() == "1"
    assert not (tmp_path / "evil.txt").exists()


# ---------------- орталық ----------------
@pytest.fixture
async def fenv(tmp_path):
    from synyp.hub import Hub, make_app
    from synyp.store import SynypStore
    store = SynypStore(str(tmp_path / "synyp.json"))
    store.set_room_password("1", "room1")
    hub = Hub(store, token=TOKEN, collect_dir=str(tmp_path / "жұмыстар"))
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    yield client, hub, tmp_path
    await client.close()


async def test_send_file_to_class(fenv):
    client, hub, tmp = fenv
    u1, u2 = await agent(client, "PC-01"), await agent(client, "PC-02")
    c = await console(client)
    form = FormData()
    form.add_field("file", b"hello" * 1000, filename="Тапсырма 1.docx")
    r = await client.post("/api/send-file?room=1&hosts=PC-02", data=form)
    assert r.status == 200 and (await r.json())["count"] == 1
    d = await next_json(u2, "file")
    assert d["name"] == "Тапсырма 1.docx" and d["size"] == 5000
    with pytest.raises(asyncio.TimeoutError):
        await next_json(u1, "file", timeout=0.3)
    ok = await client.get(d["path"], params={"sig": sign(TOKEN, "file", d["id"])})
    assert ok.status == 200 and await ok.read() == b"hello" * 1000
    assert (await client.get(d["path"], params={"sig": "bad"})).status == 403
    await u2.send_json({"t": "got", "id": d["id"]})
    got = await next_json(c, "file_got")
    assert got["host"] == "PC-02" and got["id"] == d["id"]


async def test_send_file_needs_login(fenv):
    client, *_ = fenv
    form = FormData()
    form.add_field("file", b"x", filename="a.txt")
    assert (await client.post("/api/send-file?room=1", data=form)).status == 401


async def test_collect_work(fenv):
    client, hub, tmp = fenv
    u1 = await agent(client, "PC-01")
    c = await console(client)
    await c.send_json({"t": "cmd", "action": "collect"})
    d = await next_json(u1, "collect")
    assert (await next_json(c, "done"))["count"] == 1
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("жауап.py", "print(1)")
    bad = await client.post(d["path"], params={"host": "PC-01", "sig": "x"}, data=buf.getvalue())
    assert bad.status == 403
    r = await client.post(d["path"], params={"host": "PC-01", "sig": sign(TOKEN, "up", d["id"], "PC-01")},
                          data=buf.getvalue())
    assert r.status == 200
    msg = await next_json(c, "collected")
    assert msg["host"] == "PC-01" and msg["count"] == 1
    saved = [os.path.join(dp, f) for dp, _, fs in os.walk(tmp / "жұмыстар") for f in fs]
    assert len(saved) == 1 and saved[0].endswith(os.path.join("PC-01", "жауап.py"))


# ---------------- агент ----------------
async def test_user_agent_receives_and_sends_files(fenv, monkeypatch, tmp_path):
    from synyp_agent import files as agent_files
    from synyp_agent.user_agent import UserAgent
    client, hub, tmp = fenv
    desk = tmp_path / "desk"
    monkeypatch.setattr(agent_files, "class_folder", lambda: str(desk))

    class UI:
        def __init__(self):
            self.msgs = []

        def message(self, text):
            self.msgs.append(text)

        def lock(self, on, text=""):
            pass

    opened = []
    ui = UI()
    a = UserAgent(ui=ui, capture=lambda w, q: b"", opener=lambda u: None, killer=lambda r: 0,
                  power=lambda x: None, title=lambda: "", folder_opener=opened.append)
    a.base_url, a.token = f"http://127.0.0.1:{client.port}", TOKEN
    sent = []

    class WS:
        async def send_json(self, d):
            sent.append(d)

    a.ws = WS()
    form = FormData()
    form.add_field("file", "сабақ".encode(), filename="сабақ.txt")
    c = await console(client)
    u = await agent(client, "PC-09")
    await client.post("/api/send-file?room=1", data=form)
    d = await next_json(u, "file")
    await a.handle(d)
    assert (desk / "сабақ.txt").read_text(encoding="utf-8") == "сабақ"
    assert sent[-1] == {"t": "got", "id": d["id"]} and opened == [str(desk)] and "сабақ.txt" in ui.msgs[-1]
    (desk / "менің жұмысым.py").write_text("print('сәлем')", encoding="utf-8")
    await c.send_json({"t": "cmd", "action": "collect", "hosts": ["PC-09"]})
    col = await next_json(u, "collect")
    import socket
    monkeypatch.setattr(socket, "gethostname", lambda: "PC-09")
    await a.handle(col)
    msg = await next_json(c, "collected")
    assert msg["count"] == 1  # мұғалімнің өзгермеген файлы жиналмады
    await a.stop()
