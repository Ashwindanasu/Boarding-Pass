"""
TeSePr Settings -> Client: company accounts (clients) + their users.

Tables (XAMPP MySQL, database 'aeropass'):
  settings_clients       one row per client company
  settings_client_users  extra users of a client (Add User)

Client ID rule:  first 3 letters of the Company Name + current year (2 digits) + random 3 digits
                 e.g. "TeSePr" in 2026 -> TeS26234.  Never typed by hand; kept the same after edits.
Passwords are stored as hashes only (never shown again after saving).

Routes (Settings page, logged-in users only - auth.py before_request checks the login):
  GET  /settings/clients/data             -> every client with its users
  GET  /settings/clients/newid?company=   -> a free Client ID for that company name (preview)
  POST /settings/clients/save   (JSON)    -> add or edit a client + its users; returns the Client ID
"""
import datetime as dt
import json
import random
import re

from flask import jsonify, request
import os

from werkzeug.security import check_password_hash, generate_password_hash

import automation

# TeSePr's own ID on the login page (TeSePr users = Settings -> Change Password users). Change in backend/.env: ORG_ID=...
ORG_ID = (os.environ.get("ORG_ID") or "TESEPR").strip()

TABLES = [
    """CREATE TABLE IF NOT EXISTS settings_clients (
        Id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
        ClientId VARCHAR(16) NOT NULL,
        CompanyName VARCHAR(150) NOT NULL,
        Email VARCHAR(150) NULL,
        Username VARCHAR(80) NOT NULL,
        PasswordHash VARCHAR(255) NOT NULL,
        Location VARCHAR(150) NULL,
        JoiningDate DATE NULL,
        EndDate DATE NULL,
        Logo MEDIUMTEXT NULL,
        Theme TINYINT(1) NOT NULL DEFAULT 0,
        ThemeColor VARCHAR(9) NULL,
        ThemeColor2 VARCHAR(9) NULL,
        CreatedAt DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UpdatedAt DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_client_id (ClientId)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Settings -> Client: client companies'""",
    """CREATE TABLE IF NOT EXISTS settings_client_users (
        Id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
        ClientId VARCHAR(16) NOT NULL,
        Username VARCHAR(80) NOT NULL,
        PasswordHash VARCHAR(255) NOT NULL,
        CreatedAt DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        KEY ix_client (ClientId)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='Settings -> Client: users of each client'""",
]
_READY = [False]
_ID_RE = re.compile(r"^[A-Za-z]{3}\d{5}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_LOGO = 900_000   # data URI length (the page shrinks the logo to 256 px first)
# Airlines a client can be given (Client page -> Choose Airline). Only IndiGo works today, the rest are "Coming soon".
AIRLINES = [("indigo", "IndiGo"), ("airasia", "AirAsia"), ("spicejet", "SpiceJet"), ("akasa", "Akasa Air"), ("airindiaexpress", "Air India Express")]
LIVE_AIRLINES = {"indigo"}


def _airlines(value) -> list:
    """List / 'a,b' text -> known airline keys in the standard order."""
    got = value.split(",") if isinstance(value, str) else (value or [])
    got = {str(x).strip().lower() for x in got}
    return [k for k, _ in AIRLINES if k in got]


def _setup() -> None:
    if not _READY[0]:
        for sql in TABLES:
            automation.run(sql)
        # Client IDs are all capitals (older ones like "Ind26202" -> "IND26202")
        automation.run("UPDATE settings_client_users SET ClientId = UPPER(ClientId) WHERE BINARY ClientId <> BINARY UPPER(ClientId)")
        automation.run("UPDATE settings_clients SET ClientId = UPPER(ClientId) WHERE BINARY ClientId <> BINARY UPPER(ClientId)")
        automation.run("ALTER TABLE settings_clients ADD COLUMN IF NOT EXISTS Airlines VARCHAR(200) NULL "
                       "COMMENT 'Airlines of this client, e.g. indigo,spicejet'")
        automation.run("ALTER TABLE settings_clients ADD COLUMN IF NOT EXISTS AutoTimes TEXT NULL "
                       "COMMENT 'Set Time of this client (JSON, minutes / tries) - used by Automatic > Set Time'")
        automation.run("ALTER TABLE settings_clients ADD COLUMN IF NOT EXISTS ChromeWindows TEXT NULL "
                       "COMMENT 'Chrome Windows limit of this client (JSON, e.g. {\"bp.parallel\": 2})'")
        automation.run("ALTER TABLE settings_clients ADD COLUMN IF NOT EXISTS WaSetup TEXT NULL "
                       "COMMENT 'WhatsApp Setup of this client (JSON: wa.product, wa.map_id, wa.bp_folder, wa.drive_folder)'")
        automation.run("ALTER TABLE settings_clients ADD COLUMN IF NOT EXISTS Access TEXT NULL "
                       "COMMENT 'Access of this client per page (JSON, e.g. {\"checkin\": \"bulk\", \"flown\": \"single\"}; missing = both)'")
        _READY[0] = True


def _prefix(company: str) -> str:
    """First 3 letters of the company name in capitals ("TeSePr" -> "TES")."""
    letters = re.sub(r"[^A-Za-z]", "", company or "")
    return (letters + "XXX")[:3].upper()


def _taken(client_id: str) -> bool:
    if client_id.lower() == ORG_ID.lower():   # never the same as TeSePr's own login ID
        return True
    return bool(automation.run("SELECT 1 AS x FROM settings_clients WHERE ClientId = ?", (client_id,), fetch=True))


def is_settings_admin(user: str) -> bool:
    """Only TeSePr's Admin (ID TESEPR + username Admin) may open Settings / add clients.
    Other TeSePr users and every client login (name@ClientId) cannot. Change in backend/.env: SETTINGS_ADMIN=..."""
    admin = (os.environ.get("SETTINGS_ADMIN") or "Admin").strip().lower()
    return bool(user) and "@" not in user and user.strip().lower() == admin


def is_org(client_id: str) -> bool:
    return (client_id or "").strip().lower() == ORG_ID.lower()


def check_login(client_id: str, username: str, password: str):
    """Login page with a client ID: the client's main login or one of its users.
    -> (username, ClientId) or raises ValueError with the reason."""
    _setup()
    rows = automation.run("SELECT * FROM settings_clients WHERE ClientId = ?", ((client_id or "").strip(),), fetch=True)
    if not rows:
        raise ValueError("Wrong ID, username or password.")
    c = rows[0]
    if c.get("EndDate") and c["EndDate"] < dt.date.today():
        raise ValueError(f"This account ended on {c['EndDate']:%d %b %Y}. Contact TeSePr.")
    if c.get("JoiningDate") and c["JoiningDate"] > dt.date.today():
        raise ValueError(f"This account starts on {c['JoiningDate']:%d %b %Y}.")
    name = (username or "").strip().lower()
    if name == (c["Username"] or "").lower() and check_password_hash(c["PasswordHash"], password or ""):
        return c["Username"], c["ClientId"]
    for u in automation.run("SELECT Username, PasswordHash FROM settings_client_users WHERE ClientId = ?",
                            (c["ClientId"],), fetch=True) or []:
        if name == (u["Username"] or "").lower() and check_password_hash(u["PasswordHash"], password or ""):
            return u["Username"], c["ClientId"]
    raise ValueError("Wrong ID, username or password.")


def brand_for_user(user: str):
    """Logged-in name 'name@ClientId' -> that client's logo (+ colours when Theme = Yes). TeSePr users -> None."""
    if "@" not in (user or ""):
        return None
    cid = user.rsplit("@", 1)[1]
    _setup()
    rows = automation.run("SELECT Logo, Theme, ThemeColor, ThemeColor2 FROM settings_clients WHERE ClientId = ?",
                          (cid,), fetch=True)
    if not rows:
        return None
    r, brand = rows[0], {}
    if r.get("Theme") and _COLOR_RE.match(r.get("ThemeColor") or ""):
        brand.update(palette(r["ThemeColor"], r.get("ThemeColor2") or ""))
    if r.get("Logo"):
        brand["logo"] = r["Logo"]
    return brand or None


def airlines_for_user(user: str) -> list:
    """Airlines shown in the portal's logo dropdown: a client login -> the airlines given to that client,
    TeSePr -> all. [{key, name, live}]"""
    keys = [k for k, _ in AIRLINES]
    if "@" in (user or ""):
        _setup()
        rows = automation.run("SELECT Airlines FROM settings_clients WHERE ClientId = ?", (user.rsplit("@", 1)[1],), fetch=True)
        keys = _airlines(rows[0].get("Airlines") or "") if rows else []
    names = dict(AIRLINES)
    return [{"key": k, "name": names[k], "live": k in LIVE_AIRLINES} for k in keys]


def set_airlines(row_id: int, airlines) -> list:
    _setup()
    keys = _airlines(airlines)
    if not automation.run("SELECT Id FROM settings_clients WHERE Id = ?", (int(row_id),), fetch=True):
        raise ValueError("This client was not found (deleted?). Reload the page.")
    automation.run("UPDATE settings_clients SET Airlines = ? WHERE Id = ?", (",".join(keys) or None, int(row_id)))
    return keys


def _times(value) -> dict | None:
    """Saved JSON / dict -> {key: int} with only known keys inside the allowed range. Nothing valid -> None."""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else None
        except ValueError:
            value = None
    if not isinstance(value, dict):
        return None
    out = {}
    for key, (low, high) in automation.TIME_LIMITS.items():
        try:
            v = round(float(value.get(key)))
        except (TypeError, ValueError):
            continue
        if low <= v <= high:
            out[key] = v
    for key in automation.START_KEYS:   # Start on / Download on (date & time text)
        if automation.start_epoch(value.get(key)):
            out[key] = str(value[key])[:16]
    gates = [g for g in GATE_KEYS if g in (value.get("gates") or [])]   # Set Time "Manually Run" toggles
    if gates:
        out["gates"] = gates
    return out or None


def check_times(value) -> dict | None:
    """Set Time page Apply: every time must be filled and inside its range (raises ValueError). None / {} = remove."""
    if not value:
        return None
    if not isinstance(value, dict):
        raise ValueError("Wrong Set Time values.")
    out = {}
    for key, (low, high) in automation.TIME_LIMITS.items():
        group, label, unit = automation.TIME_LABELS[key]
        try:
            v = round(float(value.get(key)))
        except (TypeError, ValueError):
            raise ValueError(f"{group} - {label}: enter a number.") from None
        if not low <= v <= high:
            raise ValueError(f"{group} - {label}: must be between {low} and {high} {'minutes' if unit == 'min' else 'tries'}.")
        out[key] = v
    names = {"checkin.start_at": "Web Checkin - Start on", "bp.start_at": "Boarding Pass - Download on"}
    for key in automation.START_KEYS:   # kaali = udane; date & time irundhaa sariyaana format venum
        raw = str(value.get(key) or "").strip()
        if not raw:
            continue
        if not automation.start_epoch(raw):
            raise ValueError(f"{names[key]}: choose a valid date and time.")
        out[key] = raw[:16]
    ck, bp_at = (automation.start_epoch(out.get(k)) for k in automation.START_KEYS)
    if ck and bp_at and bp_at <= ck:
        raise ValueError("Boarding Pass - Download on must be later than Web Checkin - Start on.")
    gates = [g for g in GATE_KEYS if g in (value.get("gates") or [])]   # Set Time "Manually Run" toggles
    if gates:
        out["gates"] = gates
    return out


GATE_KEYS = ("checkin", "bp", "waas", "flown")   # Set Time: indha steps "Manually Run" (All files-la Run kudutha dhaan odum)


def company_times(client_id: str) -> dict | None:
    """Set Time of a company (Client ID) or None when it has none (TeSePr itself, or not set yet)."""
    cid = (client_id or "").strip()
    if not cid or is_org(cid):
        return None
    _setup()
    rows = automation.run("SELECT AutoTimes FROM settings_clients WHERE ClientId = ?", (cid,), fetch=True)
    return _times(rows[0].get("AutoTimes")) if rows else None


def set_times(row_id: int, times) -> dict | None:
    _setup()
    times = check_times(times)
    if not automation.run("SELECT Id FROM settings_clients WHERE Id = ?", (int(row_id),), fetch=True):
        raise ValueError("This client was not found (deleted?). Reload the page.")
    automation.run("UPDATE settings_clients SET AutoTimes = ? WHERE Id = ?",
                   (json.dumps(times) if times else None, int(row_id)))
    return times


# ---------------- Chrome Windows (per company limit) + WhatsApp Setup (per company)
WINDOW_KEYS = {"checkin.parallel": "Web Checkin", "bp.parallel": "Boarding Pass", "flown.parallel": "Flown"}
WA_KEYS = ("wa.product", "wa.map_id", "wa.bp_folder", "wa.drive_folder")
_CO_CACHE: dict = {}   # (column, ClientId) -> (time, value) - lanes ask every booking, so 15 s cache


def _json(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        got = json.loads(value) if isinstance(value, str) and value.strip() else {}
    except ValueError:
        got = {}
    return got if isinstance(got, dict) else {}


def _windows(value) -> dict | None:
    out = {}
    for key in WINDOW_KEYS:
        try:
            n = int(float(_json(value).get(key)))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= 15:
            out[key] = n
    return out or None


def _wa(value) -> dict | None:
    out = {k: str(_json(value).get(k) or "").strip()[:300] for k in WA_KEYS}
    out = {k: v for k, v in out.items() if v}
    return out or None


def check_windows(value) -> dict | None:
    """Chrome Windows page Apply: each 1-15 (raises ValueError). None / {} = remove."""
    if not value:
        return None
    out = {}
    for key, name in WINDOW_KEYS.items():
        try:
            n = int(float(value.get(key)))
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"{name}: enter a number of windows.") from None
        if not 1 <= n <= 15:
            raise ValueError(f"{name}: windows must be between 1 and 15.")
        out[key] = n
    return out


def check_wa(value) -> dict | None:
    """WhatsApp Setup page Apply. Empty fields = use the common WhatsApp Setup. Raises ValueError."""
    if not value:
        return None
    w = {k: str((value or {}).get(k) or "").strip() for k in WA_KEYS}
    if w["wa.map_id"] and not w["wa.map_id"].isdigit():
        raise ValueError("Mapping ID must be numbers only.")
    # Form-la ippo ore "Boarding Pass Folder" box: adhe path save + read (drive_folder) rendukkum.
    # Adhanaala first folder-ah create pannittu, appuram Drive folder irukkaa nu check.
    if w["wa.bp_folder"]:
        try:
            os.makedirs(w["wa.bp_folder"], exist_ok=True)
        except OSError:
            raise ValueError("Boarding Pass Folder cannot be created: " + w["wa.bp_folder"]) from None
    if w["wa.drive_folder"] and not os.path.isdir(w["wa.drive_folder"]):
        raise ValueError("Google Drive Folder not found: " + w["wa.drive_folder"])
    return _wa(w)


def _co_value(column: str, client_id: str, parse):
    import time
    cid = (client_id or "").strip().upper()
    if not cid or is_org(cid):
        return None
    hit = _CO_CACHE.get((column, cid))
    if hit and time.time() - hit[0] < 15:
        return hit[1]
    try:
        _setup()
        rows = automation.run(f"SELECT {column} AS v FROM settings_clients WHERE ClientId = ?", (cid,), fetch=True)
        value = parse(rows[0].get("v")) if rows else None
    except Exception as e:  # noqa: BLE001
        print(f"[clients] {column} of {cid} not read ({e})")
        return hit[1] if hit else None
    _CO_CACHE[(column, cid)] = (time.time(), value)
    return value


def company_windows(client_id: str) -> dict | None:
    """Chrome Windows limit of a company {key: n} or None (= only the common limit)."""
    return _co_value("ChromeWindows", client_id, _windows)


def company_wa(client_id: str) -> dict | None:
    """WhatsApp Setup of a company {wa.product, ...} (only the filled ones) or None."""
    return _co_value("WaSetup", client_id, _wa)


def all_wa_folders() -> list:
    """Boarding Pass / Google Drive folders of every client (WhatsApp looks for PDFs in these too)."""
    try:
        _setup()
        rows = automation.run("SELECT WaSetup FROM settings_clients WHERE WaSetup IS NOT NULL", fetch=True) or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        w = _wa(r.get("WaSetup")) or {}
        out += [w[k] for k in ("wa.bp_folder", "wa.drive_folder") if w.get(k)]
    return out


def _set_json(column: str, row_id: int, value) -> None:
    _setup()
    rows = automation.run("SELECT ClientId FROM settings_clients WHERE Id = ?", (int(row_id),), fetch=True)
    if not rows:
        raise ValueError("This client was not found (deleted?). Reload the page.")
    automation.run(f"UPDATE settings_clients SET {column} = ? WHERE Id = ?", (json.dumps(value) if value else None, int(row_id)))
    _CO_CACHE.pop((column, rows[0]["ClientId"].upper()), None)


def set_windows(row_id: int, value) -> dict | None:
    value = check_windows(value)
    _set_json("ChromeWindows", row_id, value)
    return value


def set_wa(row_id: int, value) -> dict | None:
    value = check_wa(value)
    _set_json("WaSetup", row_id, value)
    return value


# ---------------- Access (per page: Only Bulk Upload / Only Single Upload / Both). TeSePr's own ID = always Both.
ACCESS_PAGES = {"checkin": "Web Checkin", "bp": "Boarding Pass", "whatsapp": "WhatsApp Sender", "flown": "Flown"}
ACCESS_MODES = ("both", "bulk", "single")


def _access(value) -> dict | None:
    """Saved JSON / dict -> {page: "bulk" | "single"} (Both is not stored). Nothing limited -> None."""
    got = _json(value)
    out = {p: got[p] for p in ACCESS_PAGES if got.get(p) in ("bulk", "single")}
    return out or None


def check_access(value) -> dict | None:
    """Access page Apply: every value must be both / bulk / single (raises ValueError). None / {} = all Both."""
    if not value:
        return None
    if not isinstance(value, dict):
        raise ValueError("Wrong Access values.")
    for page, name in ACCESS_PAGES.items():
        mode = value.get(page, "both") or "both"
        if mode not in ACCESS_MODES:
            raise ValueError(f"{name}: choose Both, Only Bulk Upload or Only Single Upload.")
    return _access(value)


def company_access(client_id: str) -> dict | None:
    """Access limits of a company {page: "bulk" | "single"} or None (= Both everywhere)."""
    return _co_value("Access", client_id, _access)


def access_for_user(user: str) -> dict:
    """Logged-in name -> {page: "both" | "bulk" | "single"} for all 4 pages. TeSePr logins -> Both everywhere."""
    out = {p: "both" for p in ACCESS_PAGES}
    if "@" in (user or ""):
        out.update(company_access(user.rsplit("@", 1)[1]) or {})
    return out


def set_access(row_id: int, value) -> dict | None:
    value = check_access(value)
    _set_json("Access", row_id, value)
    return value


def new_id(company: str) -> str:
    head = _prefix(company) + dt.date.today().strftime("%y")
    for _ in range(200):
        cid = f"{head}{random.randint(100, 999)}"
        if not _taken(cid):
            return cid
    raise ValueError("No free Client ID left for this company name this year.")


def _date(text: str):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"Wrong date: {text}") from None


