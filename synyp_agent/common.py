"""Баптаулар, желідегі мекенжай және орталыққа қайта-қайта қосылу циклі."""
import asyncio
import json
import logging
import os
import socket

import aiohttp

DEFAULT_CONFIG = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Synyp", "config.json")
log = logging.getLogger("synyp")


def load_config(path: str = DEFAULT_CONFIG) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("port", 8090)
    return cfg


def ws_url(cfg: dict) -> str:
    return f"{'wss' if cfg.get('tls') else 'ws'}://{cfg['hub']}:{cfg['port']}/ws/agent"


def peer_fingerprint(ws) -> str:
    """TLS сертификатының sha256 ізі (TLS жоқ болса — бос жол)."""
    import hashlib
    obj = ws.get_extra_info("ssl_object")
    if obj is None:
        return ""
    der = obj.getpeercert(binary_form=True)
    return hashlib.sha256(der).hexdigest() if der else ""


def identity(cfg: dict) -> dict:
    """Компьютердің аты, орталыққа қарайтын IP және сол желі картасының MAC-адресі (Wake-on-LAN үшін)."""
    ip = mac = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((cfg["hub"], int(cfg["port"])))
            ip = s.getsockname()[0]
        import psutil
        for addrs in psutil.net_if_addrs().values():
            if any(a.family == socket.AF_INET and a.address == ip for a in addrs):
                mac = next((a.address for a in addrs if a.family == psutil.AF_LINK), "")
                break
    except Exception:
        pass
    return {"host": socket.gethostname(), "room": str(cfg["room"]), "ip": ip, "mac": mac}


class _Rejected(Exception):
    pass


async def _locate(cfg: dict) -> None:
    """Кабинет атауы берілсе, мұғалім компьютерін желіден іздейді (IP өзгерсе де табады)."""
    if not cfg.get("room_name"):
        return
    from synyp.discovery import find_hub
    found = await find_hub(cfg["room_name"], timeout=6)
    if found:
        if (cfg.get("hub"), cfg.get("port")) != found:
            log.info("мұғалім компьютері табылды: %s:%s", *found)
        cfg["hub"], cfg["port"] = found
    elif not cfg.get("hub"):
        raise ConnectionError(f"«{cfg['room_name']}» кабинетінің мұғалім компьютері желіде табылмады")


async def serve_forever(cfg: dict, kind: str, agent) -> None:
    """Орталықты тауып, бір-бірін тексеріп, командаларды agent.handle-ға береді. Үзілсе — қайта қосылады."""
    from synyp.auth import agent_proof, hub_verify, new_nonce
    delay = 2
    while True:
        try:
            await _locate(cfg)
            a_nonce = new_nonce()
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(ws_url(cfg), headers={"X-Synyp-Nonce": a_nonce}, ssl=False,
                                              heartbeat=30, max_msg_size=8 * 1024 * 1024) as ws:
                    # Сертификатты өзіміз тексереміз: мұғалімнің қолтаңбасы осы сертификаттың ізіне байланған.
                    fp = peer_fingerprint(ws)
                    first = await asyncio.wait_for(ws.receive(), 15)
                    ch = json.loads(first.data) if first.type == aiohttp.WSMsgType.TEXT else {}
                    if ch.get("t") != "challenge" or not cfg.get("hub_pub") or \
                            not hub_verify(cfg["hub_pub"], str(ch.get("sig", "")), a_nonce, str(ch.get("n", "")), fp):
                        log.error("бөтен орталық: мұғалімнің кілтімен қол қойылмаған — командалары орындалмайды")
                        delay = 30
                        raise _Rejected
                    await ws.send_json({"t": "hello", "kind": kind, **identity(cfg),
                                        "auth": agent_proof(cfg["token"], a_nonce, ch["n"], fp)})
                    agent.ws = ws
                    if hasattr(agent, "base_url"):
                        agent.base_url = f"{'https' if fp else 'http'}://{cfg['hub']}:{cfg['port']}"
                        agent.token = cfg["token"]
                        agent.ssl = aiohttp.Fingerprint(bytes.fromhex(fp)) if fp else None
                    delay = 2
                    log.info("орталыққа қосылды")
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                await agent.handle(json.loads(msg.data))
                            except Exception:
                                log.exception("команда орындалмады")
                        elif msg.type == aiohttp.WSMsgType.BINARY and hasattr(agent, "handle_binary"):
                            await agent.handle_binary(msg.data)
                    if ws.close_code == 4001:
                        log.error("орталық қабылдамады: кабинет атауы не құпиясөзі сәйкес емес — "
                                  "«Сынып-Оқушы» орнатқышын дұрыс құпиясөзбен қайта іске қосыңыз")
                        delay = 30
                    elif ws.close_code == 4002:
                        log.error("орталық қабылдамады: компьютер аты жарамсыз")
                        delay = 30
        except _Rejected:
            pass
        except Exception as e:
            log.warning("байланыс жоқ: %s", e)
        finally:
            agent.ws = None
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)


def setup_logging(name: str) -> None:
    folder = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Synyp")
    try:
        os.makedirs(folder, exist_ok=True)
        handler = logging.FileHandler(os.path.join(folder, f"{name}.log"), encoding="utf-8")
    except OSError:  # оқушы аккаунты ProgramData-ға жаза алмауы мүмкін
        handler = logging.FileHandler(os.path.join(os.environ.get("TEMP", "."), f"synyp-{name}.log"), encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
