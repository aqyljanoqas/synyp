"""Оқушы сессиясындағы агент: экран суреті, бұғаттау экраны, хабарлама, сілтеме, ойындарды жабу.

Windows-та pythonw.exe арқылы көрінбей жұмыс істейді. Tk интерфейсі негізгі ағында,
орталықпен байланыс (asyncio) бөлек ағында.
"""
import asyncio
import fnmatch
import io
import logging
import os
import queue
import subprocess
import threading
from urllib.parse import urlparse

log = logging.getLogger("synyp")


def matches(name: str, rules: list[str]) -> bool:
    """«steam.exe» — дәл аты; «Roblox» — Roblox.exe; «minecraft*» — үлгі. Бас/кіші әріп маңызды емес."""
    n = name.lower()
    for r in rules:
        r = r.strip().lower()
        if not r:
            continue
        if "*" in r or "?" in r:
            if fnmatch.fnmatch(n, r) or fnmatch.fnmatch(n, r + ".exe"):
                return True
        elif n == r or n == r + ".exe":
            return True
    return False


def encode_jpeg(img, width: int, quality: int) -> bytes:
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality, optimize=False)
    return buf.getvalue()


class UserAgent:
    def __init__(self, ui, capture, opener, killer, power, title, inject=None, folder_opener=None):
        self.ui, self.capture, self.opener, self.killer, self.power, self.title = \
            ui, capture, opener, killer, power, title
        self.inject = inject
        self.folder_opener = folder_opener or (lambda path: None)
        self.base_url = self.token = ""  # serve_forever қояды: файл алмасу үшін
        self.ws = None
        self.locked = False
        self.block_on, self.procs = False, []
        self._thumbs = self._live = self._guard = self._state = None

    async def handle_binary(self, data: bytes) -> None:
        if data[:1] == b"\x03":  # мұғалім экранының кадры
            self.ui.frame(data[1:])

    async def _receive_file(self, d: dict) -> None:
        import aiohttp

        from synyp.auth import sign
        from synyp_agent import files
        folder = await asyncio.to_thread(files.class_folder)
        os.makedirs(folder, exist_ok=True)
        path = files.unique_path(folder, files.safe_name(str(d.get("name", ""))))
        url = f"{self.base_url}{d['path']}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params={"sig": sign(self.token, "file", d["id"])}) as r:
                r.raise_for_status()
                with open(path + ".part", "wb") as f:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        f.write(chunk)
        os.replace(path + ".part", path)
        await asyncio.to_thread(files.record_received, folder, os.path.basename(path))
        log.info("файл келді: %s", path)
        if self.ws is not None:
            await self.ws.send_json({"t": "got", "id": d["id"]})
        self.ui.message(f"Мұғалім файл жіберді: {os.path.basename(path)}\nЖұмыс үстеліндегі «Сынып» папкасында.")
        self.folder_opener(folder)

    async def _send_work(self, d: dict) -> None:
        import socket

        import aiohttp

        from synyp.auth import sign
        from synyp_agent import files
        folder = await asyncio.to_thread(files.class_folder)
        data, count = await asyncio.to_thread(files.build_collect_zip, folder)
        host = socket.gethostname()
        async with aiohttp.ClientSession() as session:
            async with session.post(f"{self.base_url}{d['path']}", data=data,
                                    params={"host": host, "sig": sign(self.token, "up", d["id"], host)}) as r:
                r.raise_for_status()
        log.info("жұмыс жіберілді: %s файл", count)

    async def _send_state(self) -> None:
        if self.ws is not None:
            try:
                await self.ws.send_json({"t": "state", "locked": self.locked, "title": self.title() or ""})
            except Exception:
                pass

    async def _stream(self, kind: int, every: float, width: int, quality: int) -> None:
        while True:
            try:
                data = await asyncio.to_thread(self.capture, width, quality)
                if self.ws is not None and data:
                    await self.ws.send_bytes(bytes([kind]) + data)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("экран суреті алынбады: %s", e)
            await asyncio.sleep(every)

    async def _guard_loop(self) -> None:
        while True:
            if self.block_on and self.procs:
                try:
                    killed = await asyncio.to_thread(self.killer, list(self.procs))
                    if killed:
                        log.info("жабылды: %s бағдарлама", killed)
                except Exception as e:
                    log.warning("бағдарлама жабылмады: %s", e)
            await asyncio.sleep(3)

    async def _state_loop(self) -> None:
        last = None
        while True:
            t = self.title()
            if t != last:
                last = t
                await self._send_state()
            await asyncio.sleep(5)

    @staticmethod
    def _cancel(task):
        if task is not None:
            task.cancel()
        return None

    async def handle(self, d: dict) -> None:
        t = d.get("t")
        if self._state is None:
            self._state = asyncio.create_task(self._state_loop())
        if t == "lock":
            self.locked = bool(d.get("on"))
            self.ui.lock(self.locked, str(d.get("text", "")))
            await self._send_state()
        elif t == "msg" and d.get("text"):
            self.ui.message(str(d["text"])[:500])
        elif t == "open":
            u = urlparse(str(d.get("url", "")))
            if u.scheme in ("http", "https") and u.netloc:
                self.opener(u.geturl())
        elif t == "block":
            self.block_on, self.procs = bool(d.get("on")), [str(p) for p in d.get("procs", [])]
            if self._guard is None:
                self._guard = asyncio.create_task(self._guard_loop())
        elif t == "thumbs":
            self._thumbs = self._cancel(self._thumbs)
            if d.get("on"):
                self._thumbs = asyncio.create_task(
                    self._stream(1, float(d.get("every", 2)), int(d.get("w", 360)), 55))
        elif t == "live":
            self._live = self._cancel(self._live)
            if d.get("on"):
                self._live = asyncio.create_task(
                    self._stream(2, 1 / max(1, int(d.get("fps", 4))), int(d.get("w", 1280)), 65))
        elif t == "input" and self.inject is not None:
            ev = {k: v for k, v in d.items() if k != "t"}
            try:
                await asyncio.to_thread(self.inject, ev)
            except Exception as e:
                log.warning("басқару командасы орындалмады: %s", e)
        elif t == "show":
            self.ui.show(bool(d.get("on")))
        elif t == "brand":
            if hasattr(self.ui, "set_school"):
                self.ui.set_school(str(d.get("school", ""))[:80])
        elif t == "file":
            await self._receive_file(d)
        elif t == "collect":
            await self._send_work(d)
        elif t == "close":
            n = await asyncio.to_thread(self.killer, [str(p) for p in d.get("procs", [])])
            log.info("жабылды: %s бағдарлама", n)
        elif t == "power" and d.get("action") in ("shutdown", "restart", "logoff"):
            self.power(d["action"])

    async def stop(self) -> None:
        for name in ("_thumbs", "_live", "_guard", "_state"):
            setattr(self, name, self._cancel(getattr(self, name)))