def _iso(v):
    return v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else (v or "")


def all_clients() -> list:
    _setup()
    rows = automation.run("SELECT * FROM settings_clients ORDER BY Id DESC", fetch=True) or []
    users = automation.run("SELECT Id, ClientId, Username, CreatedAt FROM settings_client_users ORDER BY Id",
                           fetch=True) or []
    by_client: dict = {}
    for u in users:
        by_client.setdefault(u["ClientId"], []).append(
            {"id": u["Id"], "username": u["Username"],
             "created": u["CreatedAt"].strftime("%Y-%m-%dT%H:%M:%S") if u.get("CreatedAt") else ""})
    out = []
    for r in rows:
        out.append({
            "id": r["Id"], "client_id": r["ClientId"], "company": r["CompanyName"], "email": r.get("Email") or "",
            "username": r["Username"], "location": r.get("Location") or "",
            "joining": _iso(r.get("JoiningDate")), "end": _iso(r.get("EndDate")),
            "logo": r.get("Logo") or "", "theme": bool(r.get("Theme")),
            "color": r.get("ThemeColor") or "", "color2": r.get("ThemeColor2") or "",
            "airlines": _airlines(r.get("Airlines") or ""),
            "times": _times(r.get("AutoTimes")),
            "windows": _windows(r.get("ChromeWindows")),
            "wa": _wa(r.get("WaSetup")),
            "access": _access(r.get("Access")),
            "created": r["CreatedAt"].strftime("%Y-%m-%dT%H:%M:%S") if r.get("CreatedAt") else "",
            "users": by_client.get(r["ClientId"], []),
        })
    return out


