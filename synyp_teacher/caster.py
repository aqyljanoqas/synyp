"""Мұғалім экранын түсіріп, оқушыларға жіберу (трансляция)."""
import asyncio
import io
import logging
import threading
import time

log = logging.getLogger("synyp")

ARROW = [(0, 0), (0, 22), (6, 17), (10, 26), (14, 24), (10, 15), (17, 15)]


def encode_frame(img, width: int = 1366, quality: int = 60, cursor=None) -> bytes:
    """PIL суретін кішірейтіп (үлкейтпей), тінтуір нұсқағышын салып, JPEG қылады."""
    from PIL import Image, ImageDraw
    img = img.convert("RGB")
    scale = min(1.0, width / img.width)
    if cursor is not None:
        x, y = cursor
        d = ImageDraw.Draw(img)
        k = max(1.0, img.width / 1920)
        pts = [(x + px * k, y + py * k) for px, py in ARROW]
        d.polygon(pts, fill=(0, 0, 0), outline=(255, 255, 255))
    if scale < 1.0:
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def per_thread(factory):
    """Әр ағынға өз объектісі (Windows-тың GDI құралдарын басқа ағыннан қолдануға болмайды).
    .reset() — осы ағынның объектісін тастап, келесі шақыруда жаңасын жасайды."""
    local = threading.local()

    def get():
        obj = getattr(local, "obj", None)
        if obj is None:
            obj = local.obj = factory()
        return obj

    def reset():
        obj = getattr(local, "obj", None)
        local.obj = None
        try:
            obj.close()
        except Exception:
            pass

    get.reset = reset
    return get


def win_grab(width: int = 1366, quality: int = 60):
    """Windows: негізгі мониторды түсіретін функция қайтарады."""
    import ctypes

    import mss
    from PIL import Image
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    sct_get = per_thread(mss.mss)

    def grab() -> bytes:
        sct = sct_get()
        try:
            mon = sct.monitors[1]
            shot = sct.grab(mon)
        except Exception:
            sct_get.reset()  # келесі кадрда жаңадан жасалады
            raise
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        cursor = None
        try:
            from ctypes import wintypes
            pt = wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                cursor = (pt.x - mon["left"], pt.y - mon["top"])
        except (AttributeError, OSError):
            pass
        return encode_frame(img, width, quality, cursor)

    grab.reset = sct_get.reset  # ағын аяқталғанда шақырылады
    return grab


class ScreenCaster:
    """Бөлек ағында экранды түсіреді; өзгерген кадрды (және сирек «тірі» кадрды) push арқылы жібереді."""

    def __init__(self, push, grab, fps: float = 6, keepalive: float = 2.0):
        self.push, self.grab, self.fps, self.keepalive = push, grab, fps, keepalive
        self.loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            if not self._stop.is_set():
                return  # жұмыс істеп тұр
            self._thread.join(timeout=2)  # тоқтатылып жатқан ағынның аяқталуын күтеміз
        if self.loop is None:
            self.loop = asyncio.get_event_loop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="synyp-caster")
        self._thread.start()
        log.info("экран трансляциясы басталды")

    def stop(self) -> None:
        self._stop.set()
        log.info("экран трансляциясы тоқтады")

    def _run(self) -> None:
        last, last_sent = None, 0.0
        period = 1.0 / self.fps
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                frame = self.grab()
            except Exception as e:
                log.warning("экран түсірілмеді: %s", e)
                frame = None
            if frame is not None and (frame != last or t0 - last_sent >= self.keepalive):
                last, last_sent = frame, t0
                fut = asyncio.run_coroutine_threadsafe(self.push(frame), self.loop)
                try:
                    fut.result(timeout=5)
                except Exception as e:
                    log.debug("кадр жіберілмеді: %s", e)
            self._stop.wait(max(0.0, period - (time.monotonic() - t0)))
        reset = getattr(self.grab, "reset", None)
        if reset:
            reset()  # осы ағынның түсіру құралын босатамыз