# ---------------------------------------------------------------- Windows бөлігі
def win_capture(width: int, quality: int) -> bytes:
    import mss
    from PIL import Image
    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    return encode_jpeg(img, width, quality)


MOUSE_FLAGS = {("down", "left"): 0x2, ("up", "left"): 0x4, ("down", "right"): 0x8, ("up", "right"): 0x10,
               ("down", "middle"): 0x20, ("up", "middle"): 0x40}
MOD_VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}


def input_plan(ev: dict, mon: dict) -> list[tuple]:
    """Пульт оқиғасын Windows шақыруларының тізіміне айналдырады (тестілеуге оңай таза функция)."""
    k = ev.get("k")
    if k in ("move", "down", "up"):
        x = mon["left"] + min(mon["width"] - 1, int(ev["x"] * mon["width"]))
        y = mon["top"] + min(mon["height"] - 1, int(ev["y"] * mon["height"]))
        plan = [("pos", x, y)]
        if k != "move":
            plan.append(("mouse", MOUSE_FLAGS[(k, ev["b"])], 0))
        return plan
    if k == "wheel":
        return [("mouse", 0x800, int(ev["d"]) * 120)]
    if k == "text":
        return [("uni", ch) for ch in ev["s"]]
    if k == "key":
        mods = [MOD_VK[m] for m in ev.get("mods", []) if m in MOD_VK]
        return [("key", m, True) for m in mods] + [("key", ev["vk"], True), ("key", ev["vk"], False)] + \
               [("key", m, False) for m in reversed(mods)]
    return []


_monitor = None