def save(data: dict) -> dict:
    """Add (no id) or edit (id) one client and its users. Raises ValueError with a clear message."""
    _setup()
    row_id = data.get("id")
    company = str(data.get("company") or "").strip()
    email = str(data.get("email") or "").strip()
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    location = str(data.get("location") or "").strip()
    joining, end = _date(data.get("joining")), _date(data.get("end"))
    theme = bool(data.get("theme"))
    color, color2 = str(data.get("color") or ""), str(data.get("color2") or "")
    if not company:
        raise ValueError("Enter the Company Name.")
    if not username:
        raise ValueError("Enter the Username.")
    if email and not _EMAIL_RE.match(email):
        raise ValueError("Enter a correct Email address.")
    if joining and end and end < joining:
        raise ValueError("End Date must be after the Joining Date.")
    if not row_id and len(password) < 6:
        raise ValueError("Password must have at least 6 characters (or press Generate).")
    if row_id and password and len(password) < 6:
        raise ValueError("New password must have at least 6 characters.")
    color = color if _COLOR_RE.match(color) else ""
    color2 = color2 if _COLOR_RE.match(color2) else ""
    air = data.get("airlines")   # None = keep, list = these airlines
    air = None if air is None else ",".join(_airlines(air))
    times = data.get("times")   # None = keep, {} = remove, {...} = Set Time of this client
    times = None if times is None else (json.dumps(check_times(times)) if times else "")
    windows = data.get("windows")   # None = keep (new client: Chrome Windows / WhatsApp Setup chosen before Save)
    windows = None if windows is None else (json.dumps(check_windows(windows)) if windows else "")
    wa = data.get("wa")
    wa = None if wa is None else (json.dumps(check_wa(wa)) if check_wa(wa) else "")
    access = data.get("access")   # None = keep, {} = Both everywhere, {...} = limits
    access = None if access is None else (json.dumps(check_access(access)) if check_access(access) else "")
    logo = data.get("logo")   # None = keep, "" = remove, "data:image/..." = new
    if logo and (not str(logo).startswith("data:image/") or len(logo) > MAX_LOGO):
        raise ValueError("Logo must be an image (PNG / JPG / SVG) under 600 KB.")

    users = []
    for u in data.get("users") or []:
        name, pw = str(u.get("username") or "").strip(), str(u.get("password") or "")
        uid = u.get("id")
        if not name and not pw and not uid:
            continue   # empty row
        if not name:
            raise ValueError("Every added user needs a Username.")
        if not uid and len(pw) < 6:
            raise ValueError(f"User '{name}': password must have at least 6 characters.")
        users.append((uid, name, pw))
    names = [n.lower() for _, n, _ in users] + [username.lower()]
    if len(names) != len(set(names)):
        raise ValueError("Usernames must be different from each other.")

    conn = automation.connect()
    try:
        with conn.cursor() as cur:
            if row_id:
                cur.execute("SELECT ClientId FROM settings_clients WHERE Id = %s", (row_id,))
                got = cur.fetchone()
                if not got:
                    raise ValueError("This client was not found (deleted?). Reload the page.")
                cid = got["ClientId"] if isinstance(got, dict) else got[0]
                sets = ["CompanyName=%s", "Email=%s", "Username=%s", "Location=%s", "JoiningDate=%s", "EndDate=%s",
                        "Theme=%s", "ThemeColor=%s", "ThemeColor2=%s"]
                args = [company, email or None, username, location or None, joining, end, int(theme),
                        color or None, color2 or None]
                if password:
                    sets.append("PasswordHash=%s")
                    args.append(generate_password_hash(password))
                if logo is not None:
                    sets.append("Logo=%s")
                    args.append(logo or None)
                if air is not None:
                    sets.append("Airlines=%s")
                    args.append(air or None)
                if times is not None:
                    sets.append("AutoTimes=%s")
                    args.append(times or None)
                if windows is not None:
                    sets.append("ChromeWindows=%s")
                    args.append(windows or None)
                if wa is not None:
                    sets.append("WaSetup=%s")
                    args.append(wa or None)
                if access is not None:
                    sets.append("Access=%s")
                    args.append(access or None)
                if not cid.upper().startswith(_prefix(company)):   # Company Name changed -> ID from the new name
                    old, cid = cid, new_id(company)
                    sets.append("ClientId=%s")
                    args.append(cid)
                    cur.execute("UPDATE settings_client_users SET ClientId = %s WHERE ClientId = %s", (cid, old))
                cur.execute(f"UPDATE settings_clients SET {', '.join(sets)} WHERE Id = %s", (*args, row_id))
            else:
                cid = str(data.get("client_id") or "")
                if not (_ID_RE.match(cid) and cid.startswith(_prefix(company) + dt.date.today().strftime("%y"))
                        and not _taken(cid)):
                    cid = new_id(company)
                cur.execute("INSERT INTO settings_clients (ClientId, CompanyName, Email, Username, PasswordHash, Location, "
                            "JoiningDate, EndDate, Logo, Theme, ThemeColor, ThemeColor2, Airlines, AutoTimes, ChromeWindows, WaSetup, Access) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (cid, company, email or None, username, generate_password_hash(password), location or None,
                             joining, end, logo or None, int(theme), color or None, color2 or None, air or None,
                             times or None, windows or None, wa or None, access or None))
                row_id = cur.lastrowid
            keep = [int(uid) for uid, _, _ in users if uid]
            removed = [int(x) for x in data.get("removed_users") or [] if str(x).isdigit() and int(x) not in keep]
            for uid in removed:
                cur.execute("DELETE FROM settings_client_users WHERE Id = %s AND ClientId = %s", (uid, cid))
            for uid, name, pw in users:
                if uid:
                    if pw:
                        cur.execute("UPDATE settings_client_users SET Username=%s, PasswordHash=%s WHERE Id=%s AND ClientId=%s",
                                    (name, generate_password_hash(pw), uid, cid))
                    else:
                        cur.execute("UPDATE settings_client_users SET Username=%s WHERE Id=%s AND ClientId=%s",
                                    (name, uid, cid))
                else:
                    cur.execute("INSERT INTO settings_client_users (ClientId, Username, PasswordHash) VALUES (%s, %s, %s)",
                                (cid, name, generate_password_hash(pw)))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "id": row_id, "client_id": cid}


