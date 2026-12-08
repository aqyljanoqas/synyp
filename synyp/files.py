"""Оқушылардан жиналған zip-ті мұғалім компьютеріне қауіпсіз ашу."""
import io
import os
import zipfile

MAX_FILES = 2000


def safe_extract(data: bytes, dest: str) -> int:
    """Тек dest ішіне ашады (../ және абсолют жолдар өткізіледі). Ашылған файл санын қайтарады."""
    root = os.path.realpath(dest)
    os.makedirs(root, exist_ok=True)
    n = 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist()[:MAX_FILES]:
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ":" in name or any(p == ".." for p in name.split("/")):
                continue
            target = os.path.realpath(os.path.join(root, *name.split("/")))
            if not target.startswith(root + os.sep):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            n += 1
    return n
