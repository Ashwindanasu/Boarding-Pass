import os as _envos, sys as _envsys  # .env settings - first
_envsys.path.append(_envos.path.dirname(_envos.path.dirname(_envos.path.abspath(__file__))))
import envfile  # noqa: E402,F401
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Database: XAMPP MySQL/MariaDB, database "aeropass" (shared project helper
# ..\dbconn.py - settings MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD /
# MYSQL_DATABASE, default 127.0.0.1:3306 root, no password).
# Tables are created by db.init_db() from schema_mysql.sql at app start.
# View the data: http://localhost/phpmyadmin
# ---------------------------------------------------------------------------

SECRET_KEY = os.environ.get("SECRET_KEY", "waas-sender-secret-key-2026")

# ---------------------------------------------------------------------------
# Upload & Boarding Pass Folders
# ---------------------------------------------------------------------------
UPLOAD_FOLDER_EXCEL = os.path.join(BASE_DIR, "uploads", "excel")
UPLOAD_FOLDER_BOARDINGPASS = os.path.join(BASE_DIR, "uploads", "boardingpass")

# Dedicated Boarding Pass directory where user drops their PDF files
BOARDING_PASS_FOLDER = os.environ.get(
    "BOARDING_PASS_FOLDER",
    os.path.join(BASE_DIR, "Boarding_Pass")
)

# ---------------------------------------------------------------------------
# Google Drive (optional) - boarding pass PDFs are pulled from this Drive folder
# into GDRIVE_CACHE_FOLDER on "Refresh Folder" / filtration.
# Leave GDRIVE_FOLDER_ID empty to disable.
# ---------------------------------------------------------------------------
GDRIVE_FOLDER_ID = os.environ.get("GDRIVE_FOLDER_ID", "")
GDRIVE_CREDENTIALS_FILE = os.environ.get(
    "GDRIVE_CREDENTIALS_FILE",
    os.path.join(BASE_DIR, "credentials.json")
)
GDRIVE_CACHE_FOLDER = os.path.join(BASE_DIR, "GDrive_Boarding_Pass")

# ---------------------------------------------------------------------------
# Google Drive for Desktop - boarding pass PDFs are read straight from the
# synced "My Drive" folder (no API key needed).
# ---------------------------------------------------------------------------
GDRIVE_LOCAL_SUBFOLDER = os.environ.get("GDRIVE_LOCAL_SUBFOLDER", "Boarding Pass")   # My Drive\Boarding_Pass delete pannitom (2026-12-22)
GDRIVE_FOLDER_SETTING = ""   # Settings -> 6. WhatsApp Setup -> Google Drive Folder


def _detect_gdrive_local_folder():
    """GDRIVE_LOCAL_FOLDER env if set; else '<letter>:\\My Drive\\<subfolder>' (G: first).
    Mirror mode keeps My Drive under the user profile (~\\My Drive), so that is checked last."""
    env = GDRIVE_FOLDER_SETTING or os.environ.get("GDRIVE_LOCAL_FOLDER", "").strip()
    if env:
        return env
    letters = ["G"] + [c for c in "DEFHIJKLMNOPQRSTUVWXYZ"]
    candidates = [f"{c}:\\My Drive" for c in letters] + [os.path.expanduser(r"~\My Drive")]
    for my_drive in candidates:
        if os.path.isdir(my_drive):
            return os.path.join(my_drive, GDRIVE_LOCAL_SUBFOLDER)
    return ""


def get_gdrive_local_folder():
    """Main Google Drive boarding pass folder, or "" when Drive for Desktop is not found."""
    return _detect_gdrive_local_folder() or ""


def get_gdrive_local_folders():
    """Main Drive folder plus existing sibling folders 'Boarding Pass' / 'Boarding_Pass'."""
    main = get_gdrive_local_folder()
    if not main:
        return []
    folders = [main]
    parent = os.path.dirname(main)
    for name in ("IndiGo Boarding Pass", "Boarding Pass", "Boarding_Pass"):   # IndiGo downloads ippo "IndiGo Boarding Pass"-la
        path = os.path.join(parent, name)
        if os.path.isdir(path) and os.path.normcase(path) not in {os.path.normcase(f) for f in folders}:
            folders.append(path)
    return folders


# Folder shown by the "Success Download BP" button next to "Bulk Excel":
# its Excel files can be picked and uploaded with one click.
# Env SUCCESS_BP_FOLDER, else the first of these that exists (else the first one).
_SUCCESS_BP_CANDIDATES = [
    os.path.expanduser(r"~\Downloads\Boarding Pass\Boarding Pass\Success Download BP"),
    os.path.expanduser(r"~\Downloads\Boarding Pass\Success Download BP"),
    r"D:\Projects\Boarding Pass\Success Download BP",
]
SUCCESS_BP_FOLDER = os.environ.get("SUCCESS_BP_FOLDER") or next(
    (p for p in _SUCCESS_BP_CANDIDATES if os.path.isdir(p)), _SUCCESS_BP_CANDIDATES[0])

# Port of this app. 5050 so it can run next to the Boarding Pass Download project (5000).
# The Cloudflare tunnel uses the same port, so WhatsApp fetches PDFs from THIS app.
APP_PORT = int(os.environ.get("APP_PORT") or "5050")

# After an Excel's WhatsApp messages are all sent successfully, that Excel is
# moved here (picked from "Success Download BP" -> the original file is moved;
# uploaded from PC -> the uploaded copy is moved).
WAAS_SENT_SUCCESS_FOLDER = os.environ.get(
    "WAAS_SENT_SUCCESS_FOLDER",
    os.path.join(BASE_DIR, "Waas Sent Success")
)

ALLOWED_EXCEL_EXT = {".xlsx", ".xls"}
ALLOWED_PDF_EXT = {".pdf"}

MIN_VISIBLE_ROWS = 30

# ---------------------------------------------------------------------------
# Default WaaS WhatsApp Credentials
# ---------------------------------------------------------------------------
DEFAULT_API_URL = os.environ.get(
    "WAAS_API_URL",
    "https://cpanel.tesepr.com/WEBAPI/api/Waas/WAASAgentMessageSend"
)
DEFAULT_MAP_ID = os.environ.get("WAAS_MAP_ID", "20261104180148")
DEFAULT_PRODUCT = os.environ.get("WAAS_PRODUCT", "TRAVRAYSINDIA")
DEFAULT_FILE_NAME = os.environ.get("WAAS_FILE_NAME", "Boardingpass")
DEFAULT_HEADER_URL = os.environ.get(
    "WAAS_DEFAULT_HEADER",
    "https://crm.tesepr.com//FileAttachment/Attachment_Zip/10098_1/3W6P_Sample.pdf"
)
DEFAULT_USER_ID = os.environ.get("WAAS_USER_ID", "")
DEFAULT_COUNTRY_CODE = os.environ.get("WAAS_COUNTRY_CODE", "")
DEFAULT_ENTRY_TYPE = os.environ.get("WAAS_ENTRY_TYPE", "")

# Default Template Content as shown in Image 1
DEFAULT_MESSAGE_CONTENT = """🙏 Jaya Jaya Shankara! 🙏
Hara Hara Shankara!

Namaskaram!

Your boarding pass is attached.

Wishing you a safe, comfortable, and spiritually fulfilling journey. May the divine grace and blessings of HH Sri Moolamnaya Sarvagna Sri Kanchi Kamakoti Peetadhipati Jagadguru Sri Shankaracharya Swamigal always be with you!

🙏 Jaya Jaya Shankara! Hara Hara Shankara! 🙏"""

# Base URL where uploaded boarding pass PDFs are publicly accessible
# (a folder URL; the PDF file name is appended). Optional.
BASE_MEDIA_URL = os.environ.get("BASE_MEDIA_URL", "")

# Public internet URL of THIS app (e.g. https://abcd.trycloudflare.com or your domain).
# WhatsApp downloads each passenger's PDF from:
#   <PUBLIC_APP_URL>/api/boardingpass/file/<pdf file name>
# and delivers it to the customer as a PDF attachment.
# localhost / 127.0.0.1 will NOT work - WhatsApp servers cannot reach your PC.
PUBLIC_APP_URL = os.environ.get("PUBLIC_APP_URL", "")

# AUTO_TUNNEL: 1 = start a Cloudflare quick tunnel with the app and always use its
# fresh URL (recommended - trycloudflare URLs change on every restart).
# Set AUTO_TUNNEL=0 if you have a permanent domain in PUBLIC_APP_URL.
AUTO_TUNNEL = os.environ.get("AUTO_TUNNEL", "1") == "1"
CLOUDFLARED_PATH = os.environ.get("CLOUDFLARED_PATH", "")

# DEMO_MODE: 0 = live API calls; 1 = simulate API call
DEMO_MODE = os.environ.get("DEMO_MODE", "0") == "1"


# ---------------------------------------------------------------------------
# Settings -> 6. WhatsApp Setup (portal database) - these values win over the
# defaults above. Empty value = keep the default.
# ---------------------------------------------------------------------------
ENV_DEFAULTS = {"product": DEFAULT_PRODUCT, "map_id": DEFAULT_MAP_ID,
                "bp_folder": BOARDING_PASS_FOLDER, "demo": DEMO_MODE}
MAP_ID_FROM_SETTINGS = False
_APPLIED = {"at": 0.0}


def apply_settings(force=False):
    global DEFAULT_PRODUCT, DEFAULT_MAP_ID, BOARDING_PASS_FOLDER, DEMO_MODE, GDRIVE_FOLDER_SETTING, MAP_ID_FROM_SETTINGS
    import sys
    import time
    if not force and time.time() - _APPLIED["at"] < 3:
        return
    _APPLIED["at"] = time.time()
    try:
        root = os.path.dirname(BASE_DIR)
        if root not in sys.path:
            sys.path.append(root)
        import automation
        v = automation.settings(max_age=0 if force else 3)
    except Exception:
        return

    def get(key):
        return str(v.get(key) or "").strip()

    DEFAULT_PRODUCT = get("wa.product") or ENV_DEFAULTS["product"]
    DEFAULT_MAP_ID = get("wa.map_id") or ENV_DEFAULTS["map_id"]
    MAP_ID_FROM_SETTINGS = bool(get("wa.map_id"))
    folder = get("wa.bp_folder") or ENV_DEFAULTS["bp_folder"]
    if folder != BOARDING_PASS_FOLDER:
        try:
            os.makedirs(folder, exist_ok=True)
            BOARDING_PASS_FOLDER = folder
        except OSError:
            pass
    GDRIVE_FOLDER_SETTING = get("wa.drive_folder")
    DEMO_MODE = (get("wa.demo") == "1") if get("wa.demo") else ENV_DEFAULTS["demo"]


apply_settings(force=True)
