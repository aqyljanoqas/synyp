"""Кабинет кілті: құпиясөздің өзі желіде жүрмейді, екі жақ бір-біріне кілтті білетінін дәлелдейді."""
import hashlib
import hmac
import re
import secrets


def norm_room(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def derive_token(password: str, room: str) -> str:
    """Кабинет атауы мен құпиясөзден шығатын кілт (мұғалім мен оқушы компьютерінде бірдей есептеледі)."""
    salt = ("synyp-room:" + norm_room(room)).encode()
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000).hex()


def new_nonce() -> str:
    return secrets.token_hex(16)


def _mac(token: str, label: str, a: str, b: str) -> str:
    return hmac.new(bytes.fromhex(token), f"{label}|{a}|{b}".encode(), hashlib.sha256).hexdigest()


def hub_proof(token: str, agent_nonce: str, hub_nonce: str) -> str:
    return _mac(token, "hub", agent_nonce, hub_nonce)


def agent_proof(token: str, agent_nonce: str, hub_nonce: str) -> str:
    return _mac(token, "agent", agent_nonce, hub_nonce)


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(str(a), str(b))


def sign(token: str, *parts: str) -> str:
    """Файл жүктеу/жіберу сілтемелеріне қол (кабинет кілтін білетін ғана жасай алады)."""
    return hmac.new(bytes.fromhex(token), "|".join(str(p) for p in parts).encode(), hashlib.sha256).hexdigest()