def win_input(ev: dict) -> None:
    import ctypes
    from ctypes import wintypes
    global _monitor
    if _monitor is None:
        import mss
        with mss.mss() as sct:
            _monitor = dict(sct.monitors[1])
    user32 = ctypes.windll.user32

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def send(inp):
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    for step in input_plan(ev, _monitor):
        if step[0] == "pos":
            user32.SetCursorPos(step[1], step[2])
        elif step[0] == "mouse":
            send(INPUT(0, _U(mi=MOUSEINPUT(0, 0, ctypes.c_uint32(step[2]).value, step[1], 0, 0))))
        elif step[0] == "uni":
            code = ord(step[1])
            for flags in (0x4, 0x4 | 0x2):  # KEYEVENTF_UNICODE, + KEYUP
                send(INPUT(1, _U(ki=KEYBDINPUT(0, code, flags, 0, 0))))
        elif step[0] == "key":
            ext = 0x1 if step[1] in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E) else 0
            send(INPUT(1, _U(ki=KEYBDINPUT(step[1], 0, ext | (0 if step[2] else 0x2), 0, 0))))


def win_title() -> str:
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def win_kill(rules: list[str]) -> int:
    import psutil
    n = 0
    for p in psutil.process_iter(["name"]):
        try:
            if p.info["name"] and matches(p.info["name"], rules):
                p.kill()
                n += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return n


def power_args(action: str) -> list[str]:
    if action == "logoff":
        return ["shutdown", "/l"]
    return ["shutdown", "/s" if action == "shutdown" else "/r", "/f", "/t", "5"]


def win_power(action: str) -> None:
    subprocess.Popen(power_args(action), creationflags=0x08000000)


class KeyboardBlock:
    """Бұғатталғанда пернетақтаны (Win, Alt+Tab, Alt+F4 т.б.) жұтып қоятын төмен деңгейлі hook."""

    def __init__(self):
        self.active = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        LRESULT = wintypes.LPARAM  # LONG_PTR
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def proc(code, wparam, lparam):
            if code == 0 and self.active:
                return 1
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = HOOKPROC(proc)  # сақтап қою керек, әйтпесе жинағыш өшіріп тастайды
        user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)  # 13 = WH_KEYBOARD_LL
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


