"""Оқушы жағы: жұмыс үстеліндегі «Сынып» папкасы, мұғалімнен келген файлдар, жұмыстарды жинау."""
import io
import json
import os
import re
import zipfile

FOLDER = "Сынып"
MANIFEST = ".synyp_received.json"
MAX_COLLECT = 200 * 1024 * 1024
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def class_folder() -> str:
    """Жұмыс үстелі\\Сынып (OneDrive-қа көшірілген жұмыс үстелін де ескереді)."""
    desk = ""
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0:  # CSIDL_DESKTOPDIRECTORY
            desk = buf.value
    desk = desk or os.path.join(os.path.expanduser("~"), "Desktop")
    path = os.path.join(desk, FOLDER)
    os.makedirs(path, exist_ok=True)
    return path


def safe_name(name: str) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base).strip().strip(".")
    if not base:
        return "файл"
    if base.split(".")[0].upper() in RESERVED:
        base = "_" + base
    return base[:150]


def unique_path(folder: str, name: str) -> str:
    stem, ext = os.path.splitext(name)
    path, i = os.path.join(folder, name), 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem} ({i}){ext}")
        i += 1
    return path


def _manifest(folder: str) -> dict:
    try:
        with open(os.path.join(folder, MANIFEST), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def record_received(folder: str, name: str) -> None:
    """Мұғалімнен келген файлды белгілейміз — оқушы өзгертпесе, жұмыс жинағанда кері жіберілмейді."""
    st = os.stat(os.path.join(folder, name))
    m = _manifest(folder)
    m[name] = [st.st_size, int(st.st_mtime)]
    path = os.path.join(folder, MANIFEST)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(path, 0x2)  # жасырын


def build_collect_zip(folder: str) -> tuple[bytes, int]:
    received = _manifest(folder)
    buf, count, total = io.BytesIO(), 0, 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for dirpath, _dirs, files in os.walk(folder):
            for fn in files:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, folder).replace(os.sep, "/")
                if rel == MANIFEST or fn.startswith("~$"):
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                if received.get(rel) == [st.st_size, int(st.st_mtime)]:
                    continue
                total += st.st_size
                if total > MAX_COLLECT:
                    break
                try:
                    z.write(full, rel)
                    count += 1
                except OSError:
                    pass
    return buf.getvalue(), count
