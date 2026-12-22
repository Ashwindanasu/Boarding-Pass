"""
Automatic Time Setup - shared by all apps (Portal, Boarding Pass, WhatsApp, Flown).

  * Database   : XAMPP MySQL database "aeropass" (dbconn.py) - same database as the WhatsApp tool.
                 Tables -> database\\automation.sql (runs automatically, safe to run again).
                 View the data: http://localhost/phpmyadmin
  * settings() : Automatic Time Setup values (cached ~20 s, so changes apply within a minute).
  * log()      : one line in settings_records_activity (Settings -> Records). Never raises.

Each app runs its own small background loop and uses these helpers:
  Web Checkin   (web.py)                            -'Opens Later' rows -> auto check-in when it opens
  Boarding Pass (same file)                          - 'Not Available' rows -> re-check every N minutes
  WhatsApp      (WhatsApp\\app.py)                    - new 'Success Download BP' Excel -> send after N minutes
  Flown         (Flown\\web.py)                       - downloaded boarding passes -> check N minutes after departure
"""
import datetime as dt
import importlib.util
import os
import re
import threading

ROOT = os.path.dirname(os.path.abspath(__file__))
SQL_FILE = os.path.join(ROOT, "database", "automation.sql")
WA_CONFIG = os.path.join(ROOT, "WhatsApp", "config.py")

# Same as database\automation.sql (used when the database cannot be reached)
DEFAULTS = {
    "checkin.enabled": "1", "checkin.after_open_min": "5", "checkin.retry_min": "60",
    "checkin.parallel": "1",
    "bp.enabled": "1", "bp.after_checkin_min": "20", "bp.interval_min": "60", "bp.max_checks": "24",
    "bp.parallel": "2",
    "waas.enabled": "1", "waas.delay_min": "10", "waas.enabled_at": "",
    "chrome.hidden": "0", "ui.theme": "light", "airline": "indigo",
    "wa.product": "", "wa.map_id": "", "wa.bp_folder": "", "wa.drive_folder": "", "wa.demo": "",
    "flown.enabled": "1", "flown.after_dep_min": "180", "flown.retry_min": "60", "flown.max_checks": "3",
    "flown.parallel": "10",
    # Automatic "Start on" (Web Checkin) / "Download on" (Boarding Pass): "YYYY-MM-DDTHH:MM", kaali = udane
    "checkin.start_at": "", "bp.start_at": "",
}
START_KEYS = ("checkin.start_at", "bp.start_at")


def start_epoch(text) -> float:
    """'2026-12-05T10:00' (local time) -> epoch seconds; thappu / kaali -> 0."""
    import time
    t = str(text or "").strip()
    if not t:
        return 0
    try:
        return time.mktime(time.strptime(t[:16], "%Y-%m-%dT%H:%M"))
    except (ValueError, OverflowError):
        return 0
MODULES = {"checkin": "Web Checkin", "bp": "Boarding Pass", "waas": "WhatsApp (WaaS)", "flown": "Flown"}


class DBError(Exception):
    """Database connect / query failed."""


# --------------------------------------------------------------- Database ----

_CFG = None
_SETUP_LOCK = threading.Lock()
_READY = False


def _cfg():
    """WhatsApp\\config.py loaded as 'wa_config' (no clash with any app's own 'config' module)."""
    global _CFG
    if _CFG is None:
        spec = importlib.util.spec_from_file_location("wa_config", WA_CONFIG)
        _CFG = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_CFG)
    return _CFG


def connect():
    """XAMPP MySQL connection (dbconn.py). Rows = dict."""
    import dbconn
    try:
        return dbconn.connect()
    except Exception as e:
        raise DBError(f"XAMPP MySQL is not reachable ({e}). Start MySQL in the XAMPP Control Panel.") from e


def run(sql: str, params=(), fetch=False):
    """fetch=True -> list of dict rows; otherwise number of rows changed. SQL-la '?' placeholder."""
    setup()
    return _run(sql, params, fetch)


def _run(sql: str, params=(), fetch=False):
    import dbconn
    import pymysql
    conn = connect()
    try:
        with conn.cursor() as cur:
            n = cur.execute(dbconn._sql(sql), tuple(params or ()))
            rows = list(cur.fetchall()) if fetch else None
        conn.commit()
        return rows if fetch else n
    except pymysql.MySQLError as e:
        raise DBError(str(e)) from e
    finally:
        conn.close()


def setup() -> None:
    """Runs database\\automation.sql once per process (creates missing tables + default settings)."""
    global _READY
    if _READY:
        return
    with _SETUP_LOCK:
        if _READY:
            return
        import dbconn
        with open(SQL_FILE, encoding="utf-8") as f:
            script = f.read()
        try:
            dbconn.run_script(script)
        except Exception as e:
            raise DBError(f"Could not create the TeSePr tables in XAMPP MySQL ({e})") from e
        # Company ID on every upload / booking (each company sees only its own data). Old rows = TeSePr.
        import company as _co
        for sql in ("ALTER TABLE settings_records_files ADD COLUMN IF NOT EXISTS CompanyId VARCHAR(16) NOT NULL "
                    f"DEFAULT '{_co.ORG}' AFTER Kind",
                    "ALTER TABLE settings_records_files ADD INDEX IF NOT EXISTS ix_company (CompanyId)",
                    "ALTER TABLE bookings ADD COLUMN IF NOT EXISTS company_id VARCHAR(16) NOT NULL "
                    f"DEFAULT '{_co.ORG}' AFTER file_name",
                    "ALTER TABLE bookings ADD INDEX IF NOT EXISTS ix_company (company_id)"):
            try:
                _run(sql)
            except Exception as e:  # noqa: BLE001
                print(f"[automation] company column not added ({e})")
        # WhatsApp auto-send: only Excel files saved from now on (old files are never sent by surprise)
        _run("UPDATE settings_options SET SettingValue = ?, UpdatedAt = NOW() "
             "WHERE SettingKey = 'waas.enabled_at' AND SettingValue = ''", (now_text(),))
        _READY = True
    sync_bookings_soon(2)


# --------------------------------------------------------------- Settings ----

_CACHE = {"at": 0.0, "values": None}


def now_text() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def settings(max_age: float = 20) -> dict:
    """All Automatic Time Setup values (strings). Falls back to the last known / default values."""
    import time
    if _CACHE["values"] is not None and time.time() - _CACHE["at"] < max_age:
        return dict(_CACHE["values"])
    try:
        rows = run("SELECT SettingKey, SettingValue FROM settings_options", fetch=True)
        values = dict(DEFAULTS)
        values.update({r["SettingKey"]: r["SettingValue"] for r in rows})
        _CACHE.update(at=time.time(), values=values)
    except Exception as e:
        print(f"[automation] settings not loaded from database ({e}); using {'last' if _CACHE['values'] else 'default'} values")
        _CACHE["at"] = time.time()  # do not hammer a database that is down
        if _CACHE["values"] is None:
            _CACHE["values"] = dict(DEFAULTS)
    return dict(_CACHE["values"])


def num(values: dict, key: str, low: int = 0) -> int:
    try:
        return max(low, int(float(values.get(key) or DEFAULTS.get(key) or 0)))
    except ValueError:
        return max(low, int(DEFAULTS.get(key) or 0))


def on(values: dict, module: str) -> bool:
    return str(values.get(f"{module}.enabled", "0")) == "1"


def save_settings(new: dict, user: str = "") -> None:
    """Saves the given keys. Switching WhatsApp auto-send ON starts from 'now' (old Excel files are skipped)."""
    old = settings(max_age=0)
    if new.get("waas.enabled") == "1" and old.get("waas.enabled") != "1":
        new["waas.enabled_at"] = now_text()
    for key, value in new.items():
        if key not in DEFAULTS:
            continue
        run("""INSERT INTO settings_options (SettingKey, SettingValue, UpdatedBy) VALUES (?, ?, ?)
               ON DUPLICATE KEY UPDATE SettingValue = VALUES(SettingValue), UpdatedAt = NOW(),
                                       UpdatedBy = VALUES(UpdatedBy)""",
            (key, str(value), user))
    _CACHE["at"] = 0.0


# ------------------------------------------------------------------ Records ----

