"""Optional password lock for the dashboard (needed before opening it to your phone or network)."""
import json
import secrets

from werkzeug.security import check_password_hash, generate_password_hash

from .settings import DATA_DIR

AUTH_PATH = DATA_DIR / "auth.json"
SECRET_PATH = DATA_DIR / "secret_key"


def secret_key():
    if not SECRET_PATH.exists():
        SECRET_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
    return SECRET_PATH.read_text(encoding="utf-8").strip()


def _load():
    try:
        return json.loads(AUTH_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def enabled():
    return bool(_load().get("password_hash"))


def check(password):
    h = _load().get("password_hash")
    return bool(h) and check_password_hash(h, password or "")


def set_password(new_password):
    if new_password:
        if len(new_password) < 6:
            raise ValueError("Use at least 6 characters.")
        AUTH_PATH.write_text(json.dumps({"password_hash": generate_password_hash(new_password)}), encoding="utf-8")
    elif AUTH_PATH.exists():
        AUTH_PATH.unlink()
