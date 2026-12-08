"""Wake-on-LAN: желі арқылы компьютерді қосу («сиқырлы пакет»)."""
import ipaddress
import re
import socket


def normalize_mac(mac: str) -> str:
    h = re.sub(r"[^0-9A-Fa-f]", "", mac or "")
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper() if len(h) == 12 else ""


def magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(normalize_mac(mac).replace(":", "")) * 16


def wake(pcs: list[dict]) -> int:
    """Пакеттерді жалпы және подсеть бойынша broadcast-қа жібереді. Қанша компьютерге жіберілгенін қайтарады."""
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for pc in pcs:
            if not normalize_mac(pc.get("mac", "")):
                continue
            pkt = magic_packet(pc["mac"])
            targets = {"255.255.255.255"}
            try:
                targets.add(str(ipaddress.ip_network(f"{pc.get('ip')}/24", strict=False).broadcast_address))
            except ValueError:
                pass
            for t in targets:
                for port in (9, 7):
                    try:
                        s.sendto(pkt, (t, port))
                    except OSError:
                        pass
            sent += 1
    return sent