# Run mode codes (Records page-la badge): manual | auto-default | auto-set
MODE_NAMES = {"manual": "Manual", "auto-default": "Automatic · Default Time", "auto-set": "Automatic · Set Time"}
# Times-ai Records-la padikka mudiyura maadhiri kaatta (group, label, unit)
TIME_LABELS = {
    "checkin.after_open_min": ("Web Checkin", "Start after it opens", "min"),
    "checkin.retry_min": ("Web Checkin", "If not open, try again every", "min"),
    "bp.after_checkin_min": ("Boarding Pass", "Download after check-in", "min"),
    "bp.interval_min": ("Boarding Pass", "If not available, try again every", "min"),
    "bp.max_checks": ("Boarding Pass", "Stop after", "tries"),
    "waas.delay_min": ("WhatsApp", "Send after download", "min"),
    "flown.after_dep_min": ("Flown", "Check after departure", "min"),
    "flown.retry_min": ("Flown", "If it fails, try again after", "min"),
    "flown.max_checks": ("Flown", "Stop after", "tries"),
}
# Set Time (Settings -> Clients -> Set Time) values-kku allowed range: key -> (low, high)
TIME_LIMITS = {
    "checkin.after_open_min": (0, 24 * 60), "checkin.retry_min": (5, 24 * 60),
    "bp.after_checkin_min": (0, 24 * 60), "bp.interval_min": (5, 24 * 60), "bp.max_checks": (1, 500),
    "waas.delay_min": (0, 7 * 24 * 60),
    "flown.after_dep_min": (0, 7 * 24 * 60), "flown.retry_min": (5, 24 * 60), "flown.max_checks": (1, 50),
}


def mode_code(run) -> str | None:
    """web page run dict -> 'manual' | 'auto-default' | 'auto-set' (None = pazhaya / theriyaadhu)."""
    if not run:
        return None
    if run.get("mode") == "manual":
        return "manual"
    return "auto-set" if run.get("times") else "auto-default"


def log(module: str, ref: str, action: str, detail: str = "", mode: str | None = None) -> None:
    if module != "settings":
        sync_bookings_soon()
    """One line in Settings -> Records. Never raises (automation keeps running if the DB is down).
    mode = 'manual' | 'auto-default' | 'auto-set' (Records-la Manual / Automatic badge)."""
    try:
        print(f"[auto:{module}] {ref} - {action}" + (f": {detail}" if detail else ""))
    except Exception:  # console encoding (eg: '—') -> log-ai nirutha koodaadhu
        pass
    try:
        run("INSERT INTO settings_records_activity (Module, Ref, Action, Detail, RunMode) VALUES (?, ?, ?, ?, ?)",
            (module, (ref or "")[:200], action[:60], (detail or "")[:1000], mode))
    except Exception as e:
        print(f"[automation] could not write record ({e})")


def when_text(when) -> str:
    """datetime -> '21 Nov 2026, 02:20 PM'"""
    return when.strftime("%d %b %Y, %I:%M %p") if when else ""


# ------------------------------------------------- Boarding pass PDF reading ----

_DATE_RE = re.compile(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{4})\b", re.I)
_TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_FLIGHT_RE = re.compile(r"\b(6E\s?\d{2,4})\b")
_ROUTE_RE = re.compile(r"\b([A-Z]{3})\s*\(T?\w*\)\s+([A-Z]{3})\s*\(")


def read_boarding_pass(path: str):
    """IndiGo boarding pass PDF -> {"departure": datetime, "flight": "6E 348", "sector": "AMD-MAA"} or None.
    Text looks like: 'Date ... 21 Nov 2026 ... Departure ... 14:20' and 'AMD (T1) MAA (T1)'."""
    try:
        from pypdf import PdfReader
        text = PdfReader(path).pages[0].extract_text() or ""
    except Exception as e:
        print(f"[automation] could not read {os.path.basename(path)} ({e})")
        return None
    d = _DATE_RE.search(text)
    dep = text.find("Departure")
    t = _TIME_RE.search(text, dep if dep >= 0 else 0)
    if not d or not t:
        return None
    try:
        when = dt.datetime.strptime(f"{d.group(1)} {d.group(2)[:3].title()} {d.group(3)} {t.group(1)}:{t.group(2)}",
                                    "%d %b %Y %H:%M")
    except ValueError:
        return None
    f, r = _FLIGHT_RE.search(text), _ROUTE_RE.search(text)
    return {"departure": when, "flight": f.group(1) if f else "",
            "sector": f"{r.group(1)}-{r.group(2)}" if r else ""}


# ------------------------------------------------- Per-upload Manual / Automatic ----
# Web page-la "Verify" -> Manual illa Automatic (Default Time / Set Time). Boarding Pass app save panna
# 'Success Download BP' Excel-kku idhu note aagum -> WhatsApp app adha padichu anuppum (illa anuppaadhu).
RUN_FILE = os.path.join(ROOT, "database", "run_modes.json")
_RUN_LOCK = threading.Lock()


def _read_runs() -> dict:
    import json
    try:
        with open(RUN_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def save_file_run(file_name: str, run: dict) -> None:
    """Success Download BP Excel file -> {'mode': 'manual'|'auto', 'times': {...} | None}."""
    import json
    if not run:
        return
    with _RUN_LOCK:
        data = _read_runs()
        data[file_name] = {"mode": run.get("mode"), "times": run.get("times"), "at": now_text(),
                           "company": run.get("company")}   # WhatsApp: indha Excel endha company-oda
        if run.get("gates"):   # Step Run toggles: WhatsApp toggle ON-na Run varaikkum anuppaadhu
            data[file_name].update(gates=list(run["gates"]), file_id=run.get("file_id"))
        if len(data) > 2000:  # pazhaya entries
            for k in sorted(data, key=lambda k: data[k].get("at", ""))[:len(data) - 2000]:
                data.pop(k, None)
        tmp = RUN_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, RUN_FILE)


def file_run(file_name: str):
    """save_file_run() panna value, illana None (pazhaya Excel -> Settings-padi)."""
    return _read_runs().get(file_name)


def run_num(values: dict, run, key: str, low: int = 0) -> int:
    """Set Time irundhaa adhu, illana Settings value."""
    times = (run or {}).get("times") or {}
    if key in times:
        try:
            return max(low, int(times[key]))
        except (TypeError, ValueError):
            pass
    return num(values, key, low)