def _rgb(h: str) -> tuple:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02x}" for v in c)


def _mix(a, b, t: float) -> tuple:
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _lum(c) -> float:
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def palette(color: str, color2: str = "") -> dict:
    """Two logo colours -> every brand variable the pages use (assets/css/theme.css --b0 ... --b3)."""
    c1 = _rgb(color)
    c2 = _rgb(color2) if _COLOR_RE.match(color2 or "") else c1
    white, black = (255, 255, 255), (0, 0, 0)
    main = c1
    while _lum(main) > 0.55:          # buttons keep white text readable
        main = _mix(main, black, 0.15)
    end = c2
    while _lum(end) > 0.7:
        end = _mix(end, black, 0.12)
    mid = _mix(main, end, 0.5)
    return {
        "b0": _hex(_mix(main, black, 0.08)), "b1": _hex(main), "b1rgb": ", ".join(str(round(v)) for v in main),
        "b1d": _hex(_mix(main, black, 0.22)), "b1l": _hex(_mix(main, white, 0.4)), "b1l2": _hex(_mix(main, white, 0.6)),
        "b2": _hex(mid), "b2rgb": ", ".join(str(round(v)) for v in mid),
        "b3": _hex(end), "b3rgb": ", ".join(str(round(v)) for v in end),
        "b1s": _hex(_mix(main, white, 0.9)), "b1s2": _hex(_mix(main, white, 0.72)), "b1s3": _hex(_mix(main, white, 0.84)),
    }


