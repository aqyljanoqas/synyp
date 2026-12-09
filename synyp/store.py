"""Сыныптар, компьютерлер, құпиясөздер және бұғаттау тізімдері (synyp.json)."""
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime

from synyp.wol import normalize_mac

ROOMS = ["1", "2", "3", "4"]
DEFAULT_SITES = [
    "tiktok.com", "instagram.com", "facebook.com", "vk.com", "ok.ru", "x.com", "twitter.com",
    "roblox.com", "poki.com", "crazygames.com", "friv.com", "y8.com", "miniclip.com", "kizi.com",
    "agame.com", "playhop.com", "store.steampowered.com", "epicgames.com", "twitch.tv",
]
DEFAULT_PROCS = [
    "RobloxPlayerBeta.exe", "steam.exe", "EpicGamesLauncher.exe", "Minecraft.exe", "MinecraftLauncher.exe",
    "cs2.exe", "csgo.exe", "dota2.exe", "GTA5.exe", "FortniteClient-Win64-Shipping.exe", "Discord.exe",
]


def parse_list(text: str) -> list[str]:
    """Жол не үтір арқылы бөлінген тізім; сайттан домен ғана қалады."""
    out = []
    for raw in re.split(r"[\n,;]+", text or ""):
        item = raw.strip()
        if not item:
            continue
        if "://" in item or item.lower().startswith("www.") or ("." in item and "/" in item and not item.lower().endswith(".exe")):
            item = re.sub(r"^[a-z]+://", "", item, flags=re.I).split("/")[0].lower()
            item = item.removeprefix("www.")
        if item not in out:
            out.append(item)
    return out


def _hash(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()


class SynypStore:
    def __init__(self, path: str, rooms: list[str] | None = None):
        self.path = path
        self.room_ids = list(rooms or ROOMS)
        self.data = {"pcs": {}, "rooms": {}, "sites": list(DEFAULT_SITES), "procs": list(DEFAULT_PROCS)}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data.update(json.load(f))
        self.data["rooms"] = {r: v for r, v in self.data["rooms"].items() if r in self.room_ids}
        for r in self.room_ids:
            self.data["rooms"].setdefault(r, {"name": f"{r}-кабинет", "pw": "", "block": False})

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ---- сыныптар ----
    def rooms(self) -> list[dict]:
        return [{"id": r, "name": self.data["rooms"][r]["name"]} for r in self.room_ids]

    def set_room_name(self, room: str, name: str) -> None:
        self.data["rooms"][room]["name"] = name
        self._save()

    def room_name(self, room: str) -> str:
        return self.data["rooms"].get(room, {}).get("name", room)

    def set_room_password(self, room: str, pw: str) -> None:
        salt = secrets.token_hex(8)
        self.data["rooms"][room]["pw"] = f"{salt}${_hash(pw, salt)}"
        self._save()

    def check_password(self, room: str, pw: str) -> bool:
        stored = self.data["rooms"].get(room, {}).get("pw", "")
        if "$" not in stored or not pw:
            return False
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(h, _hash(pw, salt))

    def block(self, room: str) -> bool:
        return bool(self.data["rooms"].get(room, {}).get("block"))

    def room_extra(self, room: str) -> dict:
        """Кабинеттің қосымша баптаулары (дыбыс, бағдарламалар, сайттар, карта, үзіліс кестесі)."""
        return self.data["rooms"].setdefault(room, {}).setdefault("x", {})

    def save(self) -> None:
        self._save()

    def internet_off(self, room: str) -> bool:
        return bool(self.data["rooms"].get(room, {}).get("net_off"))

    def set_internet_off(self, room: str, off: bool) -> None:
        self.data["rooms"][room]["net_off"] = bool(off)
        self._save()

    def set_block(self, room: str, on: bool) -> None:
        self.data["rooms"][room]["block"] = bool(on)
        self._save()

    # ---- орнату коды және бас құпиясөз ----
    def token(self) -> str:
        if not self.data.get("token"):
            self.data["token"] = secrets.token_urlsafe(24)
            self._save()
        return self.data["token"]

    def set_admin_password(self, pw: str) -> None:
        salt = secrets.token_hex(8)
        self.data["admin_pw"] = f"{salt}${_hash(pw, salt)}"
        self._save()

    def check_admin(self, pw: str) -> bool:
        stored = self.data.get("admin_pw", "")
        if "$" not in stored or not pw:
            return False
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(h, _hash(pw, salt))

    # ---- компьютерлер ----
    def register_pc(self, host: str, room: str, mac: str, ip: str) -> bool:
        if room not in self.data["rooms"]:
            return False
        old = self.data["pcs"].get(host, {})
        self.data["pcs"][host] = {"room": room, "mac": normalize_mac(mac) or old.get("mac", ""),
                                  "ip": ip or old.get("ip", ""), "seen": datetime.now().isoformat(timespec="seconds")}
        self._save()
        return True

    def pcs_in(self, room: str) -> list[dict]:
        return [{"host": h, **v} for h, v in sorted(self.data["pcs"].items()) if v.get("room") == room]

    def forget_pc(self, host: str) -> bool:
        if self.data["pcs"].pop(host, None) is None:
            return False
        self._save()
        return True

    # ---- бұғаттау тізімдері ----
    def sites(self) -> list[str]:
        return list(self.data["sites"])

    def set_sites(self, sites: list[str]) -> None:
        self.data["sites"] = list(sites)
        self._save()

    def procs(self) -> list[str]:
        return list(self.data["procs"])

    def set_procs(self, procs: list[str]) -> None:
        self.data["procs"] = list(procs)
        self._save()
