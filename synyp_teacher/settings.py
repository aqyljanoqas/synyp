"""Мұғалім бағдарламасының баптаулары: кабинет атауы, кілт, мектеп атауы, логотип."""
import json
import os

from synyp.auth import derive_keys
from synyp.store import SynypStore

MIN_PASSWORD = 6


def default_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Synyp")


class TeacherSettings:
    def __init__(self, folder: str | None = None):
        self.folder = folder or default_dir()
        os.makedirs(self.folder, exist_ok=True)
        self.path = os.path.join(self.folder, "settings.json")
        self.data = {"room_name": "", "school": "", "token": "", "hub_seed": ""}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data.update(json.load(f))
        self.store = SynypStore(os.path.join(self.folder, "synyp.json"), rooms=["1"])

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    @property
    def configured(self) -> bool:
        # hub_seed жоқ болса — ескі нұсқаның баптауы: қайта енгізу керек
        return bool(self.data["room_name"] and self.data["token"] and self.data["hub_seed"])

    @property
    def room_name(self) -> str:
        return self.data["room_name"]

    @property
    def school(self) -> str:
        return self.data["school"]

    @property
    def token(self) -> str:
        return self.data["token"]

    @property
    def hub_seed(self) -> str:
        """Мұғалімнің жеке кілті — тек осы компьютерде сақталады."""
        return self.data["hub_seed"]

    @property
    def logo_path(self) -> str:
        return os.path.join(self.folder, "logo.png")

    def configure(self, room_name: str, password: str, school: str) -> None:
        """Кабинет атауы мен құпиясөзді орнатады. Өзгерсе, оқушы компьютерлерін де қайта баптау керек."""
        room_name = " ".join((room_name or "").split())
        if not room_name:
            raise ValueError("Кабинет атауын жазыңыз")
        if len(password or "") < MIN_PASSWORD:
            raise ValueError(f"Құпиясөз кемінде {MIN_PASSWORD} таңба болсын")
        self.store.set_room_name("1", room_name)
        self.store.set_room_password("1", password)
        keys = derive_keys(password, room_name)
        self.data.update(room_name=room_name, school=" ".join((school or "").split()),
                         token=keys["token"], hub_seed=keys["hub_seed"])
        self._save()

    def set_school(self, school: str) -> None:
        self.data["school"] = " ".join((school or "").split())
        self._save()

    @property
    def collect_dir(self) -> str:
        """Оқушылардан жиналған жұмыстар: Құжаттар\\Сынып жұмыстары."""
        docs = ""
        if os.name == "nt":
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:  # CSIDL_PERSONAL
                docs = buf.value
        docs = docs or os.path.join(os.path.expanduser("~"), "Documents")
        return os.path.join(docs, "Сынып жұмыстары")

    def brand(self) -> dict:
        return {"school": self.school, "room": self.room_name, "logo_path": self.logo_path}