def active_brand():
    """Site brand from Settings -> Client (latest saved client wins):
         logo   - the client's uploaded logo replaces the TeSePr logo (top bar, login page)
         colours - only when that client has Theme = Yes
       None -> TeSePr logo + TeSePr colours."""
    _setup()
    brand = {}
    rows = automation.run("SELECT ThemeColor, ThemeColor2 FROM settings_clients WHERE Theme = 1 AND ThemeColor IS NOT NULL "
                          "ORDER BY COALESCE(UpdatedAt, CreatedAt) DESC, Id DESC LIMIT 1", fetch=True)
    if rows and _COLOR_RE.match(rows[0]["ThemeColor"] or ""):
        brand.update(palette(rows[0]["ThemeColor"], rows[0].get("ThemeColor2") or ""))
    logo = automation.run("SELECT Logo FROM settings_clients WHERE Logo IS NOT NULL AND Logo <> '' "
                          "ORDER BY COALESCE(UpdatedAt, CreatedAt) DESC, Id DESC LIMIT 1", fetch=True)
    if logo:
        brand["logo"] = logo[0]["Logo"]
    return brand or None


def delete(row_id: int) -> str:
    """Remove a client and all its users for good. Returns the deleted Client ID."""
    _setup()
    rows = automation.run("SELECT ClientId FROM settings_clients WHERE Id = ?", (int(row_id),), fetch=True)
    if not rows:
        raise ValueError("This client was not found (already deleted?). Reload the page.")
    cid = rows[0]["ClientId"]
    automation.run("DELETE FROM settings_client_users WHERE ClientId = ?", (cid,))
    automation.run("DELETE FROM settings_clients WHERE Id = ?", (int(row_id),))
    return cid


