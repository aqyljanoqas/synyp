"""«Сынып — Мұғалім»: кабинет орталығы + пульт терезесі + сағат қасындағы белгіше."""
import asyncio
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import webbrowser

from aiohttp import web

from synyp.discovery import BEACON_PORT, announce_forever
from synyp.hub import Hub, make_app
from synyp_teacher.settings import TeacherSettings

PORT = 8090        # желі үшін: HTTPS (оқушы компьютерлері, телефон)
LOCAL_PORT = 8089  # тек осы компьютерден: пульт терезесі
log = logging.getLogger("synyp")


# ---------------- таза функциялар (тестіленеді) ----------------
def apply_form(settings: TeacherSettings, school: str, room: str, pw1: str, pw2: str, logo_src: str) -> bool:
    """Баптау терезесіндегі мәндерді сақтайды. Кабинет кілті өзгерсе True қайтарады."""
    room_clean = " ".join((room or "").split())
    if pw1 or pw2:
        if pw1 != pw2:
            raise ValueError("Құпиясөздер сәйкес келмейді")
        settings.configure(room_clean, pw1, school)
        changed = True
    else:
        if not settings.configured or room_clean != settings.room_name:
            raise ValueError("Кабинет құпиясөзін жазыңыз (екі рет)")
        settings.set_school(school)
        changed = False
    if logo_src:
        save_logo(logo_src, settings.logo_path)
    return changed


def save_logo(src: str, dst: str) -> None:
    from PIL import Image
    with Image.open(src) as im:
        im = im.convert("RGBA")
        im.thumbnail((256, 256))
        im.save(dst, "PNG")


async def start_server(settings: TeacherSettings, port: int = PORT, local_port: int = LOCAL_PORT,
                       beacon_targets=(("255.255.255.255", BEACON_PORT),)):
    import ssl

    from synyp_teacher.caster import ScreenCaster, win_grab
    from synyp_teacher.tlscert import ensure_cert
    cert, key, fp = ensure_cert(settings.folder)
    caster = ScreenCaster(None, grab=win_grab() if os.name == "nt" else (lambda: None))
    hub = Hub(settings.store, token=settings.token, local_trust=True, brand=settings.brand,
              collect_dir=settings.collect_dir, caster=caster, hub_seed=settings.hub_seed, cert_fp=fp,
              log_dir=os.path.join(os.path.dirname(settings.collect_dir), "Сынып журналы"))
    caster.push, caster.loop = hub.push_screen, asyncio.get_running_loop()
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    runner = web.AppRunner(make_app(hub), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port, ssl_context=ctx).start()   # желі: тек шифрланған
    await web.TCPSite(runner, "127.0.0.1", local_port).start()            # өз компьютері: пульт терезесі
    real_port = runner.addresses[0][1]
    hub_id = secrets.token_hex(6)
    beacon = asyncio.create_task(announce_forever(lambda: settings.room_name, real_port, hub_id,
                                                  targets=beacon_targets))
    log.info("«%s» орталығы іске қосылды: https порт %s", settings.room_name, real_port)
    return runner, [beacon]


def already_running(port: int = LOCAL_PORT) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def open_console(port: int = LOCAL_PORT) -> None:
    url = f"http://127.0.0.1:{port}/"
    if os.name == "nt":
        try:  # Edge-тің «қосымша» терезесі: мекенжай жолы жоқ, бөлек бағдарлама сияқты
            subprocess.Popen(["cmd", "/c", "start", "", "msedge", f"--app={url}", "--window-size=1400,900"],
                             creationflags=0x08000000)
            return
        except OSError:
            pass
    webbrowser.open(url)


def tray_image():
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([4, 8, 60, 44], 5, fill=(34, 197, 94))
    d.rectangle([10, 14, 54, 38], fill=(10, 23, 48))
    d.rectangle([28, 44, 36, 52], fill=(34, 197, 94))
    d.rounded_rectangle([18, 52, 46, 58], 2, fill=(34, 197, 94))
    return im


