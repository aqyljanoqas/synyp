import asyncio
import json
import socket

import pytest

from synyp.auth import agent_proof, derive_token, new_nonce, norm_room
from synyp.discovery import BEACON_PORT, make_beacon, parse_beacon


def test_derive_token_is_stable_and_room_bound():
    t = derive_token("Құпия-123", "10-кабинет")
    assert t == derive_token("Құпия-123", "  10-Кабинет ")
    assert t != derive_token("Құпия-123", "11-кабинет")
    assert t != derive_token("құпия-123", "10-кабинет")  # құпиясөздің әріп регистрі маңызды
    assert len(t) == 64 and "Құпия" not in t


def test_norm_room():
    assert norm_room("  10-Кабинет ") == "10-кабинет"
    assert norm_room("Информатика   1") == "информатика 1"


def test_proofs_differ_by_direction_and_nonce():
    tok = derive_token("pw", "r")
    a, b = new_nonce(), new_nonce()
    assert a != b and len(a) >= 16
    assert agent_proof(tok, a, b) != agent_proof(tok, b, a)
    assert agent_proof(tok, a, b, "fp1") != agent_proof(tok, a, b, "fp2")
    assert agent_proof(tok, a, b) == agent_proof(tok, a, b)


def test_beacon_roundtrip_and_rejects_garbage():
    raw = make_beacon("10-кабинет", 8090, "abc123")
    assert len(raw) < 512
    assert parse_beacon(raw) == {"room": "10-кабинет", "port": 8090, "id": "abc123"}
    assert parse_beacon(b"hello") is None
    assert parse_beacon(json.dumps({"synyp": 2, "room": "x", "port": 1, "id": "i"}).encode()) is None
    assert parse_beacon(json.dumps({"synyp": 1, "room": "x", "port": 99999, "id": "i"}).encode()) is None
    assert parse_beacon(b"x" * 5000) is None


async def test_find_hub_listens_for_matching_room():
    from synyp.discovery import find_hub
    port = _free_udp_port()

    async def announce():
        await asyncio.sleep(0.1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(make_beacon("Басқа кабинет", 9000, "x"), ("127.0.0.1", port))
            s.sendto(make_beacon("10-Кабинет", 8095, "y"), ("127.0.0.1", port))

    task = asyncio.create_task(announce())
    found = await find_hub("10-кабинет", timeout=2, port=port)
    await task
    assert found == ("127.0.0.1", 8095)


async def test_find_hub_times_out():
    from synyp.discovery import find_hub
    assert await find_hub("жоқ", timeout=0.3, port=_free_udp_port()) is None


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_beacon_port_constant():
    assert BEACON_PORT == 8091