def change_password(row_id: int, old: str, new: str, confirm: str, user_id: int = 0) -> str:
    """Client login (or, with user_id, one of its users) password: old one must match, new = confirm,
    at least 6 characters. Returns the Client ID."""
    _setup()
    rows = automation.run("SELECT ClientId, PasswordHash FROM settings_clients WHERE Id = ?", (int(row_id),), fetch=True)
    if not rows:
        raise ValueError("This client was not found (deleted?). Reload the page.")
    table, key = "settings_clients", int(row_id)
    if user_id:
        rows = automation.run("SELECT ClientId, PasswordHash FROM settings_client_users WHERE Id = ? AND ClientId = ?",
                              (int(user_id), rows[0]["ClientId"]), fetch=True)
        if not rows:
            raise ValueError("This user was not found (removed?). Reload the page.")
        table, key = "settings_client_users", int(user_id)
    if not old or not check_password_hash(rows[0]["PasswordHash"] or "", old):
        raise ValueError("Old password is wrong.")
    if len(new or "") < 6:
        raise ValueError("New password must have at least 6 characters.")
    if new != confirm:
        raise ValueError("New password and Confirm password do not match.")
    if new == old:
        raise ValueError("New password must be different from the old password.")
    automation.run(f"UPDATE {table} SET PasswordHash = ? WHERE Id = ?", (generate_password_hash(new), key))
    return rows[0]["ClientId"]


