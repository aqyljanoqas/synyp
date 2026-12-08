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


# Оқушы аккаунтында Диспетчер задач пен реестр редакторы жабық болады (агентті өшіре алмасын).
STUDENT_POLICIES = [
    (r"Software\Microsoft\Windows\CurrentVersion\Policies\System", "DisableTaskMgr", 1),
    (r"Software\Microsoft\Windows\CurrentVersion\Policies\System", "DisableRegistryTools", 1),
]


def user_sid(user: str) -> str:
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.windll.advapi32
    sid = ctypes.create_string_buffer(256)
    sid_size, dom_size, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
    dom = ctypes.create_unicode_buffer(256)
    if not advapi.LookupAccountNameW(None, user, sid, ctypes.byref(sid_size), dom, ctypes.byref(dom_size),
                                     ctypes.byref(use)):
        raise OSError(f"{user} аккаунты табылмады")
    out = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(out)):
        raise OSError("SID алынбады")
    value = out.value
    ctypes.windll.kernel32.LocalFree(out)
    return value


def apply_student_policies(user: str, on: bool = True) -> None:
    """Оқушы кірген кезде (оның реестр бөлігі жүктелгенде) саясаттарды қояды не алады."""
    import winreg
    sid = user_sid(user)
    for path, name, value in STUDENT_POLICIES:
        try:
            with winreg.CreateKeyEx(winreg.HKEY_USERS, f"{sid}\\{path}", 0, winreg.KEY_SET_VALUE) as k:
                if on:
                    winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
                else:
                    try:
                        winreg.DeleteValue(k, name)
                    except FileNotFoundError:
                        pass
        except OSError:
            pass  # оқушы әлі кірмеген — реестр бөлігі жүктелмеген


def clear_student_policies(user: str) -> None:
    try:
        apply_student_policies(user, on=False)
    except OSError:
        pass


# Интернетті жабу: жергілікті желі (мұғалім компьютері, принтер) жұмыс істей береді, тек сыртқы мекенжайлар жабылады.
INTERNET_RULE = "Synyp Internet Off"
PUBLIC_V4 = ["1.0.0.0-9.255.255.255", "11.0.0.0-126.255.255.255", "128.0.0.0-169.253.255.255",
             "169.255.0.0-172.15.255.255", "172.32.0.0-192.167.255.255", "192.169.0.0-223.255.255.255"]
PUBLIC_V6 = ["2000::/3"]


def internet_rule_args(off: bool) -> list[list[str]]:
    cmds = [["netsh", "advfirewall", "firewall", "delete", "rule", f"name={INTERNET_RULE}"]]
    if off:
        cmds += [["netsh", "advfirewall", "set", "allprofiles", "state", "on"],
                 ["netsh", "advfirewall", "firewall", "add", "rule", f"name={INTERNET_RULE}", "dir=out",
                  "action=block", "profile=any", "enable=yes", "remoteip=" + ",".join(PUBLIC_V4 + PUBLIC_V6)]]
    return cmds


class SysAgent:
    def __init__(self, hosts_path: str = HOSTS, run=None):
        self.hosts_path = hosts_path
        self.run = run or (lambda args: subprocess.run(args, creationflags=NO_WINDOW, check=False))
        self.ws = None
        self.state = None
        self.net_off = None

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
        elif d.get("t") == "internet":
            off = not bool(d.get("on", True))
            if off != self.net_off:
                self.net_off = off
                for cmd in internet_rule_args(off):
                    await asyncio.to_thread(self.run, cmd)
                log.info("интернет %s", "жабылды" if off else "ашылды")
        elif d.get("t") == "power" and d.get("action") in ("shutdown", "restart"):
            self.run(["shutdown", "/s" if d["action"] == "shutdown" else "/r", "/f", "/t", "5"])

    async def guard_student(self, user: str, every: float = 30, apply=None) -> None:
        apply = apply or apply_student_policies
        while True:
            try:
                await asyncio.to_thread(apply, user)
            except Exception as e:
                log.warning("оқушы саясаттары қойылмады: %s", e)
            await asyncio.sleep(every)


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
    cfg = load_config()
    agent = SysAgent()

    async def run():
        if cfg.get("student"):
            asyncio.create_task(agent.guard_student(cfg["student"]))
        await serve_forever(cfg, "sys", agent)

    asyncio.run(run())


if __name__ == "__main__":
    main()
