"""
Boarding pass storage: Google Drive and/or the aaPanel server (where the frontend is hosted).

.env (backend/.env) - change these two lines, then restart AshFlyer:
    GOOGLE_DRIVE=True   SERVER=False  -> Google Drive only (old way)
    GOOGLE_DRIVE=False  SERVER=True   -> Server only
    GOOGLE_DRIVE=True   SERVER=True   -> Google Drive + Server
    GOOGLE_DRIVE=False  SERVER=False  -> Server only

Server flow:  boarding pass PDF  ->  upload to server (bp_upload.php)  ->  https link
              ->  WhatsApp downloads the PDF from that link  ->  sent to the passenger.

"Server only" -> PDFs are kept in backend/downloads/Server Boarding Pass on this PC
(not in Google Drive), because WhatsApp matching needs a local copy too.

Server side: frontend/bp_upload.php (saves into frontend/bp_files/<code>/<file>.pdf).
SERVER_UPLOAD_KEY in .env must match the hash inside bp_upload.php.
"""
import hashlib
import hmac
import os
import re
import shutil
import threading
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(ROOT, ".env")
LOCAL_DIR = os.path.join(ROOT, "downloads", "Server Boarding Pass")
DEFAULT_SERVER_URL = "https://boardingpass.mywebcheck.in"

_env_cache = {"mtime": None, "values": {}}


def _env():
    """.env values, read fresh when the file changes (no restart needed for the server upload part)."""
    try:
        mtime = os.path.getmtime(ENV_FILE)
    except OSError:
        return dict(os.environ)
    if _env_cache["mtime"] != mtime:
        values = {}
        try:
            with open(ENV_FILE, encoding="utf-8-sig") as f:
                for line in f.read().splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    elif " #" in v:
                        v = v.split(" #", 1)[0].rstrip()
                    values[k] = v
        except OSError:
            pass
        _env_cache.update(mtime=mtime, values=values)
    return _env_cache["values"]


def _flag(name, default):
    v = str(_env().get(name, os.environ.get(name, default))).strip().lower()
    return v in ("1", "true", "yes", "on")


def drive_on():
    """Save boarding passes into Google Drive?"""
    return _flag("GOOGLE_DRIVE", "True")


def server_on():
    """Upload boarding passes to the server? (both False -> server only)"""
    return _flag("SERVER", "False") or not drive_on()


def mode_text():
    d, s = drive_on(), server_on()
    return "Google Drive + Server" if d and s else ("Google Drive only" if d else "Server only")


def _server_url():
    return (_env().get("SERVER_URL") or os.environ.get("SERVER_URL") or DEFAULT_SERVER_URL).rstrip("/")


def _key():
    return _env().get("SERVER_UPLOAD_KEY") or os.environ.get("SERVER_UPLOAD_KEY") or ""


def _safe_name(name):
    """Same cleaning as bp_upload.php -> local URL == server URL."""
    name = re.sub(r"[^A-Za-z0-9 ._()\-]", "_", os.path.basename(name or "")).strip(" .")
    return name if name.lower().endswith(".pdf") else ""


def _code(name):
    """Hard-to-guess folder per file (16 hex), same every time for the same file name."""
    return hmac.new(_key().encode(), name.encode(), hashlib.sha256).hexdigest()[:16]


def server_link(file_name):
    """https link of this PDF on the server ("" when the name is not a .pdf or no key)."""
    name = _safe_name(file_name)
    if not name or not _key():
        return ""
    return f"{_server_url()}/bp_files/{_code(name)}/{quote(name)}"


# ---------------------------------------------------------------- Boarding Pass download (port 5000)
def bp_save_dir(current):
    """BP download folder: Google Drive (old) or, when GOOGLE_DRIVE=False, the local server folder."""
    if drive_on():
        return current
    os.makedirs(LOCAL_DIR, exist_ok=True)
    return LOCAL_DIR


# ---------------------------------------------------------------- upload
def upload(path, wait=True, tries=3):
    """Upload one PDF to the server (network error -> tried again, 3 times).
    Returns its https link, or "" (error printed, never raises)."""
    if not wait:
        threading.Thread(target=upload, args=(path,), daemon=True).start()
        return server_link(path)
    for n in range(1, tries + 1):
        link = _upload_once(path)
        if link or n == tries:
            return link
        print(f"  Server upload: try {n + 1} of {tries}...")
        import time
        time.sleep(5 * n)
    return ""


def _upload_once(path):
    try:
        import requests
        name = _safe_name(path)
        if not name or not os.path.isfile(path):
            return ""
        if not _key():
            print("  Server upload skipped: SERVER_UPLOAD_KEY is empty in .env")
            return ""
        with open(path, "rb") as f:
            r = requests.post(f"{_server_url()}/bp_upload.php",
                              headers={"X-Upload-Key": _key()},
                              data={"code": _code(name), "name": name},
                              files={"file": (name, f, "application/pdf")}, timeout=60)
        js = r.json() if r.headers.get("Content-Type", "").startswith("application/json") else {}
        if r.status_code == 200 and js.get("ok"):
            print(f"  Server la upload aachu: {name}")
            return server_link(name)
        print(f"  Server upload failed ({r.status_code}): {js.get('error') or r.text[:150]}")
    except Exception as e:
        print(f"  Server upload failed: {e}")
    return ""


def after_save(path):
    """A boarding pass PDF was just saved on this PC (download or WhatsApp single upload).
    GOOGLE_DRIVE=False -> moved out of Google Drive into the local server folder.
    Server on -> uploaded to the server in the background. Returns the (maybe new) path."""
    try:
        if not path or not os.path.isfile(path):
            return path
        if not drive_on() and "my drive" in os.path.abspath(path).lower():
            os.makedirs(LOCAL_DIR, exist_ok=True)
            new = os.path.join(LOCAL_DIR, os.path.basename(path))
            if os.path.abspath(new) != os.path.abspath(path):
                if os.path.exists(new):
                    os.remove(new)
                shutil.move(path, new)
                path = new
        if server_on():
            upload(path, wait=False)
    except Exception as e:
        print(f"  Boarding pass storage: {e}")
    return path


def ensure_on_server(path):
    """Already-downloaded PDF: SERVER on and the server does not have it -> upload (background)."""
    if not server_on() or not path or not os.path.isfile(path):
        return

    def _job():
        try:
            import requests
            link = server_link(path)
            if link and requests.head(link, timeout=15).status_code == 200:
                return
        except Exception:
            pass
        upload(path)
    threading.Thread(target=_job, daemon=True).start()


# ---------------------------------------------------------------- WhatsApp send (port 5050)
def send_url(path, file_name=""):
    """Link WhatsApp uses to download the PDF: the server link when SERVER is on
    (uploaded first if the server does not have it yet). "" -> use the old tunnel link."""
    if not server_on():
        return ""
    link = server_link(file_name or path)
    if not link:
        return ""
    try:
        import requests
        r = requests.head(link, timeout=15, allow_redirects=True)
        if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
            return link
    except Exception:
        pass
    if path and os.path.isfile(path):
        return upload(path) or ""
    return ""


def ping():
    """Server check: (ok, message)."""
    try:
        import requests
        r = requests.get(f"{_server_url()}/bp_upload.php?ping=1", headers={"X-Upload-Key": _key()}, timeout=15)
        js = r.json()
        return bool(js.get("ok")), js.get("message") or js.get("error") or ""
    except Exception as e:
        return False, f"bp_upload.php not reachable (is PHP on for this site?): {e}"
