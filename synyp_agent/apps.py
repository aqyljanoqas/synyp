"""Оқушы жағы: бағдарламаларды ашу, тек рұқсат етілгендерін қалдыру, дыбысты өшіру."""
import glob
import logging
import os
import re

log = logging.getLogger("synyp")

# Пульттегі «Бағдарламаны ашу» батырмаларына сәйкес іздеу жолдары (Program Files ішінде)
PRESETS = {
    "thonny": ["Thonny/thonny.exe"],
    "scratch": ["Scratch 3/Scratch 3.exe", "Scratch Desktop/Scratch Desktop.exe"],
    "inkscape": ["Inkscape/bin/inkscape.exe"],
    "paintnet": ["paint.net/paintdotnet.exe"],
    "sketchup": ["SketchUp/SketchUp */SketchUp.exe"],
    "ev3": ["LEGO*/*EV3*.exe", "LEGO*/*/*EV3*.exe"],
    "libreoffice": ["LibreOffice/program/soffice.exe"],
}

# Бұлар ешқашан жабылмайды (Windows-тың өз терезелері және «Сынып»)
SAFE = {"explorer.exe", "synyp_user.exe", "synyp_sys.exe", "shellexperiencehost.exe",
        "startmenuexperiencehost.exe", "searchapp.exe", "searchui.exe", "searchhost.exe",
        "textinputhost.exe", "applicationframehost.exe", "lockapp.exe", "ctfmon.exe", "sihost.exe",
        "dwm.exe", "msedgewebview2.exe", "systemsettings.exe", "pythonw.exe"}


def program_roots() -> list[str]:
    roots = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Programs"))
    return [r for r in dict.fromkeys(roots) if r and os.path.isdir(r)]


def resolve_target(target: str, roots: list[str], class_dir: str) -> str | None:
    """Пульттен келген атауды ашылатын жолға айналдырады (бағдарлама, сайт не «Сынып» папкасындағы файл)."""
    t = (target or "").strip()
    if not t:
        return None
    if re.match(r"^https?://", t, re.I):
        return t
    key = t.lower().replace(" ", "").replace(".", "")
    if key in PRESETS:
        for root in roots:
            for pattern in PRESETS[key]:
                hits = sorted(glob.glob(os.path.join(root, *pattern.split("/"))))
                if hits:
                    return hits[-1]
        return None
    if ".." in t.replace("\\", "/").split("/"):
        return None
    if os.path.isabs(t) and os.path.exists(t):
        return t
    if class_dir and os.path.basename(t) == t and os.path.exists(os.path.join(class_dir, t)):
        return os.path.join(class_dir, t)
    if re.fullmatch(r"[\w.-]{1,60}\.exe", t, re.I):
        return t  # Windows өзі табады (winword.exe, chrome.exe, notepad.exe…)
    return None


def windows_to_close(windows: list[tuple[int, str]], allow: list[str]) -> set[int]:
    ok = {a.lower() for a in allow} | SAFE
    return {pid for pid, exe in windows if exe and exe.lower() not in ok}


def win_visible_windows() -> list[tuple[int, str]]:
    """Көрінетін терезелері бар процестер: (pid, exe атауы)."""
    import ctypes
    from ctypes import wintypes

    import psutil
    user32 = ctypes.windll.user32
    pids: set[int] = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True

    user32.EnumWindows(cb, 0)
    me = os.getpid()
    out = []
    for pid in pids:
        if pid == me:
            continue
        try:
            out.append((pid, psutil.Process(pid).name()))
        except (psutil.Error, OSError):
            pass
    return out


def win_close_not_allowed(allow: list[str]) -> list[str]:
    import psutil
    closed = []
    for pid, exe in win_visible_windows():
        if pid in windows_to_close([(pid, exe)], allow):
            try:
                psutil.Process(pid).kill()
                closed.append(exe)
            except (psutil.Error, OSError):
                pass
    return closed


def win_foreground_exe() -> str:
    try:
        import ctypes
        from ctypes import wintypes

        import psutil
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return psutil.Process(pid.value).name() if pid.value else ""
    except Exception:
        return ""


def set_mute(on: bool) -> bool:
    """Компьютердің дыбысын өшіреді/қосады. Дыбыс құрылғысы не pycaw жоқ болса — False."""
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except Exception:
        return False
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    try:
        dev = AudioUtilities.GetSpeakers()
        vol = getattr(dev, "EndpointVolume", None)
        if vol is None:  # pycaw-тың ескі нұсқасы
            from ctypes import POINTER, cast

            from comtypes import CLSCTX_ALL
            vol = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
        vol.SetMute(1 if on else 0, None)
        return True
    except Exception as e:
        log.debug("дыбыс өзгертілмеді: %s", e)
        return False
    finally:
        try:
            comtypes.CoUninitialize()
        except Exception:
            pass
