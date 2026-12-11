"""Мұғалім экранын түсіріп, оқушыларға жіберу (трансляция)."""
import asyncio
import io
import logging
import threading
import time

log = logging.getLogger("synyp")

ARROW = [(0, 0), (0, 22), (6, 17), (10, 26), (14, 24), (10, 15), (17, 15)]


def encode_frame(img, width: int = 1920, quality: int = 70, cursor=None, sharp: bool = False) -> bytes:
    """PIL суретін кішірейтіп (үлкейтпей), тінтуір нұсқағышын салып, JPEG қылады.
    sharp=True — экран тоқтаған кездегі анық кадр: жоғары сапа, түс жартыланбайды (4:4:4),
    сонда ұсақ мәтін мен код оқушы экранында анық оқылады."""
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
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    if sharp:
        img.save(buf, "JPEG", quality=90, subsampling=0)
    else:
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


def win_grab(width: int = 1920, quality: int = 70):
    """Windows: негізгі мониторды түсіретін функция қайтарады (.sharp — анық нұсқасы)."""
    import ctypes

    import mss
    from PIL import Image
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    sct_get = per_thread(mss.mss)

    def capture():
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
        return img, cursor

    def grab() -> bytes:
        img, cursor = capture()
        return encode_frame(img, width, quality, cursor)

    def grab_sharp() -> bytes:
        img, cursor = capture()
        return encode_frame(img, width, quality, cursor, sharp=True)

    grab.sharp = grab_sharp
    grab.reset = sct_get.reset  # ағын аяқталғанда шақырылады
    return grab


class ScreenCaster:
    """Бөлек ағында экранды түсіреді; өзгерген кадрды (және сирек «тірі» кадрды) push арқылы жібереді."""

    def __init__(self, push, grab, fps: float = 6, keepalive: float = 2.0, sharp_after: float = 0.5):
        self.push, self.grab, self.fps, self.keepalive = push, grab, fps, keepalive
        self.sharp_after = sharp_after  # экран осынша секунд өзгермесе — бір рет анық кадр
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
        last = sent = None  # last — өзгерісті анықтау үшін; sent — соңғы жіберілген кадр
        last_sent = changed_at = 0.0
        sharp_done = False
        sharp = getattr(self.grab, "sharp", None)
        period = 1.0 / self.fps

        def send(frame) -> None:
            fut = asyncio.run_coroutine_threadsafe(self.push(frame), self.loop)
            try:
                fut.result(timeout=5)
            except Exception as e:
                log.debug("кадр жіберілмеді: %s", e)

        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                frame = self.grab()
            except Exception as e:
                log.warning("экран түсірілмеді: %s", e)
                frame = None
            if frame is not None:
                if frame != last:  # экран өзгерді — тез, орташа сапамен
                    last, changed_at, sharp_done = frame, t0, False
                    sent, last_sent = frame, t0
                    send(frame)
                elif sharp and not sharp_done and t0 - changed_at >= self.sharp_after:
                    sharp_done = True  # экран тоқтады — бір рет анық кадр
                    try:
                        s = sharp()
                    except Exception as e:
                        log.warning("анық кадр түсірілмеді: %s", e)
                        s = None
                    if s is not None:
                        sent, last_sent = s, t0
                        send(s)
                elif t0 - last_sent >= self.keepalive:
                    last_sent = t0
                    send(sent)
            self._stop.wait(max(0.0, period - (time.monotonic() - t0)))
        reset = getattr(self.grab, "reset", None)
        if reset:
            reset()  # осы ағынның түсіру құралын босатамыз
