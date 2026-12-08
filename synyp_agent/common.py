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
    return f"ws://{cfg['hub']}:{cfg['port']}/ws/agent"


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


async def serve_forever(cfg: dict, kind: str, agent) -> None:
    """Орталыққа қосылып, командаларды agent.handle-ға береді. Байланыс үзілсе — қайта қосылады."""
    delay = 2
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(ws_url(cfg), headers={"X-Synyp-Token": cfg["token"]},
                                              heartbeat=30, max_msg_size=8 * 1024 * 1024) as ws:
                    await ws.send_json({"t": "hello", "kind": kind, **identity(cfg)})
                    agent.ws = ws
                    delay = 2
                    log.info("орталыққа қосылды")
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                await agent.handle(json.loads(msg.data))
                            except Exception:
                                log.exception("команда орындалмады")
                    if ws.close_code == 4001:
                        log.error("орталық қабылдамады: TOKEN сәйкес емес — config.json ішіндегі token мәнін "
                                  "боттағы «🔑 Орнату коды» бойынша түзетіңіз")
                        delay = 30
                    elif ws.close_code == 4002:
                        log.error("орталық қабылдамады: кабинет нөмірі (room) не компьютер аты жарамсыз")
                        delay = 30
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
