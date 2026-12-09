"""«Сынып — Оқушы» орнатқышы шақыратын баптау: конфиг, брандмауэр, аккаунт, автоқосылу (әкімші құқығымен)."""
import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile

from synyp.auth import derive_keys

DATA = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "Synyp")
CONFIG = os.path.join(DATA, "config.json")
STUDENT = "Oqushy"
NO_WINDOW = 0x08000000
log = logging.getLogger("synyp")


def write_config(path: str, room: str, password: str, student: str = "") -> None:
    room = " ".join((room or "").split())
    if not room:
        raise ValueError("Кабинет атауы бос")
    if len(password or "") < 6:
        raise ValueError("Құпиясөз кемінде 6 таңба")
    keys = derive_keys(password, room)  # мұғалімнің жеке кілті (hub_seed) мұнда жазылмайды
    cfg = {"room_name": room, "room": "1", "port": 8090, "hub": "", "tls": True,
           "token": keys["token"], "hub_pub": keys["hub_pub"], "student": student}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


def _task_xml(exe: str, principal: str, triggers: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>{triggers}</Triggers>
  <Principals><Principal id="Author">{principal}</Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Hidden>true</Hidden>
  </Settings>
  <Actions Context="Author"><Exec><Command>{exe}</Command></Exec></Actions>
</Task>
"""


def install_plan(root: str, student: str) -> list[tuple]:
    """Орындалатын қадамдар тізімі (тестілеуге ыңғайлы болу үшін алдымен жоспар құрылады)."""
    computer = os.environ.get("COMPUTERNAME", ".")
    steps: list[tuple] = [("firewall",)]
    if student:
        steps += [("account", student), ("autologon", student)]
        principal = (f"<UserId>{computer}\\{student}</UserId><LogonType>InteractiveToken</LogonType>"
                     "<RunLevel>LeastPrivilege</RunLevel>")
        logon = f"<LogonTrigger><UserId>{computer}\\{student}</UserId><Delay>PT5S</Delay></LogonTrigger>"
    else:  # оқушылар өз аккаунттарымен кіреді — агент кез келген пайдаланушы сессиясында іске қосылады
        principal = "<GroupId>S-1-5-32-545</GroupId><RunLevel>LeastPrivilege</RunLevel>"
        logon = "<LogonTrigger><Delay>PT5S</Delay></LogonTrigger>"
    repeat = ("<TimeTrigger><StartBoundary>2026-01-01T00:00:00</StartBoundary>"
              "<Repetition><Interval>PT1M</Interval></Repetition></TimeTrigger>")
    steps += [
        ("task_sys", _task_xml(os.path.join(root, "synyp_sys.exe"),
                               "<UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel>",
                               "<BootTrigger><Delay>PT20S</Delay></BootTrigger>")),
        ("task_user", _task_xml(os.path.join(root, "synyp_user.exe"), principal, logon + repeat)),
        ("start_sys",),
    ]
    return steps


def _run(args: list[str]) -> int:
    log.info("> %s", " ".join(args))
    return subprocess.run(args, creationflags=NO_WINDOW, check=False).returncode


def _ps(cmd: str) -> int:
    return _run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd])


def _register_task(name: str, xml: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16") as f:
        f.write(xml)
    try:
        _run(["schtasks", "/Create", "/TN", name, "/XML", f.name, "/F"])
    finally:
        os.unlink(f.name)


def execute(steps: list[tuple]) -> None:
    import winreg
    for step in steps:
        kind = step[0]
        if kind == "firewall":
            _run(["netsh", "advfirewall", "firewall", "delete", "rule", "name=Synyp UDP 8091"])
            _run(["netsh", "advfirewall", "firewall", "add", "rule", "name=Synyp UDP 8091", "dir=in",
                  "action=allow", "protocol=UDP", "localport=8091"])
        elif kind == "account":
            user = step[1]
            _ps(f"if (-not (Get-LocalUser -Name '{user}' -ErrorAction SilentlyContinue)) {{"
                f" New-LocalUser -Name '{user}' -FullName 'Оқушы' -NoPassword -UserMayNotChangePassword"
                f" -AccountNeverExpires | Out-Null; Set-LocalUser -Name '{user}' -PasswordNeverExpires $true;"
                f" Add-LocalGroupMember -SID 'S-1-5-32-545' -Member '{user}' -ErrorAction SilentlyContinue }}")
        elif kind == "autologon":
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon",
                                0, winreg.KEY_SET_VALUE) as k:
                for name, value in (("AutoAdminLogon", "1"), ("DefaultUserName", step[1]), ("DefaultPassword", ""),
                                    ("DefaultDomainName", os.environ.get("COMPUTERNAME", ""))):
                    winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        elif kind == "task_sys":
            _register_task("Synyp System", step[1])
        elif kind == "task_user":
            _register_task("Synyp User", step[1])
        elif kind == "start_sys":
            _run(["schtasks", "/Run", "/TN", "Synyp System"])


def protect_config(path: str) -> None:
    """Оқушы конфигті оқи алады, бірақ өзгерте алмайды."""
    _run(["icacls", DATA, "/grant", "*S-1-5-32-545:(OI)(CI)M"])  # логтар үшін
    _run(["icacls", path, "/inheritance:r", "/grant:r", "*S-1-5-32-544:F", "*S-1-5-18:F", "*S-1-5-32-545:R"])


def uninstall() -> None:
    from synyp_agent.hosts import apply_block
    from synyp_agent.sys_agent import HOSTS, clear_student_policies
    for name in ("Synyp System", "Synyp User"):
        _run(["schtasks", "/End", "/TN", name])
        _run(["schtasks", "/Delete", "/TN", name, "/F"])
    _run(["taskkill", "/F", "/IM", "synyp_user.exe"])
    _run(["taskkill", "/F", "/IM", "synyp_sys.exe"])
    try:
        with open(HOSTS, encoding="utf-8", errors="replace") as f:
            old = f.read()
        new = apply_block(old, [], False)
        if new != old:
            with open(HOSTS, "w", encoding="utf-8") as f:
                f.write(new)
            _run(["ipconfig", "/flushdns"])
    except OSError as e:
        log.warning("hosts тазаланбады: %s", e)
    _run(["netsh", "advfirewall", "firewall", "delete", "rule", "name=Synyp UDP 8091"])
    _run(["netsh", "advfirewall", "firewall", "delete", "rule", "name=Synyp Internet Off"])  # интернет қайта ашылсын
    try:
        with open(CONFIG, encoding="utf-8") as f:
            student = json.load(f).get("student", "")
    except (OSError, ValueError):
        student = ""
    if student:
        clear_student_policies(student)
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon",
                            0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "AutoAdminLogon", 0, winreg.REG_SZ, "0")
    try:
        os.remove(CONFIG)
    except OSError:
        pass


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="synyp_setup")
    p.add_argument("--room", default="")
    p.add_argument("--password", default="")
    p.add_argument("--student-account", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    p.add_argument("--root", default=os.path.dirname(os.path.abspath(sys.argv[0])))
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    os.makedirs(DATA, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(os.path.join(DATA, "setup.log"), encoding="utf-8")])
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.uninstall:
            uninstall()
            return 0
        student = STUDENT if args.student_account else ""
        write_config(CONFIG, args.room, args.password, student)
        protect_config(CONFIG)
        execute(install_plan(args.root, student))
        log.info("дайын: %s", args.room)
        return 0
    except Exception:
        log.exception("баптау сәтсіз")
        return 1


if __name__ == "__main__":
    sys.exit(main())
