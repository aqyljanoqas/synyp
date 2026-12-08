"""SYSTEM ретінде жұмыс істейтін агент: сайттарды бұғаттау (hosts), өшіру/қайта қосу."""
import asyncio
import logging
import os
import subprocess

from synyp_agent.hosts import apply_block

log = logging.getLogger("synyp")
HOSTS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "drivers", "etc", "hosts")
NO_WINDOW = 0x08000000

# Браузерлер DNS-ті HTTPS арқылы сұраса, hosts файлын айналып өтеді — оны өшіреміз.
POLICIES = [
    (r"SOFTWARE\Policies\Google\Chrome", "DnsOverHttpsMode", "off"),
    (r"SOFTWARE\Policies\Microsoft\Edge", "DnsOverHttpsMode", "off"),
    (r"SOFTWARE\Policies\Yandex\YandexBrowser", "DnsOverHttpsMode", "off"),
]


class SysAgent:
    def __init__(self, hosts_path: str = HOSTS, run=None):
        self.hosts_path = hosts_path
        self.run = run or (lambda args: subprocess.run(args, creationflags=NO_WINDOW, check=False))
        self.ws = None
        self.state = None

    def apply(self, on: bool, sites: list[str]) -> bool:
        with open(self.hosts_path, encoding="utf-8", errors="replace") as f:
            old = f.read()
        new = apply_block(old, sites, on)
        if new == old:
            return False
        with open(self.hosts_path, "w", encoding="utf-8") as f:
            f.write(new)
        self.run(["ipconfig", "/flushdns"])
        return True

    async def handle(self, d: dict) -> None:
        if d.get("t") == "block":
            key = (bool(d.get("on")), tuple(d.get("sites", [])))
            if key != self.state:
                self.state = key
                changed = await asyncio.to_thread(self.apply, key[0], list(key[1]))
                if changed:
                    log.info("сайттар %s", "жабылды" if key[0] else "ашылды")
        elif d.get("t") == "power" and d.get("action") in ("shutdown", "restart"):
            self.run(["shutdown", "/s" if d["action"] == "shutdown" else "/r", "/f", "/t", "5"])


def set_policies() -> None:
    import winreg
    for path, name, value in POLICIES:
        try:
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        except OSError as e:
            log.warning("саясат қойылмады %s: %s", path, e)
    try:  # Firefox
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS",
                                0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Enabled", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(k, "Locked", 0, winreg.REG_DWORD, 1)
    except OSError:
        pass


def main() -> None:
    from synyp_agent.common import load_config, serve_forever, setup_logging
    setup_logging("system")
    set_policies()
    asyncio.run(serve_forever(load_config(), "sys", SysAgent()))


if __name__ == "__main__":
    main()
