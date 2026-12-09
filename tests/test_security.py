"""Қауіпсіздік: мұғалімнің жеке кілті, TLS арнасына байлау, құпиясөзді іріктеуден қорғау."""
import asyncio
import json
import ssl

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from synyp.auth import agent_proof, derive_keys, hub_public, hub_sign, hub_verify, new_nonce
from synyp.hub import Hub, make_app
from synyp.store import SynypStore


def test_keys_split_student_part_from_teacher_part():
    k = derive_keys("құпиясөз1", "Каб 1")
    assert set(k) == {"token", "hub_seed", "hub_pub"}
    assert k["hub_pub"] == hub_public(k["hub_seed"])
    assert k["token"] != k["hub_seed"]
    assert derive_keys("құпиясөз1", " каб  1")["hub_pub"] == k["hub_pub"]
    assert derive_keys("басқа1", "Каб 1")["hub_pub"] != k["hub_pub"]


def test_hub_signature_is_bound_to_nonces_and_tls_channel():
    k = derive_keys("құпиясөз1", "Каб 1")
    a, b = new_nonce(), new_nonce()
    sig = hub_sign(k["hub_seed"], a, b, "fp1")
    assert hub_verify(k["hub_pub"], sig, a, b, "fp1")
    assert not hub_verify(k["hub_pub"], sig, a, b, "fp2")  # басқа сертификат (ортада тұрған адам)
    assert not hub_verify(k["hub_pub"], sig, b, a, "fp1")
    assert not hub_verify(k["hub_pub"], "00" * 64, a, b, "fp1")
    assert not hub_verify(k["hub_pub"], "жарамсыз", a, b, "fp1")


async def test_student_with_stolen_agent_key_cannot_pose_as_teacher(tmp_path, caplog):
    """Оқушы config.json-дағы кілтті оқыса да, «жалған мұғалім» бола алмайды."""
    import logging

    from synyp_agent.common import serve_forever
    k = derive_keys("құпиясөз1", "Каб 1")
    stolen = k["token"]

    async def rogue(request):  # оқушы тек агент кілтін біледі — мұғалімнің жеке кілті жоқ
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        from synyp.auth import hub_sign as hs
        fake_seed = stolen  # ең жақсы болжамы: агент кілтін қолдану
        a = request.headers["X-Synyp-Nonce"]
        await ws.send_json({"t": "challenge", "n": "cd" * 16, "sig": hs(fake_seed, a, "cd" * 16, "")})
        await ws.send_json({"t": "lock", "on": True})
        await asyncio.sleep(1)
        return ws

    app = web.Application()
    app.router.add_get("/ws/agent", rogue)
    server = TestServer(app)
    await server.start_server()
    handled = []

    class Dummy:
        ws = None

        async def handle(self, d):
            handled.append(d)

    caplog.set_level(logging.INFO, logger="synyp")
    cfg = {"hub": "127.0.0.1", "port": server.port, "room": "1", "token": stolen, "hub_pub": k["hub_pub"]}
    task = asyncio.create_task(serve_forever(cfg, "user", Dummy()))
    try:
        for _ in range(40):
            if any("бөтен" in r.getMessage() for r in caplog.records):
                break
            await asyncio.sleep(0.05)
        assert handled == [] and any("бөтен" in r.getMessage() for r in caplog.records)
    finally:
        task.cancel()
        await server.close()


async def test_agent_connects_over_tls_and_pins_certificate(tmp_path):
    from synyp_agent.common import serve_forever
    from synyp_teacher.tlscert import ensure_cert
    cert, key, fp = ensure_cert(str(tmp_path))
    assert ensure_cert(str(tmp_path))[2] == fp  # қайта жасалмайды
    k = derive_keys("құпиясөз1", "Каб 1")
    store = SynypStore(str(tmp_path / "s.json"))
    hub = Hub(store, token=k["token"], hub_seed=k["hub_seed"], cert_fp=fp)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)
    runner = web.AppRunner(make_app(hub))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=ctx)
    await site.start()
    port = runner.addresses[0][1]

    class Dummy:
        ws = None
        base_url = token = ""
        ssl = None

        async def handle(self, d):
            pass

    agent = Dummy()
    cfg = {"hub": "127.0.0.1", "port": port, "room": "1", "token": k["token"], "hub_pub": k["hub_pub"], "tls": True}
    task = asyncio.create_task(serve_forever(cfg, "sys", agent))
    try:
        for _ in range(60):
            if store.pcs_in("1"):
                break
            await asyncio.sleep(0.05)
        assert len(store.pcs_in("1")) == 1
        assert agent.base_url.startswith("https://") and agent.ssl is not None
        import aiohttp
        store.set_room_password("1", "дұрыс-құпия")
        async with aiohttp.ClientSession() as c:
            r = await c.post(f"https://127.0.0.1:{port}/api/login", ssl=False,
                             json={"room": "1", "password": "дұрыс-құпия"})
            assert r.status == 200 and "Secure" in r.headers["Set-Cookie"]
            # файл алмасу тек мұғалімнің сертификатына сенеді
            assert (await c.get(f"https://127.0.0.1:{port}/", ssl=agent.ssl)).status == 200
            with pytest.raises(aiohttp.ServerFingerprintMismatch):
                await c.get(f"https://127.0.0.1:{port}/", ssl=aiohttp.Fingerprint(b"\x00" * 32))
    finally:
        task.cancel()
        await runner.cleanup()


async def test_hub_rejects_agent_bound_to_other_channel(tmp_path):
    k = derive_keys("құпиясөз1", "Каб 1")
    hub = Hub(SynypStore(str(tmp_path / "s.json")), token=k["token"], hub_seed=k["hub_seed"], cert_fp="real-fp")
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    try:
        a = new_nonce()
        ws = await client.ws_connect("/ws/agent", headers={"X-Synyp-Nonce": a})
        ch = json.loads((await ws.receive()).data)
        await ws.send_json({"t": "hello", "kind": "user", "host": "PC-1", "room": "1",
                            "auth": agent_proof(k["token"], a, ch["n"], "mitm-fp")})
        msg = await ws.receive()
        assert msg.type.name in ("CLOSE", "CLOSED")
    finally:
        await client.close()


async def test_login_locks_out_after_repeated_failures(tmp_path):
    store = SynypStore(str(tmp_path / "s.json"))
    store.set_room_password("1", "дұрыс-құпия")
    hub = Hub(store, token=derive_keys("x1x1x1", "y")["token"])
    hub.login_delay = 0
    client = TestClient(TestServer(make_app(hub)))
    await client.start_server()
    try:
        for _ in range(5):
            assert (await client.post("/api/login", json={"room": "1", "password": "қате"})).status == 403
        r = await client.post("/api/login", json={"room": "1", "password": "дұрыс-құпия"})
        assert r.status == 429  # дұрыс құпиясөз де бұғатталған уақытта өтпейді
        hub.fails.clear()
        assert (await client.post("/api/login", json={"room": "1", "password": "дұрыс-құпия"})).status == 200
    finally:
        await client.close()


def test_setup_stores_only_student_part(tmp_path):
    from synyp_agent import setup
    p = tmp_path / "config.json"
    setup.write_config(str(p), "Каб 1", "құпиясөз1")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    k = derive_keys("құпиясөз1", "Каб 1")
    assert cfg["token"] == k["token"] and cfg["hub_pub"] == k["hub_pub"] and cfg["tls"] is True
    assert k["hub_seed"] not in p.read_text(encoding="utf-8")
