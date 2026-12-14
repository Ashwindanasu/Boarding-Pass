"""
TeSePr login that works even when the PC is OFF.

The login check runs on Cloudflare (inside the private "ashflyer-link" Worker, which only your Cloudflare
account can see - NOT in the public frontend files). The Worker gets:
  * each user's name + a salted SHA-256 of the password (never the password itself)
  * the token secret (backend/.ash_secret), so the token it gives is the same kind the PC accepts.

The list is kept up to date by the PC:
  * a successful login on the PC         -> remember(user, password)
  * Settings > Change Password / Add user -> remember(...)
  * Settings > Remove user               -> forget(...)
Each change re-uploads the Worker in the background (cloud_link.publish).
"""
import base64
import hashlib
import json
import os
import secrets
import threading

ROOT = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(ROOT, ".edge_users.json")
_lock = threading.Lock()


def _key(name: str) -> str:
    return (name or "").strip().lower()


def _load() -> dict:
    try:
        with open(USERS_FILE, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    tmp = USERS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, USERS_FILE)


def _hash(salt_hex: str, password: str) -> str:
    return hashlib.sha256(bytes.fromhex(salt_hex) + password.encode("utf-8")).hexdigest()


def users() -> dict:
    """{key: {"u": name, "s": salt hex, "h": sha256 hex}} - goes into the Worker."""
    return _load()


def secret_b64() -> str:
    import public_access
    return base64.b64encode(public_access._secret()).decode()


def _sync() -> None:
    try:
        import cloud_link
        url = ""
        try:
            import public_access
            url = public_access.urls().get("portal", "")
        except Exception:  # noqa: BLE001
            pass
        cloud_link.publish_soon(url or cloud_link.state().get("url", ""), say=lambda m: print("  " + m))
    except Exception as e:  # noqa: BLE001
        print(f"[cloud] login list not updated ({e})")


def remember(name: str, password: str) -> None:
    """User + password are correct (checked by the PC) -> Cloudflare login knows them too."""
    k = _key(name)
    if not k or not password:
        return
    with _lock:
        data = _load()
        old = data.get(k)
        if old and old.get("u") == name and _hash(old["s"], password) == old["h"]:
            return   # nothing changed
        salt = secrets.token_hex(16)
        data[k] = {"u": name, "s": salt, "h": _hash(salt, password)}
        _save(data)
    _sync()


def forget(name: str) -> None:
    k = _key(name)
    with _lock:
        data = _load()
        if k not in data:
            return
        data.pop(k)
        _save(data)
    _sync()
