"""Мұғалім компьютері желіге «мен осындамын» деп хабарлайды (UDP broadcast), оқушы агенті оны тауып алады."""
import asyncio
import json
import logging
import socket

from synyp.auth import norm_room

BEACON_PORT = 8091
VERSION = 1
log = logging.getLogger("synyp")


def make_beacon(room: str, port: int, hub_id: str) -> bytes:
    return json.dumps({"synyp": VERSION, "room": room, "port": int(port), "id": hub_id},
                      ensure_ascii=False).encode()


def parse_beacon(raw: bytes) -> dict | None:
    if len(raw) > 1024:
        return None
    try:
        d = json.loads(raw.decode())
        if d.get("synyp") != VERSION:
            return None
        port = int(d["port"])
        room, hub_id = str(d["room"])[:80], str(d["id"])[:64]
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        return None
    if not 1 <= port <= 65535 or not room:
        return None
    return {"room": room, "port": port, "id": hub_id}


def _udp_socket(port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # бір компьютердегі екі агент те тыңдай алсын
    s.bind(("", port))
    s.setblocking(False)
    return s


async def find_hub(room: str, timeout: float = 10, port: int = BEACON_PORT) -> tuple[str, int] | None:
    """Кабинет атауы сәйкес келетін маякты күтеді; (ip, порт) немесе None қайтарады."""
    want = norm_room(room)
    loop = asyncio.get_running_loop()
    sock = _udp_socket(port)
    try:
        end = loop.time() + timeout
        while (left := end - loop.time()) > 0:
            try:
                data, (ip, _) = await asyncio.wait_for(loop.sock_recvfrom(sock, 2048), left)
            except asyncio.TimeoutError:
                break
            b = parse_beacon(data)
            if b and norm_room(b["room"]) == want:
                return ip, b["port"]
        return None
    finally:
        sock.close()


async def announce_forever(room_getter, port: int, hub_id: str, every: float = 2.0,
                           targets=(("255.255.255.255", BEACON_PORT),)) -> None:
    """Мұғалім жағы: әр 2 секунд сайын маяк жібереді. room_getter — кабинет атауын қайтаратын функция."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        while True:
            data = make_beacon(room_getter(), port, hub_id)
            for t in targets:
                try:
                    sock.sendto(data, t)
                except OSError as e:
                    log.debug("маяк жіберілмеді: %s", e)
            await asyncio.sleep(every)
    finally:
        sock.close()
