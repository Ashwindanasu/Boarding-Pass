"""
Company ID of the person who is logged in (each company sees only its own data).

  TeSePr login (ID TESEPR)        -> "TESEPR"  (backend/.env ORG_ID)
  Client login  name@IND26202        -> "IND26202"
  No login token (PC itself, 127.0.0.1:5000, background jobs) -> TESEPR, unless the caller says which company
  (background steps pass the company of the booking with the X-Ash-Company header - only used when there is no token).

Every app (Web Checkin / Boarding Pass, WhatsApp, Flown, Settings) gets the login token from api_server.py
in the X-Ash-Token header, so `current()` works in all of them.
"""
import os

ORG = (os.environ.get("ORG_ID") or "TESEPR").strip().upper()


def from_user(user: str) -> str:
    """Logged-in name -> Company ID ('name@IND26202' -> 'IND26202', TeSePr users -> ORG)."""
    if user and "@" in user:
        return user.rsplit("@", 1)[1].strip().upper() or ORG
    return ORG


def current(default: str = ORG) -> str:
    """Company ID for the current web request."""
    try:
        from flask import has_request_context, request
    except Exception:  # noqa: BLE001
        return default
    if not has_request_context():
        return default
    token = request.headers.get("X-Ash-Token") or request.args.get("ash_t") or ""
    if token:
        try:
            import public_access
            user = public_access.token_user(token)
        except Exception:  # noqa: BLE001
            user = ""
        return from_user(user) if user else default
    asked = (request.headers.get("X-Ash-Company") or "").strip().upper()   # background step on this PC
    return asked or default
