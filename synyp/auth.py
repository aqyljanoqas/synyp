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


def derive_keys(password: str, room: str) -> dict:
    """Құпиясөзден екі кілт шығады:
    token    — оқушы компьютерлеріне жазылады (агенттің өзін дәлелдеуі, файл сілтемелері);
    hub_seed — тек мұғалім компьютерінде қалады (Ed25519 жеке кілті);
    hub_pub  — оқушы компьютерлеріне жазылады, мұғалімнің қолтаңбасын тексеруге ғана жарайды."""
    salt = ("synyp-hub:" + norm_room(room)).encode()
    seed = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000).hex()
    return {"token": derive_token(password, room), "hub_seed": seed, "hub_pub": hub_public(seed)}


def _priv(seed_hex: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex)[:32])


def hub_public(seed_hex: str) -> str:
    from cryptography.hazmat.primitives import serialization
    return _priv(seed_hex).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def hub_sign(seed_hex: str, agent_nonce: str, hub_nonce: str, channel: str) -> str:
    return _priv(seed_hex).sign(f"hub|{agent_nonce}|{hub_nonce}|{channel}".encode()).hex()


def hub_verify(pub_hex: str, sig_hex: str, agent_nonce: str, hub_nonce: str, channel: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex)).verify(
            bytes.fromhex(sig_hex), f"hub|{agent_nonce}|{hub_nonce}|{channel}".encode())
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def new_nonce() -> str:
    return secrets.token_hex(16)


def _mac(token: str, label: str, a: str, b: str) -> str:
    return hmac.new(bytes.fromhex(token), f"{label}|{a}|{b}".encode(), hashlib.sha256).hexdigest()


def agent_proof(token: str, agent_nonce: str, hub_nonce: str, channel: str = "") -> str:
    """Агент кілтті білетінін дәлелдейді; TLS сертификатының ізіне байланады (ортадағы адам өте алмасын)."""
    return _mac(token, "agent", agent_nonce, f"{hub_nonce}|{channel}")


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(str(a), str(b))


def sign(token: str, *parts: str) -> str:
    """Файл жүктеу/жіберу сілтемелеріне қол (кабинет кілтін білетін ғана жасай алады)."""
    return hmac.new(bytes.fromhex(token), "|".join(str(p) for p in parts).encode(), hashlib.sha256).hexdigest()