def init(app) -> None:
    @app.post("/settings/clients/airlines")
    def clients_airlines():
        try:
            d = request.get_json(silent=True) or {}
            return jsonify(ok=True, airlines=set_airlines(int(d.get("id") or 0), d.get("airlines") or []))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not applied ({e})."), 500

    @app.post("/settings/clients/times")
    def clients_times():
        """Client page -> Set Time -> Apply: the times used when this company picks Automatic > Set Time."""
        try:
            d = request.get_json(silent=True) or {}
            return jsonify(ok=True, times=set_times(int(d.get("id") or 0), d.get("times")))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not applied ({e})."), 500

    @app.post("/settings/clients/windows")
    def clients_windows():
        """Client page -> Chrome Windows -> Apply: max Chrome windows for this company's bookings."""
        try:
            d = request.get_json(silent=True) or {}
            return jsonify(ok=True, windows=set_windows(int(d.get("id") or 0), d.get("windows")))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not applied ({e})."), 500

    @app.post("/settings/clients/wa")
    def clients_wa():
        """Client page -> WhatsApp Setup -> Apply: Product / MapId / folders for this company."""
        try:
            d = request.get_json(silent=True) or {}
            return jsonify(ok=True, wa=set_wa(int(d.get("id") or 0), d.get("wa")))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not applied ({e})."), 500

    @app.post("/settings/clients/access")
    def clients_access():
        """Client page -> Access -> Apply: per page Only Bulk Upload / Only Single Upload / Both."""
        try:
            d = request.get_json(silent=True) or {}
            return jsonify(ok=True, access=set_access(int(d.get("id") or 0), d.get("access")))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not applied ({e})."), 500

    @app.get("/settings/clients/common")
    def clients_common():
        """Common Chrome Windows + WhatsApp Setup values (shown when a client has none of its own)."""
        try:
            v = automation.settings()
            wa = {k: str(v.get(k) or "").strip() for k in WA_KEYS}
            try:   # empty = the WhatsApp app's built-in default (same as Settings > WhatsApp Setup)
                cfg = automation._cfg()
                d, drive = cfg.ENV_DEFAULTS, cfg.get_gdrive_local_folders()
                wa = {"wa.product": wa["wa.product"] or d["product"], "wa.map_id": wa["wa.map_id"] or d["map_id"],
                      "wa.bp_folder": wa["wa.bp_folder"] or d["bp_folder"],
                      "wa.drive_folder": wa["wa.drive_folder"] or (drive[0] if drive else "")}
            except Exception:  # noqa: BLE001
                pass
            try:
                import wa_setups
                folders = wa_setups.folder_choices()   # Boarding Pass Folder dropdown
            except Exception:  # noqa: BLE001
                folders = []
            return jsonify(windows={k: automation.num(v, k, 1) for k in WINDOW_KEYS}, wa=wa, folders=folders)
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Could not read the settings ({e})."), 500

    @app.post("/settings/clients/password")
    def clients_password():
        try:
            d = request.get_json(silent=True) or {}
            cid = change_password(int(d.get("id") or 0), str(d.get("old") or ""), str(d.get("new") or ""),
                                  str(d.get("confirm") or ""), int(d.get("user_id") or 0))
            return jsonify(ok=True, client_id=cid)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Password not changed ({e})."), 500

    @app.get("/settings/clients/data")
    def clients_data():
        try:
            return jsonify(clients=all_clients())
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Could not read clients ({e})."), 500

    @app.get("/settings/clients/newid")
    def clients_newid():
        try:
            _setup()
            return jsonify(client_id=new_id(request.args.get("company", "")))
        except Exception as e:  # noqa: BLE001
            return jsonify(error=str(e)), 400

    @app.post("/settings/clients/delete")
    def clients_delete():
        try:
            data = request.get_json(silent=True) or {}
            return jsonify(ok=True, client_id=delete(int(data.get("id") or 0)))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not deleted ({e})."), 500

    @app.post("/settings/clients/save")
    def clients_save():
        try:
            return jsonify(save(request.get_json(silent=True) or {}))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not saved ({e})."), 500