class TkUI:
    """Бұғаттау экраны мен хабарлама терезесі. Барлық әрекет негізгі ағындағы Tk кезегі арқылы."""

    def __init__(self):
        import tkinter as tk
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.q: queue.Queue = queue.Queue()
        self.lock_win = None
        self.show_win = None
        self.school = ""
        self.latest = None   # мұғалім экранының соңғы кадры (басқа ағыннан жазылады)
        self.shown = None
        self.keys = KeyboardBlock()
        self.root.after(100, self._poll)

    # басқа ағыннан шақырылады
    def lock(self, on: bool, text: str = "") -> None:
        self.q.put(("lock", on, text))

    def message(self, text: str) -> None:
        self.q.put(("msg", text))

    def show(self, on: bool) -> None:
        self.q.put(("show", on))

    def frame(self, data: bytes) -> None:
        self.latest = data

    def set_school(self, name: str) -> None:
        self.school = name

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "lock":
                    self._lock(item[1], item[2])
                elif item[0] == "show":
                    self._show(item[1])
                else:
                    self._message(item[1])
        except queue.Empty:
            pass
        if self.show_win is not None:
            self.show_win.attributes("-topmost", True)
            self.show_win.lift()
        if self.lock_win is not None:  # үстінде тұрсын
            self.lock_win.attributes("-topmost", True)
            self.lock_win.lift()
            self.lock_win.focus_force()
        self.root.after(300, self._poll)

    def _show(self, on: bool):
        """Мұғалімнің экраны оқушы экранын толық жабады; пернетақта бұғатталады."""
        tk = self.tk
        self.keys.active = on or self.lock_win is not None
        if not on:
            if self.show_win is not None:
                self.show_win.destroy()
                self.show_win = None
            self.latest = self.shown = None
            return
        if self.show_win is None:
            w = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.geometry(f"{w.winfo_screenwidth()}x{w.winfo_screenheight()}+0+0")
            w.configure(bg="black")
            w.attributes("-topmost", True)
            w.protocol("WM_DELETE_WINDOW", lambda: None)
            self.show_label = tk.Label(w, bg="black", fg="white", font=("Segoe UI", 28, "bold"),
                                       text="Мұғалімнің экраны жүктелуде…")
            self.show_label.place(relx=0.5, rely=0.5, anchor="center")
            self.show_win = w
            self.root.after(50, self._render)

    def _render(self):
        if self.show_win is None:
            return
        data = self.latest
        if data is not None and data is not self.shown:
            self.shown = data
            try:
                import io

                from PIL import Image, ImageTk
                img = Image.open(io.BytesIO(data))
                sw, sh = self.show_win.winfo_screenwidth(), self.show_win.winfo_screenheight()
                scale = min(sw / img.width, sh / img.height)
                img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.BILINEAR)
                self._photo = ImageTk.PhotoImage(img)
                self.show_label.configure(image=self._photo, text="")
            except Exception as e:
                log.warning("кадр көрсетілмеді: %s", e)
        self.root.after(40, self._render)

    def _lock(self, on: bool, text: str):
        tk = self.tk
        self.keys.active = on or self.show_win is not None
        if not on:
            if self.lock_win is not None:
                self.lock_win.destroy()
                self.lock_win = None
            return
        if self.lock_win is None:
            w = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.geometry(f"{w.winfo_screenwidth()}x{w.winfo_screenheight()}+0+0")
            w.configure(bg="#064a6b")
            try:
                w.configure(cursor="none")
            except tk.TclError:
                pass
            w.attributes("-topmost", True)
            w.protocol("WM_DELETE_WINDOW", lambda: None)
            self.lock_label = tk.Label(w, bg="#064a6b", fg="white", font=("Segoe UI", 44, "bold"),
                                       wraplength=w.winfo_screenwidth() - 200, justify="center")
            self.lock_label.place(relx=0.5, rely=0.45, anchor="center")
            tk.Label(w, text=f"{self.school} · Сынып" if self.school else "Сынып", bg="#064a6b", fg="#fec50c",
                     font=("Segoe UI", 20, "bold")).place(relx=0.5, rely=0.9, anchor="center")
            self.lock_win = w
        self.lock_label.configure(text=text or "Назар аударыңыз! Мұғалімді тыңдаңыз.")

    def _message(self, text: str):
        tk = self.tk
        w = tk.Toplevel(self.root)
        w.title("Мұғалімнен хабарлама")
        w.attributes("-topmost", True)
        w.configure(bg="white", padx=24, pady=20)
        tk.Label(w, text="Мұғалімнен хабарлама", bg="white", fg="#0a6e9e",
                 font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(w, text=text, bg="white", fg="#10202e", font=("Segoe UI", 18),
                 wraplength=640, justify="left").pack(anchor="w", pady=(8, 16))
        tk.Button(w, text="Түсіндім", font=("Segoe UI", 13, "bold"), bg="#0a6e9e", fg="white",
                  relief="flat", padx=18, pady=6, command=w.destroy).pack(anchor="e")
        w.update_idletasks()
        x = (w.winfo_screenwidth() - w.winfo_width()) // 2
        y = (w.winfo_screenheight() - w.winfo_height()) // 3
        w.geometry(f"+{x}+{y}")
        w.lift()
        w.focus_force()


def make_dpi_aware() -> bool:
    """Windows масштабы 125–150% болғанда Tk экран өлшемін кіші көрмесін (бұғаттау бүкіл экранды жабуы үшін)."""
    if os.name != "nt":
        return False
    import ctypes
    try:
        return ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0  # PROCESS_PER_MONITOR_DPI_AWARE
    except (AttributeError, OSError):
        try:
            return bool(ctypes.windll.user32.SetProcessDPIAware())
        except (AttributeError, OSError):
            return False


def main() -> None:
    import webbrowser

    from synyp_agent.common import load_config, serve_forever, setup_logging
    make_dpi_aware()
    setup_logging("user")
    cfg = load_config()
    ui = TkUI()
    agent = UserAgent(ui=ui, capture=win_capture, opener=webbrowser.open, killer=win_kill,
                      power=win_power, title=win_title, inject=win_input,
                      folder_opener=lambda p: os.startfile(p))  # noqa: S606
    threading.Thread(target=lambda: asyncio.run(serve_forever(cfg, "user", agent)), daemon=True).start()
    ui.root.mainloop()


if __name__ == "__main__":
    main()