def schedule_flown(pnr: str, last_name: str, passenger: str, sector: str, pdf_path: str, first_name: str = "",
                   run_opts: dict | None = None) -> None:
    """Boarding pass downloaded -> add it to the Flown auto-check queue (departure read from the PDF).
    run_opts = Automatic upload-oda times (Set Time) -> indha row-kku mattum; Forced = Settings-la off-aa irundhaalum odum.
    (Peyar 'run' illa - adhu database run() function-ai maraichudum.)"""
    info = read_boarding_pass(pdf_path)
    ref = f"{pnr} / {last_name}"
    times = (run_opts or {}).get("times") or {}
    if not info:
        log("flown", ref, "Not Scheduled", f"Departure time not found in {os.path.basename(pdf_path)}")
        return
    # Flown toggle ON (innum Run kudukkala): 'Waiting' - Flown page-la Run kuduthadhum 'Pending'
    wait = "flown" in ((run_opts or {}).get("gates") or []) and gate_pending((run_opts or {}).get("file_id"), "flown")
    try:
        added = run("""INSERT IGNORE INTO flown_automatic_checks (PNR, LastName, FirstName, PassengerName, Sector, Flight,
                                                      DepartureAt, PdfFile, AfterDepMin, RetryMin, MaxChecks, Forced, Status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (pnr, last_name, first_name or "", passenger, info["sector"] or sector or "", info["flight"],
                     info["departure"], os.path.basename(pdf_path),
                     times.get("flown.after_dep_min"), times.get("flown.retry_min"), times.get("flown.max_checks"),
                     1 if (run_opts or {}).get("mode") == "auto" else 0, "Waiting" if wait else "Pending"))
    except Exception as e:
        print(f"[automation] Flown schedule not saved ({e})")
        return
    if added == 1:
        values = settings()
        due = info["departure"] + dt.timedelta(minutes=run_num(values, run_opts, "flown.after_dep_min"))
        log("flown", ref, "Scheduled",
            f"{info['sector'] or sector} {info['flight']} departs {when_text(info['departure'])}; "
            f"Flown check at {when_text(due)}")


# ------------------------------------------------------------- Records page ----
# Ovvoru upload file -> passengers -> ovvoru step-oda status (Check-in / Boarding Pass / WaaS / Flown).
# Apps track() call pannum; Records page records() padikkum.

STAGES = {"checkin": "Checkin", "bp": "Bp", "waas": "Waas", "flown": "Flown"}


def _norm(text) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def register_upload(file_name: str, kind: str, batch: str, passengers: list, mode: str | None = None,
                    times: dict | None = None, company: str | None = None, file_id: int | None = None,
                    uploaded_at=None):
    """Upload aana file + passengers save. passengers = [(row_no, pnr, first, last, sector, phone), ...].
    mode = 'manual' | 'auto-default' | 'auto-set'; times = andha upload-kku use aagura times (snapshot).
    FileId return (DB illana None)."""
    import json
    try:
        setup()
        conn = connect()
        try:
            with conn.cursor() as cur:
                import company as _co
                # file_id / uploaded_at kuduthaa: missing aana record-a adhe ID-la thirumba create (recovery)
                cur.execute("INSERT INTO settings_records_files (FileId, FileName, Kind, CompanyId, PaxCount, BatchId, RunMode, "
                            "RunTimes, UploadedAt) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, NOW()))",
                            (file_id, file_name[:260], kind, (company or _co.ORG).upper()[:16], len(passengers), batch, mode,
                             json.dumps(times)[:1000] if times else None, uploaded_at))
                file_id = file_id or cur.lastrowid
                # passengers: (row_no, pnr, first, last, sector, phone[, email])
                if passengers:
                    cur.executemany("INSERT INTO settings_records_passengers (FileId, RowNo, PNR, FirstName, LastName, Sector, "
                                    "Phone, Email) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                                    [(file_id, x[0], (x[1] or "")[:10], (x[2] or "").upper()[:60],
                                      (x[3] or "").upper()[:60], (x[4] or "")[:20], (x[5] or "")[:20],
                                      ((x[6] if len(x) > 6 else "") or "")[:120] or None) for x in passengers])
            conn.commit()
        finally:
            conn.close()
        return file_id
    except Exception as e:
        print(f"[automation] upload not recorded ({e})")
        return None


def _track_sql(stage: str):
    col = STAGES[stage]
    return f"""INSERT INTO settings_records_status (PNR, FirstName, LastName, {col}Status, {col}Remark, {col}At)
               VALUES (?, ?, ?, ?, ?, NOW())
               ON DUPLICATE KEY UPDATE {col}Status = VALUES({col}Status), {col}Remark = VALUES({col}Remark),
                                       {col}At = NOW()"""


def _track_args(pnr, first, last, status, remark):
    pnr, first, last = pnr.strip().upper()[:10], (first or "").strip().upper()[:60], last.strip().upper()[:60]
    remark = (remark or "")[:1000]
    return (pnr, first, last, status, remark)


def track(pnr: str, first: str, last: str, stage: str, status: str, remark: str = "") -> None:
    """Oru passenger-oda oru step status (Records page). Never raises."""
    if stage not in STAGES or not pnr or not last:
        return
    try:
        run(_track_sql(stage), _track_args(pnr, first, last, status, remark))
    except Exception as e:
        print(f"[automation] status not saved ({e})")
    sync_bookings_soon()


# --------------------------------------------- Records: pazhaya files import ----
# Records feature varradhukku munnaadi upload aana files-um Records-la theriya: folders-la irukkura
# Excels + WhatsApp history + Flown results-la irundhu ore dhadava (portal start-la) import.

_STAMP_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})_(\d{2})-(\d{2})-(\d{2})_(AM|PM)", re.I)


def _file_time(path: str):
    m = _STAMP_RE.search(os.path.basename(path))
    if m:
        try:
            return dt.datetime.strptime(" ".join(m.groups()), "%d %m %Y %I %M %S %p")
        except ValueError:
            pass
    return dt.datetime.fromtimestamp(int(os.path.getmtime(path)))


def _excel_rows(path: str) -> list:
    """Excel -> [{header(lower): value}, ...] (row 1 = headers)."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(wb.active.iter_rows(values_only=True))
    finally:
        wb.close()
    if not rows:
        return []
    head = [str(h or "").strip().lower() for h in rows[0]]
    out = []
    for r in rows[1:]:
        d = {head[i]: ("" if v is None else str(v).strip()) for i, v in enumerate(r) if i < len(head)}
        if re.fullmatch(r"[A-Z0-9]{6}", (d.get("pnr") or "").upper()) and d.get("last name"):
            out.append(d)
    return out


def import_existing(bp_dir: str, waas_sent_dir: str = "", master_file: str = "") -> str:
    """Pazhaya (SQL Server kaalathu) files-ai Records-kku import panna use aachu. XAMPP MySQL-la pudhu
    database -> import onnum illa; 'records.imported' mattum podum (thirumba odaadhu)."""
    setup()
    run("INSERT IGNORE INTO settings_options (SettingKey, SettingValue, Description) VALUES ('records.imported', ?, ?)",
        (now_text(), "Records: started fresh in XAMPP MySQL"))
    return ""


# --------------------------------------------- Boarding pass: oru dhadava mattum ----

def bp_remember(pnr: str, passenger: str, sector_from: str, file_name: str) -> None:
    """Download aana boarding pass-ai note pannum (thirumba download aagaadhu). Never raises."""
    try:
        run("INSERT IGNORE INTO boardingpass_downloaded (PNR, PassengerName, SectorFrom, FileName) "
            "VALUES (?, ?, ?, ?)", (pnr.upper()[:10], (passenger or "")[:120], (sector_from or "").upper()[:5],
                                    file_name[:260]))
    except Exception as e:
        print(f"[automation] downloaded boarding pass not noted ({e})")


def bp_downloaded(pnr: str, sector_from: str = "") -> list:
    """Indha PNR-kku (sector from kuduthaa adhu mattum) munnaadi download aana boarding pass file names."""
    try:
        rows = run("SELECT FileName FROM boardingpass_downloaded WHERE PNR = ?"
                   + (" AND SectorFrom = ?" if sector_from else "") + " ORDER BY Id",
                   (pnr.upper(), sector_from.upper()) if sector_from else (pnr.upper(),), fetch=True)
        return [r["FileName"] for r in rows]
    except Exception:
        return []


FLOWN_MAP = {"FLOWN": "Flown", "UN-FLOWN": "UnFlown"}


def retry_flown(pnr: str, last_name: str, first_name: str = "", sector: str = "") -> str:
    """Flown page Retry (Stopped / Failed passenger): check again on the next automatic round (within a minute).
    Check row irundhaa -> Pending + tries 0 + now; illana (stop / earlier step failed) -> pudhu row, now."""
    q = run("SELECT Id FROM flown_automatic_checks WHERE UPPER(PNR) = UPPER(?) AND UPPER(LastName) = UPPER(?) "
            "ORDER BY Id DESC LIMIT 1", (pnr, last_name), fetch=True)
    if q:
        run("UPDATE flown_automatic_checks SET Status='Pending', Attempts=0, NextCheckAt=NOW(), Forced=1 WHERE Id=?",
            (q[0]["Id"],))
    else:
        run("""INSERT IGNORE INTO flown_automatic_checks (PNR, LastName, FirstName, PassengerName, Sector, Flight,
                                                     DepartureAt, NextCheckAt, Forced)
               VALUES (?, ?, ?, '', ?, '', NOW(), NOW(), 1)""", (pnr, last_name, first_name or "", sector or ""))
    log("flown", f"{pnr} / {last_name}", "Retry", "Flown check will run again within a minute (Retry pressed)")
    return "Retry started — checking again within a minute"


def legs_text(legs: list) -> str:
    """Sector-wise Flown result -> remark text "AMD-HYD: Flown · HYD-VTZ: Flown" (Records View-la sector-wise)."""
    return " · ".join(f"{l.get('sector')}: {l.get('label') or l.get('status')}" for l in legs or [] if l.get("sector"))


def parse_legs(remark: str) -> list:
    """legs_text-ai thirumba list-a: [{"sector": "AMD-HYD", "label": "Flown", "status": "Flown"}]."""
    out = []
    for part in (remark or "").split(" · "):
        m = re.match(r"\s*([A-Z]{3}-[A-Z]{3}):\s*(.+)$", part)
        if not m:
            return []
        word = m.group(2).strip()
        low = word.lower()
        out.append({"sector": m.group(1), "label": word,
                    "status": "UnFlown" if low.startswith(("no", "un")) else "Flown" if low == "flown" else "Pending"})
    return out


def track_flown(pnr: str, status: str, passengers: list, error: str = "", final: bool = True, legs: list | None = None) -> None:
    """Flown check result -> andha PNR-oda tracked passengers ellaarukkum (site per-passenger status irundhaa adhu)."""
    try:
        people = run("""SELECT FirstName, LastName FROM settings_records_passengers WHERE PNR = ?
                        UNION SELECT FirstName, LastName FROM settings_records_status WHERE PNR = ?""",
                     (pnr, pnr), fetch=True)
    except Exception as e:
        print(f"[automation] flown status not saved ({e})")
        return
    for p in people:
        first, last = p["FirstName"] or "", p["LastName"] or ""
        st = status
        for pax in passengers or []:
            name = _norm(pax.get("name"))
            if _norm(last) and _norm(last) in name and (not _norm(first) or _norm(first) in name):
                st = pax.get("status") or status
                break
        mine = []   # indha passenger-oda sector-wise result (AMD-HYD Flown, HYD-VTZ Flown)
        for pl in legs or []:
            name = _norm(pl.get("name"))
            words = set(str(pl.get("name") or "").upper().split())   # word order maaralaam (ARAVELLI munnaadi / pinnaadi)
            if (_norm(last) and _norm(last) in name and (not _norm(first) or _norm(first) in name)) or                     (last.strip() and all(w in words for w in f"{first} {last}".upper().split())):
                mine = pl.get("legs") or []
                break
        if st in ("FAILED", "ERROR"):
            shown, remark = ("Failed" if final else "Pending"), error or st
        elif st in FLOWN_MAP:
            shown, remark = FLOWN_MAP[st], legs_text(mine)
        else:
            shown, remark = "Pending", (f"IndiGo shows: {st}" if st else "")
        track(pnr, first, last, "flown", shown, remark)


def _pick(track_rows: list, first: str, last: str, col: str, pnr_level: bool = False):
    """Indha passenger-kku endha settings_records_status row: exact First + Last > Last mattum > (check-in) PNR level."""
    have = [t for t in track_rows if t.get(col + "Status")]
    same_last = [t for t in have if _norm(t["LastName"]) == _norm(last)]
    exact = [t for t in same_last if _norm(t["FirstName"]) == _norm(first)]
    loose = [t for t in same_last if not _norm(t["FirstName"]) or not _norm(first)]
    for group in (exact, loose, same_last if len(same_last) == 1 else [], have if pnr_level else []):
        if group:
            return max(group, key=lambda t: t.get(col + "At") or dt.datetime.min)
    return None


NOT_USED = "Not Processed"
STAGE_NAMES = {"checkin": "Web Checkin", "bp": "Boarding Pass", "waas": "WhatsApp Sender", "flown": "Flown"}


def _mark_not_used(st: dict, kind: str, run_mode: str) -> None:
    """Indha upload use pannaadha steps -> "Not Processed". Same rules as settings_records_report (automation.sql):
       page   - file later page-la upload aachu (e.g. Boarding Pass page -> Web Checkin use aagala)
       stop   - neenga Stop pannadhu
       manual - Manual upload andha page mattum odum (Web Checkin / Boarding Pass / WhatsApp: adutha steps eppovum Not Processed)
       after  - indha upload-la munnaadi step Not Processed / Failed -> chain nindhudhu; adutha steps Not Processed
                (vera upload / Flown page-la pannuna status edukkaadhu)
       munnaadi step innum Pending -> adutha steps-um Pending."""
    order = list(STAGES)
    k = order.index(kind) if kind in order else -1
    blocked = waiting = False
    for i, stage in enumerate(order):
        cur, name = st[stage], STAGE_NAMES[stage]
        why = None
        if i < k:
            why = f"{name} not processed (uploaded on the {STAGE_NAMES[kind]} page)"
        elif i > k >= 0 and run_mode == "manual" and kind in ("checkin", "bp", "waas"):
            why = f"{name} not processed (Manual upload runs {STAGE_NAMES[kind]} only)"
        # Stop pannadhu = Failed-aave irukkum (reason "Stopped By User", Records-la Failed click -> Retry)
        elif i > k and blocked:
            why = f"{name} not processed (an earlier step did not finish)"
        elif i > k and waiting:
            st[stage] = None   # munnaadi step innum odudhu -> Pending (keezha default)
        if why:
            stopped_at = cur["at"] if (cur and "Stopped By User" in why) else None   # Stop: andha neram
            st[stage] = {"status": NOT_USED, "remark": why, "at": stopped_at}
        if i >= k >= 0:   # indha upload-oda chain
            now = st[stage]["status"] if st[stage] else "Pending"
            if now in (NOT_USED, "Failed", "UnFlown"):
                blocked = True
            elif now not in ("Success", "Flown"):
                waiting = True


def _not_used_note(remark: str, name: str) -> str:
    """settings_records_report Remark-la irundhu "<name> not processed (...)" part."""
    for part in (remark or "").split(" | "):
        if part.startswith(name + " not processed"):
            return part
    return name + " not processed"


def records(limit: int = 200, company: str | None = None) -> list:
    """Records page: latest uploaded files; ovvoru passenger-kkum 4 step status + remark."""
    import json
    files = run("SELECT FileId, FileName, Kind, CompanyId, UploadedAt, PaxCount, RunMode, RunTimes, BatchId FROM settings_records_files "
                + ("WHERE CompanyId = ? " if company else "") + "ORDER BY FileId DESC LIMIT ?",
                ((company, int(limit)) if company else (int(limit),)), fetch=True)
    if not files:
        return []
    for f in files:
        try:
            f["RunTimes"] = json.loads(f.get("RunTimes") or "null") or {}
        except ValueError:
            f["RunTimes"] = {}
    low = files[-1]["FileId"]
    pax = run("SELECT * FROM settings_records_passengers WHERE FileId >= ? ORDER BY FileId, RowNo", (low,), fetch=True)
    tracks = run("""SELECT * FROM settings_records_status
                    WHERE PNR IN (SELECT DISTINCT PNR FROM settings_records_passengers WHERE FileId >= ?)""",
                 (low,), fetch=True)
    by_pnr: dict = {}
    for t in tracks:
        by_pnr.setdefault(t["PNR"], []).append(t)
    by_file: dict = {}
    for p in pax:
        by_file.setdefault(p["FileId"], []).append(p)
    wa_rows = _wa_rows(files)

    for f in files:
        people = []
        for p in by_file.get(f["FileId"], []):
            rows = by_pnr.get(p["PNR"], [])
            st = {}
            for stage, col in STAGES.items():
                # Check-in ore PNR-kku ore dhadava (group) -> PNR level-um paakkum
                use = rows
                if stage == "waas":   # WhatsApp: indha upload-kku munnaadi anuppunadhu indha file-oda status illa
                    use = [t for t in rows if not t.get("WaasAt") or t["WaasAt"] >= f["UploadedAt"]]
                t = _pick(use, p["FirstName"], p["LastName"], col, pnr_level=stage == "checkin")
                st[stage] = {"status": t[col + "Status"], "remark": t[col + "Remark"] or "",
                             "at": t[col + "At"]} if t else None
            if st.get("flown") and st["flown"]["status"] in ("Flown", "UnFlown"):
                st["flown"]["legs"] = parse_legs(st["flown"]["remark"])   # View-la sector-wise
            kind = f["Kind"]
            _mark_not_used(st, kind, f.get("RunMode") or "")
            none = {"status": "—", "remark": "", "at": None}
            if kind in ("waas", "flown"):
                # WhatsApp / Flown page-la upload panna file: munnaadi steps track aagi irundhaa mattum
                for stage in ("checkin", "bp"):
                    st[stage] = st[stage] or dict(none)
                if kind == "waas":
                    # WhatsApp Sender upload: andha upload-oda row status (PNR illaadha Single Upload-um)
                    w = wa_rows.get((f.get("BatchId"), p.get("RowNo")))
                    if w:
                        st["waas"] = w
                    st["waas"] = st["waas"] or {"status": "Pending", "remark": "WhatsApp not sent yet", "at": None}
                    sent = st["waas"]["status"] == "Success" or st["bp"]["status"] == "Success"
                    st["flown"] = st["flown"] or ({"status": "Pending", "remark": "Waiting for the flight to depart",
                                                   "at": None} if sent else dict(none))
                else:
                    st["waas"] = st["waas"] or dict(none)
                    st["flown"] = st["flown"] or {"status": "Pending", "remark": "Flown check not done yet", "at": None}
                people.append({**p, "st": st})
                continue
            ci = st["checkin"]
            if not ci:
                st["checkin"] = {"status": "Pending" if kind == "checkin" else "—",
                                 "remark": "Web check-in not done yet" if kind == "checkin" else "", "at": None}
            if not st["bp"]:
                ci_failed = bool(ci) and ci["status"] == "Failed"
                st["bp"] = {"status": "—" if ci_failed else "Pending",
                            "remark": "" if ci_failed else "Boarding pass not downloaded yet", "at": None}
            bp_ok = st["bp"]["status"] == "Success"
            for stage, wait in (("waas", "Boarding pass downloaded, WhatsApp not sent yet"),
                                ("flown", "Waiting for the flight to depart")):
                if not st[stage]:
                    st[stage] = {"status": "Pending" if bp_ok else "—", "remark": wait if bp_ok else "", "at": None}
            people.append({**p, "st": st})
        f["passengers"] = people
        f["summary"] = {stage: _summary([_effective(x["st"], stage) for x in people], stage) for stage in STAGES}
    return files


def _wa_rows(files: list) -> dict:
    """WhatsApp Sender uploads (BatchId 'wa<id>') -> {(BatchId, RowNo): waas status} from whatsappsender_excel_rows
    + history (sent time / phone). Never raises."""
    ids = {}
    for f in files:
        b = str(f.get("BatchId") or "")
        if f.get("Kind") == "waas" and b.startswith("wa") and b[2:].isdigit():
            ids[int(b[2:])] = f
    if not ids:
        return {}
    out = {}
    try:
        marks = ",".join("?" * len(ids))
        rows = run(f"SELECT BatchId, RowNo, PdfFileName, PhoneNumber, Status FROM whatsappsender_excel_rows "
                   f"WHERE BatchId IN ({marks})", tuple(ids), fetch=True) or []
        for r in rows:
            f = ids.get(r["BatchId"])
            state = {"Sent": "Success", "Failed": "Failed"}.get(r.get("Status") or "")
            if not f or not state:
                continue
            pdf = r.get("PdfFileName") or ""
            h = run("SELECT PhoneNumber, SentDate FROM whatsappsender_history WHERE PdfFileName = ? AND Status = ? "
                    "AND SentDate >= ? ORDER BY SentDate LIMIT 1",
                    (pdf, "Success" if state == "Success" else "Failed", f["UploadedAt"]), fetch=True)
            h = h[0] if h else {}
            to = h.get("PhoneNumber") or r.get("PhoneNumber") or ""
            remark = (f"Sent to {to}: {pdf}" if state == "Success"
                      else f"Send failed ({pdf}). See the WhatsApp Sender page for the reason.")
            out[(f"wa{r['BatchId']}", r["RowNo"])] = {"status": state, "remark": remark, "at": h.get("SentDate")}
    except Exception as e:  # noqa: BLE001
        print(f"[automation] WhatsApp rows not read ({e})")
    return out


def _effective(st: dict, stage: str) -> str:
    """File-level count-kku: munnaadi step innum Pending-na indha step-um Pending (mudiyala), '—' illa."""
    value = st[stage]["status"]
    order = list(STAGES)
    if value == "—" and any(st[s]["status"] == "Pending" for s in order[:order.index(stage)]):
        return "Pending"
    return value


def _summary(values: list, stage: str) -> dict:
    """File-level status: Failed irundhaa Failed, Pending irundhaa Pending, illana Success (Flown: Flown / UnFlown)."""
    counts: dict = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    if not [v for v in values if v not in ("—", NOT_USED)]:
        status = NOT_USED if counts.get(NOT_USED) else "—"   # Boarding Pass upload: Web Checkin "Not Processed"
    elif counts.get("Failed"):
        status = "Failed"
    elif counts.get("Pending"):
        status = "Pending"
    elif stage == "flown":
        status = "Flown" if not counts.get("UnFlown") else "UnFlown" if not counts.get("Flown") else "Mixed"
    else:
        status = "Success"
    return {"status": status, "counts": counts, "total": len(values)}


# ------------------------------------------- WhatsApp / Flown: Automatic view ----
# Web Checkin / Boarding Pass-la Automatic-aa upload panna passengers -> WhatsApp & Flown "Automatic" page.
# Oru Web Checkin / Boarding Pass upload Automatic-aa irundhaale WhatsApp & Flown-la Manual unavailable (lock).
AUTO_PENDING_HOURS = 48   # idhukku mela pazhaya Pending -> stuck-aa irukkalaam, lock pannaadhu


def auto_locked() -> bool:
    """Manual lock OFF: Automatic odinaalum / mudinjaalum Manual & Automatic rendum eppovume available."""
    return False


def _auto_locked_old() -> bool:
    """(Pazhaya rule - use aagala) Ethavadhu oru upload Automatic-aa irundhaa Manual lock."""
    try:
        return bool(run("SELECT 1 AS x FROM settings_records_files WHERE RunMode LIKE 'auto%%' "
                        "AND Kind IN ('checkin', 'bp') LIMIT 1", fetch=True))
    except Exception:
        return False


def _auto_passengers(company: str | None = None, stage: str | None = None):
    """Automatic uploads-oda passengers + 4 step status (settings_records_report view). company -> that company only.
    stage ('waas' / 'flown'): "Save for later" (held) file-la andha page-la Run kuduthirundhaa adhoda passengers-um."""
    held = (" OR (f.RunMode = 'held' AND f.RunTimes LIKE '%%\"" + stage + "\"%%')") if stage in HELD_STAGES else ""
    return run("""SELECT r.*, f.RunMode, f.Kind, f.UploadedAt, f.RunTimes
                  FROM settings_records_report r JOIN settings_records_files f ON f.FileId = r.`File ID`
                  WHERE (f.RunMode LIKE 'auto%%'""" + held + """) AND f.Kind IN ('checkin', 'bp')"""
               + (" AND f.CompanyId = ?" if company else "")
               + """ ORDER BY f.UploadedAt DESC, r.`S.No` DESC LIMIT 500""", ((company,) if company else ()), fetch=True)


# ---- "Save for later" (held) files: toggle ON-la upload -> RunMode 'held' (eppovume). Ovvoru page-um (Web Checkin /
# Boarding Pass / WhatsApp / Flown) thanakku "Run" kudutha mattum thannoda step-ai odum. RunTimes JSON:
#   {"ran": {"checkin": "2026-12-11 14:51:00", ...}, "bp_excels": ["<Success Download BP Excel>", ...]}
HELD_STAGES = ("checkin", "bp", "waas", "flown")


def held_state(file_id) -> dict | None:
    """Held file -> {FileId, FileName, Kind, CompanyId, RunTimes, state: {ran, bp_excels}}; held illana None."""
    import json
    try:
        got = run("SELECT FileId, FileName, Kind, CompanyId, RunMode, RunTimes, UploadedAt FROM settings_records_files "
                  "WHERE FileId = ?", (int(file_id),), fetch=True)
    except (TypeError, ValueError):
        return None
    if not got or got[0].get("RunMode") != "held":
        return None
    f = got[0]
    try:
        st = json.loads(f.get("RunTimes") or "null") or {}
    except ValueError:
        st = {}
    if not isinstance(st, dict):
        st = {}
    st["ran"] = st.get("ran") if isinstance(st.get("ran"), dict) else {}
    st["bp_excels"] = st.get("bp_excels") if isinstance(st.get("bp_excels"), list) else []
    return {**f, "state": st}


def _held_change(file_id, change) -> tuple:
    """RunTimes JSON-ai safe-aa maathum (rendu app ore neram maathinaalum onnu thaan jeyikkum). -> (held, error)."""
    import json
    for _ in range(6):
        h = held_state(file_id)
        if not h:
            return None, "This file is not saved for later any more."
        err = change(h["state"])
        if err:
            return None, err
        old = h.get("RunTimes")
        n = run("UPDATE settings_records_files SET RunTimes = ? WHERE FileId = ? AND "
                + ("RunTimes IS NULL" if old is None else "RunTimes = ?"),
                (json.dumps(h["state"])[:1000], int(file_id)) + (() if old is None else (old,)))
        if n == 1:
            return h, ""
        threading.Event().wait(0.05)
    return None, "The file is busy. Please try again."


def held_claim(file_id, stage: str, company: str | None = None) -> tuple:
    """Indha page Run: andha stage innum odalana 'ran' mark pannum (rendu click -> oru dhadava mattum). -> (held, error)."""
    h = held_state(file_id)
    if not h:
        return None, "This file is not saved for later any more."
    if company and (h.get("CompanyId") or "").upper() != company.upper():
        return None, "This file belongs to another company."

    def change(st):
        if stage in st["ran"]:
            return f"{STAGE_NAMES.get(stage, stage)} was already run for this file ({st['ran'][stage]})."
        st["ran"][stage] = now_text()
        return ""
    return _held_change(file_id, change)


def held_unclaim(file_id, stage: str) -> None:
    """Run start aagala (Excel error ...) -> thirumba 'not run'."""
    _held_change(file_id, lambda st: st["ran"].pop(stage, None) and "")


def held_add_excel(file_id, excel_name: str) -> None:
    """Held file-oda Boarding Pass Run -> Success Download BP Excel name (WhatsApp Run idhai anuppum)."""
    def change(st):
        if excel_name not in st["bp_excels"]:
            st["bp_excels"].append(excel_name)
        return ""
    _held_change(file_id, change)


def held_files(company: str | None = None, stage: str | None = None) -> list:
    """"Save for later" files (RunMode 'held') - "All files"-la vera colour-la; stage kuduthaa andha page-la innum
    Run kudukkaadha files mattum (Run kuduthadhum adhu normal file maadhiri results kaattum)."""
    import json
    try:
        got = run("SELECT FileId, FileName, Kind, UploadedAt, PaxCount, RunTimes FROM settings_records_files "
                  "WHERE RunMode = 'held'" + (" AND CompanyId = ?" if company else "") + " ORDER BY FileId DESC LIMIT 100",
                  ((company,) if company else ()), fetch=True) or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for x in got:
        try:
            ran = (json.loads(x.get("RunTimes") or "null") or {}).get("ran") or {}
        except (ValueError, AttributeError):
            ran = {}
        if stage and stage in ran:
            continue
        out.append({"id": x["FileId"], "name": x.get("FileName") or "", "kind": x["Kind"], "count": x.get("PaxCount") or 0,
                    "ran": sorted(ran),
                    "at": x["UploadedAt"].strftime("%Y-%m-%dT%H:%M:%S") if hasattr(x.get("UploadedAt"), "strftime") else ""})
    return out


def held_flown(file_id) -> int:
    """Flown page Run (held file): indha file passengers ellaarukkum Flown check ippove (adutha automatic round-la)."""
    pax = run("SELECT DISTINCT PNR, FirstName, LastName, Sector FROM settings_records_passengers "
              "WHERE FileId = ? AND PNR <> '' AND LastName <> ''", (int(file_id),), fetch=True) or []
    for p in pax:
        q = run("SELECT Id FROM flown_automatic_checks WHERE UPPER(PNR) = UPPER(?) AND UPPER(LastName) = UPPER(?) "
                "ORDER BY Id DESC LIMIT 1", (p["PNR"], p["LastName"]), fetch=True)
        if q:
            run("UPDATE flown_automatic_checks SET Status='Pending', Attempts=0, NextCheckAt=NOW(), Forced=1 WHERE Id=?",
                (q[0]["Id"],))
        else:
            run("""INSERT IGNORE INTO flown_automatic_checks (PNR, LastName, FirstName, PassengerName, Sector, Flight,
                                                         DepartureAt, NextCheckAt, Forced)
                   VALUES (?, ?, ?, '', ?, '', NOW(), NOW(), 1)""",
                (p["PNR"], p["LastName"], p.get("FirstName") or "", p.get("Sector") or ""))
    return len(pax)


# ---- Step Run toggles (TESEPR ID, All Process -> Set Time): ovvoru step row-la toggle. ON aana step thaanaa odaadhu -
# andha page-oda "All files"-la file choose panni Run kudutha dhaan odum; apram adutha steps set panna times-padi line-aa.
# File RunMode 'auto-set' dhaan; RunTimes JSON-la times + "_gates": ["bp", ...] + "_ran": {"bp": "<time>", ...}.
STAGE_ORDER = ("checkin", "bp", "waas", "flown")


def gate_state(file_id) -> dict | None:
    """Toggle ON steps irukkura file -> {FileId, FileName, Kind, CompanyId, gates, ran, times}; illana None."""
    import json
    try:
        got = run("SELECT FileId, FileName, Kind, CompanyId, RunMode, RunTimes FROM settings_records_files WHERE FileId = ?",
                  (int(file_id),), fetch=True)
    except (TypeError, ValueError):
        return None
    if not got or not str(got[0].get("RunMode") or "").startswith("auto"):
        return None
    try:
        t = json.loads(got[0].get("RunTimes") or "null") or {}
    except ValueError:
        t = {}
    gates = t.get("_gates") if isinstance(t, dict) else None
    if not isinstance(gates, list) or not gates:
        return None
    ran = t.get("_ran") if isinstance(t.get("_ran"), dict) else {}
    return {**got[0], "gates": [g for g in gates if g in STAGE_ORDER], "ran": ran,
            "times": {k: v for k, v in t.items() if not k.startswith("_")}}


def gate_pending(file_id, stage: str) -> bool:
    """Indha file-la indha step toggle ON, innum Run kudukkala -> True (thaanaa odaadhu)."""
    if not file_id:
        return False
    g = gate_state(file_id)
    return bool(g) and stage in g["gates"] and stage not in g["ran"]


def gate_order_error(g: dict, stage: str) -> str:
    """Munnaadi step (toggle ON) innum Run pannalana English message; illana ""."""
    steps = STAGE_ORDER[STAGE_ORDER.index(g.get("Kind") or "checkin"):] if (g.get("Kind") or "checkin") in STAGE_ORDER else STAGE_ORDER
    for s in steps:
        if s == stage:
            break
        if s in g["gates"] and s not in g["ran"]:
            return (f"{STAGE_NAMES[s]} has not been run for this file yet. Open {STAGE_NAMES[s]}, choose this file "
                    f"in All files and press Run first.")
    return ""


def gate_claim(file_id, stage: str, company: str | None = None) -> tuple:
    """Page Run (toggle ON step): order check + 'ran' mark (rendu click -> oru dhadava mattum). -> (gate, error)."""
    import json
    for _ in range(6):
        g = gate_state(file_id)
        if not g or stage not in g["gates"]:
            return None, f"This file is not waiting for a {STAGE_NAMES.get(stage, stage)} Run."
        if company and (g.get("CompanyId") or "").upper() != company.upper():
            return None, "This file belongs to another company."
        if stage in g["ran"]:
            return None, f"{STAGE_NAMES.get(stage, stage)} was already run for this file ({g['ran'][stage]})."
        err = gate_order_error(g, stage)
        if err:
            return None, err
        old = g.get("RunTimes")
        new = json.loads(old)
        new.setdefault("_ran", {})[stage] = now_text()
        n = run("UPDATE settings_records_files SET RunTimes = ? WHERE FileId = ? AND RunTimes = ?",
                (json.dumps(new)[:1000], int(file_id), old))
        if n == 1:
            return g, ""
        threading.Event().wait(0.05)
    return None, "The file is busy. Please try again."


def gate_unclaim(file_id, stage: str) -> None:
    """Run start aagala -> thirumba 'not run' (toggle ON maadhiri)."""
    import json
    for _ in range(6):
        g = gate_state(file_id)
        if not g or stage not in g["ran"]:
            return
        old = g["RunTimes"]
        new = json.loads(old)
        new.get("_ran", {}).pop(stage, None)
        if run("UPDATE settings_records_files SET RunTimes = ? WHERE FileId = ? AND RunTimes = ?",
               (json.dumps(new)[:1000], int(file_id), old)) == 1:
            return
        threading.Event().wait(0.05)


def gate_files(company: str | None = None, stage: str | None = None) -> list:
    """Toggle ON step innum Run aagaadha files (All files-la amber colour + Run) - held_files() maadhiri format."""
    import json
    try:
        got = run("SELECT FileId, FileName, Kind, UploadedAt, PaxCount, RunTimes FROM settings_records_files "
                  "WHERE RunMode LIKE 'auto%%' AND RunTimes LIKE '%%\"_gates\"%%'"
                  + (" AND CompanyId = ?" if company else "") + " ORDER BY FileId DESC LIMIT 100",
                  ((company,) if company else ()), fetch=True) or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for x in got:
        try:
            t = json.loads(x.get("RunTimes") or "null") or {}
        except ValueError:
            continue
        gates, ran = t.get("_gates") or [], t.get("_ran") or {}
        if stage and (stage not in gates or stage in ran):
            continue
        out.append({"id": x["FileId"], "name": x.get("FileName") or "", "kind": x["Kind"], "count": x.get("PaxCount") or 0,
                    "ran": sorted(ran), "gate": True,
                    "at": x["UploadedAt"].strftime("%Y-%m-%dT%H:%M:%S") if hasattr(x.get("UploadedAt"), "strftime") else ""})
    return out


def gate_excels(file_id) -> list:
    """Indha file-oda Success Download BP Excel names (run_modes.json-la file_id note)."""
    return [n for n, v in _read_runs().items() if str((v or {}).get("file_id") or "") == str(file_id)]


def gate_flown_release(file_id) -> int:
    """Flown Run (toggle ON): 'Waiting' Flown checks -> 'Pending' (departure + set minutes-la check; mudinjirundhaa udane)."""
    pax = run("SELECT DISTINCT PNR, LastName FROM settings_records_passengers WHERE FileId = ? AND PNR <> '' AND LastName <> ''",
              (int(file_id),), fetch=True) or []
    n = 0
    for p in pax:
        n += run("UPDATE flown_automatic_checks SET Status = 'Pending' WHERE Status = 'Waiting' "
                 "AND UPPER(PNR) = UPPER(?) AND UPPER(LastName) = UPPER(?)", (p["PNR"], p["LastName"])) or 0
    return n


def auto_whatsapp_view(company: str | None = None) -> dict:
    """WhatsApp Automatic page: rows + counts + lock (pending sends irundhaa Manual unavailable)."""
    now = dt.datetime.now()
    rows, counts, pending_recent = [], {"total": 0, "success": 0, "pending": 0, "failed": 0}, 0
    sent_pdf = {}   # (PNR, LAST NAME) -> boarding pass PDF that was sent on WhatsApp (latest)
    try:
        for h in run("SELECT SPNR, LastName, PdfFileName FROM whatsappsender_history "
                     "WHERE Status = 'Success' AND PdfFileName <> '' ORDER BY SentDate", fetch=True):
            sent_pdf[((h["SPNR"] or "").upper(), (h["LastName"] or "").upper())] = h["PdfFileName"]
    except Exception:
        pass
    import json
    s = settings()
    bp_at = {}   # (PNR, LAST NAME) -> boarding pass download time (latest)
    try:
        for t in run("SELECT PNR, LastName, BpAt FROM settings_records_status WHERE BpStatus = 'Success' AND BpAt IS NOT NULL "
                     "ORDER BY BpAt", fetch=True):
            bp_at[((t["PNR"] or "").upper(), (t["LastName"] or "").upper())] = t["BpAt"]
    except Exception:
        pass
    for r in _auto_passengers(company, "waas"):
        ci, bp, wa = r["Checkin Status"], r["Boarding Pass Download Status"], r["Waas Status"]
        send_at = None
        if wa == "Success":
            state, note = "success", "WhatsApp sent"
        elif wa == "Failed":
            state, note = "failed", r["Remark"] or "WhatsApp send failed"
        elif wa == NOT_USED:   # Stop pannadhu / Manual -> WhatsApp use aagala
            state, note = "stopped", _not_used_note(r["Remark"], "WhatsApp Sender")
        elif ci == "Failed" or bp == "Failed":
            state, note = "stopped", "Not sent — " + ("check-in failed" if ci == "Failed" else "boarding pass not downloaded")
        else:
            state = "pending"
            note = ("Waiting for check-in" if r["Kind"] == "checkin" and ci != "Success" else
                    "Waiting for boarding pass" if bp != "Success" else "Sending soon (after the set minutes)")
            got = bp_at.get(((r["PNR"] or "").upper(), (r["Last Name"] or "").upper()))
            if bp == "Success" and got:
                try:
                    times = json.loads(r.get("RunTimes") or "null") or {}
                except ValueError:
                    times = {}
                run_opts = {"times": times} if r.get("RunMode") == "auto-set" else None
                delay = run_num(s, run_opts, "waas.delay_min")
                send_at = got + dt.timedelta(minutes=delay, seconds=5 if not delay else 0)
                note = f"WhatsApp at {send_at:%I:%M:%S %p}"
                if "waas" in (times.get("_gates") or []) and "waas" not in (times.get("_ran") or {}):
                    send_at, note = None, "Waiting for Run — choose this file in All files and press Run"
            if (now - r["UploadedAt"]).total_seconds() < AUTO_PENDING_HOURS * 3600:
                pending_recent += 1
        counts["total"] += 1
        counts[{"success": "success", "failed": "failed", "stopped": "failed"}.get(state, "pending")] += 1
        rows.append({"pnr": r["PNR"], "first_name": r["First Name"], "last_name": r["Last Name"],
                     "phone": r["Phone Number"], "file": r["File Name"], "file_id": r["File ID"],
                     "file_at": r["UploadedAt"].strftime("%Y-%m-%dT%H:%M:%S") if hasattr(r.get("UploadedAt"), "strftime") else "",
                     "uploaded": f"{r['Date']} {r['Time']}", "mode": MODE_NAMES.get(r["RunMode"], ""),
                     "state": state, "note": note,
                     "send_at": send_at.timestamp() if send_at else None, "now": now.timestamp(),
                     "pdf": sent_pdf.get(((r["PNR"] or "").upper(), (r["Last Name"] or "").upper()), "")
                     if state == "success" else ""})
    return {"rows": rows, "counts": counts, "locked": auto_locked(), "pending": pending_recent,
            "held_files": held_files(company, "waas") + gate_files(company, "waas")}


def auto_flown_view(company: str | None = None) -> dict:
    """Flown Automatic page: one row per uploaded passenger (like Web Checkin) + when the Flown check runs."""
    now = dt.datetime.now()
    s = settings()
    when = lambda t: t.strftime("%d %b %Y, %I:%M %p") if t else ""
    checks = run("SELECT c.* FROM flown_automatic_checks c"
                 + (" WHERE EXISTS (SELECT 1 FROM settings_records_passengers p JOIN settings_records_files f "
                    "ON f.FileId = p.FileId WHERE p.PNR = c.PNR AND f.CompanyId = ?)" if company else "")   # one company
                 + " ORDER BY c.Id DESC LIMIT 1000", ((company,) if company else ()), fetch=True)
    latest = {}
    for q in checks:
        latest.setdefault(((q["PNR"] or "").upper(), (q["LastName"] or "").upper()), q)

    def from_check(q):
        legs = []
        if q["Status"] == "Done":
            res = (q["Result"] or "").upper()
            state = "success" if res == "FLOWN" else "failed"
            for part in (q.get("ResultDetail") or "").split(" · "):
                m = re.match(r"\s*([A-Z]{3}-[A-Z]{3}):\s*(.+)$", part)
                if m:
                    word = m.group(2).strip()
                    legs.append({"sector": m.group(1), "label": word,
                                 "status": "UN-FLOWN" if word.lower().startswith(("no", "un")) else
                                           "FLOWN" if word.lower() == "flown" else "NOT FLOWN YET"})
            label = "Flown" if res == "FLOWN" else "Un-Flown" if res == "UN-FLOWN" else (res.title() or "Checked")
            check = ("Checked", when(q["CheckedAt"]))
            note = f"Checked {q['Attempts']} time{'s' if (q['Attempts'] or 0) != 1 else ''}" if q["Attempts"] else ""
        elif q["Status"] == "Failed":
            state, label = "failed", "Failed"
            check = ("Last try", when(q["CheckedAt"]))
            note = q["ResultDetail"] or "Check failed"
        elif q["Status"] == "Waiting":   # Flown toggle ON: Run kudukkala
            state, label = "pending", "Waiting for Run"
            check = ("Check at", "")
            note = "Choose this file in All files and press Run"
        else:
            due = q["NextCheckAt"] or q["DepartureAt"] + dt.timedelta(
                minutes=q["AfterDepMin"] if q["AfterDepMin"] is not None else num(s, "flown.after_dep_min"))
            state, label = "pending", "Pending"
            check = ("Check at", when(due))
            tries = q["MaxChecks"] if q["MaxChecks"] is not None else num(s, "flown.max_checks")
            note = (f"Try {q['Attempts'] + 1} of {tries} — last try {when(q['CheckedAt'])}" if q["Attempts"]
                    else "Waiting for the check time")
        return {"passenger": q["PassengerName"] or "", "sector": q["Sector"] or "", "flight": q["Flight"] or "",
                "departs": when(q["DepartureAt"]), "check_label": check[0], "check_time": check[1],
                "state": state, "label": label, "note": note, "legs": legs, "result": (q["Result"] or "").upper()}

    rows, counts, pending, used = [], {"total": 0, "success": 0, "pending": 0, "failed": 0}, 0, set()
    for r in _auto_passengers(company, "flown"):
        key = ((r["PNR"] or "").upper(), (r["Last Name"] or "").upper())
        base = {"pnr": r["PNR"], "first_name": r["First Name"] or "", "last_name": r["Last Name"] or "",
                "phone": r["Phone Number"] or "", "file": r["File Name"] or "", "uploaded": f"{r['Date']} {r['Time']}",
                "file_id": r["File ID"],   # Flown Automatic page: "All files" picker
                "file_at": r["UploadedAt"].strftime("%Y-%m-%dT%H:%M:%S") if hasattr(r.get("UploadedAt"), "strftime") else ""}
        q = latest.get(key)
        if q:
            used.add(q["Id"])
            row = {**base, **from_check(q)}
        elif NOT_USED in (r["Flown Status"], r["Boarding Pass Download Status"]):   # Stop pannadhu -> Flown check odaadhu
            row = {**base, "passenger": "", "sector": "", "flight": "", "departs": "", "check_label": "", "check_time": "",
                   "state": "stopped", "label": "Not processed", "legs": [], "result": "",
                   "note": _not_used_note(r["Remark"], "Flown") if r["Flown Status"] == NOT_USED
                           else "Flown not processed (an earlier step was stopped)"}
        elif r["Checkin Status"] == "Failed" or r["Boarding Pass Download Status"] == "Failed":
            row = {**base, "passenger": "", "sector": "", "flight": "", "departs": "", "check_label": "", "check_time": "",
                   "state": "stopped", "label": "Not checked", "legs": [], "result": "",
                   "note": "Check-in failed" if r["Checkin Status"] == "Failed" else "Boarding pass not downloaded"}
        else:
            row = {**base, "passenger": "", "sector": "", "flight": "", "departs": "", "check_label": "Check at",
                   "check_time": "", "state": "pending", "label": "Pending", "legs": [], "result": "",
                   "note": "Waiting for the boarding pass — the check time is set after it downloads"}
        if row["state"] == "pending" and (now - r["UploadedAt"]).total_seconds() < AUTO_PENDING_HOURS * 3600:
            pending += 1
        rows.append(row)
    for q in checks:   # checks with no automatic upload row (older data)
        if q["Id"] not in used and ((q["PNR"] or "").upper(), (q["LastName"] or "").upper()) not in \
                {((x["pnr"] or "").upper(), (x["last_name"] or "").upper()) for x in rows}:
            rows.append({"pnr": q["PNR"], "first_name": q.get("FirstName") or "", "last_name": q["LastName"] or "",
                         "phone": "", "file": "", "uploaded": "", **from_check(q)})
    for row in rows:
        counts["total"] += 1
        counts[{"success": "success", "pending": "pending"}.get(row["state"], "failed")] += 1
    return {"rows": rows, "counts": counts, "locked": auto_locked(), "pending": pending,
            "held_files": held_files(company, "flown") + gate_files(company, "flown")}


# ------------------------------------------------------------------ bookings table ----
# aeropass.bookings = same format as the old project's test2.bookings: one row per uploaded passenger,
# every step's status / tries / last time / success time / log. Filled from Records data after every change.

_BOOK_TIMER = {"t": None}
_BOOK_LOCK = threading.Lock()
_STEP_WORD = {"Success": "Completed", "Flown": "Completed", "UnFlown": "Un-Flown", "Failed": "Failed",
              "Pending": "Pending", "Mixed": "Pending", "—": ""}


def sync_bookings_soon(delay: float = 3.0) -> None:
    """Many changes come together -> one sync a few seconds later (never blocks, never raises)."""
    try:
        if _BOOK_TIMER["t"] is not None:
            _BOOK_TIMER["t"].cancel()
        t = threading.Timer(delay, _sync_bookings_safe)
        t.daemon = True
        _BOOK_TIMER["t"] = t
        t.start()
    except Exception:
        pass


def _sync_bookings_safe() -> None:
    try:
        sync_bookings()
    except Exception as e:
        print(f"[automation] bookings table not updated ({e})")


def sync_bookings() -> int:
    """Rebuild every row of `bookings` from Records (files, passengers, statuses, activity, Flown checks)."""
    import json
    with _BOOK_LOCK:
        files = records(limit=100000)
        checks = {}
        for q in run("SELECT * FROM flown_automatic_checks ORDER BY Id", fetch=True):
            checks[((q["PNR"] or "").upper(), (q["LastName"] or "").upper())] = q
        acts = run("SELECT Module, Ref, Action, LoggedAt FROM settings_records_activity "
                   "WHERE Module IN ('checkin', 'bp', 'flown') AND Action <> 'Scheduled'", fetch=True)
        try:
            from app import SAVE_DIR as bp_dir          # Boarding pass folder (Google Drive)
        except Exception:
            bp_dir = ""
        when = lambda t: t.strftime("%d-%m-%Y %H:%M") if t else None
        rows = []
        for f in files:
            for p in f["passengers"]:
                key = ((p["PNR"] or "").upper(), (p["LastName"] or "").upper())
                ref = f"{p['PNR']} / {p['LastName']}".upper()
                q = checks.get(key)
                st, out = p["st"], {}
                for stage in ("checkin", "bp", "waas", "flown"):
                    x = st[stage]
                    word = _STEP_WORD.get(x["status"], x["status"] or "")
                    at = x.get("at")
                    tries = sum(1 for a in acts if a["Module"] == stage and (a["Ref"] or "").upper() == ref
                                and a["LoggedAt"] >= f["UploadedAt"])
                    if stage == "flown" and q:
                        tries = q["Attempts"] or 0
                        at = q["CheckedAt"] or at
                    if word in ("Completed", "Failed", "Un-Flown"):
                        tries = max(tries, 1)
                    out[stage] = {"status": word, "count": tries, "loop": when(at), "last": at,
                                  "ok": at if word == "Completed" else None,
                                  "log": (f"{x['status'] if x['status'] != 'UnFlown' else 'Un-Flown'} — {x['remark']}"
                                          if x.get("remark") else (x["status"] if x["status"] not in ("—", None) else None))}
                pdf = ""
                for stage in ("bp", "waas"):
                    m = re.search(r"([^:]+\.pdf)", st[stage].get("remark") or "", re.I)
                    if m:
                        pdf = m.group(1).strip()
                        break
                if not pdf and q:
                    pdf = q["PdfFile"] or ""
                path = os.path.join(bp_dir, pdf) if pdf and bp_dir else ""
                words = [out[s_]["status"] for s_ in out]
                if any(w in ("Failed", "Un-Flown") for w in words):
                    final = "Failed"
                elif out["flown"]["status"] == "Completed":
                    final = "Success"
                else:
                    final = "Pending"
                times = [out[s_]["last"] for s_ in out if out[s_]["last"]]
                rows.append((
                    p["Id"], p["RowNo"] or 0, f["FileId"], f["FileName"][:255], f.get("CompanyId") or "", f["UploadedAt"],
                    f"{p['FirstName'] or ''} {p['LastName'] or ''}".strip()[:150], p["PNR"] or "", p["LastName"] or "",
                    (p.get("Phone") or "")[:20], (p.get("Email") or "")[:150], (p.get("Sector") or "")[:20],
                    q["DepartureAt"] if q else None, pdf or None,
                    out["checkin"]["loop"], out["checkin"]["count"], out["checkin"]["status"], out["checkin"]["ok"],
                    out["bp"]["loop"], out["bp"]["count"], out["bp"]["status"], out["bp"]["ok"],
                    out["waas"]["count"], out["waas"]["loop"], out["waas"]["status"], out["waas"]["ok"],
                    out["flown"]["loop"], out["flown"]["count"], out["flown"]["status"], out["flown"]["ok"],
                    final, max(times) if final != "Pending" and times else None,
                    out["checkin"]["last"], out["bp"]["last"], out["flown"]["last"], out["waas"]["last"],
                    out["checkin"]["log"], out["bp"]["log"], out["flown"]["log"], out["waas"]["log"],
                    json.dumps([path]) if path and os.path.isfile(path) else None,
                ))
        cols = ("passenger_id, file_sno, file_id, file_name, company_id, uploaded_at, name, pnr, last_name, mobile, email, sector, "
                "departure_time, bp_file_name, checkin_loop_time, checkin_loop_count, checkin_status, checkin_success_time, "
                "bp_loop_time, bp_loop_count, bp_status, bp_success_time, waas_loop_count, waas_loop_time, waas_status, "
                "waas_success_time, flown_loop_time, flown_loop_count, flown_status, flown_success_time, final_status, "
                "final_time, checkin_last_at, bp_last_at, flown_last_at, waas_last_at, checkin_log, bp_log, flown_log, "
                "waas_log, bp_file_paths")
        names = [c.strip() for c in cols.split(",")]
        sql = (f"INSERT INTO bookings ({cols}) VALUES ({', '.join(['?'] * len(names))}) ON DUPLICATE KEY UPDATE "
               + ", ".join(f"{c} = VALUES({c})" for c in names[1:]))
        # One connection, 500 rows per batch. (Before: one new MySQL connection per row - thousands at start-up
        # used up Windows' free ports, so login and every page hung with WinError 10048.)
        import dbconn
        import pymysql
        setup()
        conn = connect()
        try:
            with conn.cursor() as cur:
                q = dbconn._sql(sql)
                for i in range(0, len(rows), 500):
                    cur.executemany(q, rows[i:i + 500])
            conn.commit()
        except pymysql.MySQLError as e:
            raise DBError(str(e)) from e
        finally:
            conn.close()
        return len(rows)