# ---------------- терезелер ----------------
def settings_dialog(settings: TeacherSettings, wait: bool = True) -> bool | None:
    """Баптау терезесі. Сақталса — кілттің өзгергенін (True/False), болдырмаса — None қайтарады."""
    import tkinter as tk
    from tkinter import filedialog, messagebox

    result = {"v": None}
    root = tk.Tk()
    root.title("Сынып — баптау")
    root.resizable(False, False)
    try:
        root.iconphoto(True, _tk_image(root))
    except Exception:
        pass
    pad = {"padx": 14, "pady": 4, "sticky": "w"}
    first = not settings.configured
    tk.Label(root, text="Кабинетті баптау" if first else "Баптаулар", font=("Segoe UI", 15, "bold")).grid(
        row=0, column=0, columnspan=2, padx=14, pady=(14, 4), sticky="w")
    tk.Label(root, justify="left", fg="#555", wraplength=420, text=(
        "Кабинет атауы мен құпиясөзін есте сақтаңыз: оқушы компьютерлеріне «Сынып — Оқушы» бағдарламасын "
        "орнатқанда дәл осыларды енгізесіз." if first else
        "Құпиясөзді өзгертпесеңіз, бос қалдырыңыз. Кабинет атауын не құпиясөзді өзгертсеңіз, "
        "оқушы компьютерлерін де қайта баптау керек.")).grid(row=1, column=0, columnspan=2, **pad)
    fields = {}
    rows = [("school", "Мектеп атауы", settings.school, ""), ("room", "Кабинет атауы", settings.room_name, ""),
            ("pw1", "Кабинет құпиясөзі", "", "•"), ("pw2", "Құпиясөзді қайталаңыз", "", "•")]
    for i, (key, label, value, show) in enumerate(rows, start=2):
        tk.Label(root, text=label).grid(row=i, column=0, **pad)
        e = tk.Entry(root, width=34, show=show)
        e.insert(0, value)
        e.grid(row=i, column=1, padx=14, pady=4)
        fields[key] = e
    logo = {"path": ""}
    tk.Label(root, text="Логотип (міндетті емес)").grid(row=6, column=0, **pad)
    fr = tk.Frame(root)
    fr.grid(row=6, column=1, padx=14, pady=4, sticky="w")
    logo_lbl = tk.Label(fr, fg="#555", text="таңдалмаған" if not os.path.exists(settings.logo_path) else "бар")

    def pick():
        p = filedialog.askopenfilename(title="Мектеп логотипі",
                                       filetypes=[("Сурет", "*.png *.jpg *.jpeg *.bmp *.gif")])
        if p:
            logo["path"] = p
            logo_lbl.config(text=os.path.basename(p))

    tk.Button(fr, text="Таңдау…", command=pick).pack(side="left")
    logo_lbl.pack(side="left", padx=8)

    def save():
        try:
            result["v"] = apply_form(settings, fields["school"].get(), fields["room"].get(),
                                     fields["pw1"].get(), fields["pw2"].get(), logo["path"])
        except (ValueError, OSError) as e:
            messagebox.showerror("Сынып", str(e), parent=root)
            return
        root.destroy()

    btns = tk.Frame(root)
    btns.grid(row=7, column=0, columnspan=2, pady=14, padx=14, sticky="e")
    tk.Button(btns, text="Болдырмау", width=12, command=root.destroy).pack(side="right", padx=(8, 0))
    tk.Button(btns, text="Сақтау", width=12, command=save, bg="#2563eb", fg="white").pack(side="right")
    fields["school" if first else "pw1"].focus_set()
    root.bind("<Return>", lambda e: save())
    if not wait:  # тест: виджеттер құрылады (орналасу қателері осында шығады), бірақ терезе көрсетілмейді
        root.destroy()
        return None
    root.mainloop()
    return result["v"]


def _tk_image(root):
    import io
    import tkinter as tk
    buf = io.BytesIO()
    tray_image().save(buf, "PNG")
    import base64
    return tk.PhotoImage(master=root, data=base64.b64encode(buf.getvalue()))


def restart_self() -> None:
    args = [sys.executable] + ([] if getattr(sys, "frozen", False) else ["-m", "synyp_teacher"])
    subprocess.Popen(args, close_fds=True)
    os._exit(0)


# ---------------- негізгі ----------------
def main() -> None:
    settings = TeacherSettings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(os.path.join(settings.folder, "teacher.log"), encoding="utf-8")])
    if already_running():
        open_console()
        return
    if not settings.configured and settings_dialog(settings) is None:
        return

    loop = asyncio.new_event_loop()
    ready = threading.Event()
    failed = {}

    def serve():
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(start_server(settings))
        except OSError as e:
            failed["e"] = e
            ready.set()
            return
        ready.set()
        loop.run_forever()

    threading.Thread(target=serve, daemon=True).start()
    ready.wait(15)
    if failed:
        import tkinter.messagebox as mb
        mb.showerror("Сынып", f"Орталық іске қосылмады ({failed['e']}). {PORT} порты бос емес болуы мүмкін.")
        return
    open_console()

    import pystray

    def on_settings(icon, item):
        changed = settings_dialog(settings)
        if changed:  # кілт өзгерді — орталықты жаңа кілтпен қайта іске қосамыз
            icon.stop()
            restart_self()

    icon = pystray.Icon("synyp", tray_image(), f"Сынып — {settings.room_name}", menu=pystray.Menu(
        pystray.MenuItem("Пультті ашу", lambda i, it: open_console(), default=True),
        pystray.MenuItem("Баптаулар", on_settings),
        pystray.MenuItem("Шығу", lambda i, it: (i.stop(), os._exit(0))),
    ))
    icon.run()


if __name__ == "__main__":
    main()
