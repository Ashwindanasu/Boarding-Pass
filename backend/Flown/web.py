"""
IndiGo Flown / Un-Flown Checker - Web UI
-----------------------------------------
Run:
    python web.py
    -> open http://127.0.0.1:5000

Features:
  * Single check: enter PNR + Last Name.
  * Bulk check: upload any .xlsx. The PNR and Last Name columns are detected
    automatically from the header row (other columns are ignored).
    Rows with a missing / invalid PNR or Last Name are listed separately.
  * Download Excel: results of the selected job.
  * Master Excel: every check ever done (saved in master_results.json),
    downloadable at any time - even after restarting the server.
"""

import os as _envos, sys as _envsys  # .env settings - first
_envsys.path.append(_envos.path.dirname(_envos.path.dirname(_envos.path.abspath(__file__))))
import envfile  # noqa: E402,F401
import io
import json
import os
import re
import queue
import threading
import time
import uuid
from datetime import datetime

from flask import Flask, jsonify, render_template_string, request, send_file
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from app import check_booking, chrome_hidden, create_driver, legs_summary, parse_sector, sector_status
import company as _company   # Company ID of the login (each company sees only its own checks)

app = Flask(__name__)
try:
    import sys as _tsys
    _troot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _troot not in _tsys.path:
        _tsys.path.append(_troot)   # append: Flown-oda sondha app.py-ai maraikka koodaadhu
    import theme
    theme.install(app)   # Settings -> 7. Theme (Light / Dark)
    import public_access
    public_access.protect(app)   # Internet Access: login needed from outside this PC
except Exception as _e:  # noqa: BLE001
    print(f"Theme not available ({_e})")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MASTER_FILE = os.path.join(BASE_DIR, "master_results.json")

JOBS = {}                       # job_id -> job dict
JOB_ORDER = []
RUN_LOCK = threading.Lock()     # only one Chrome job at a time
JOB_DRIVERS = {}                # job_id -> open Chrome windows (Stop closes them at once)
STOP_REASON = "Stopped By User"
JOBS_FILE = os.path.join(BASE_DIR, "jobs_saved.json")   # Results list (All files) - restart aanaalum irukkum
JOBS_KEEP = 300
_SAVE_LOCK = threading.Lock()


def _load_jobs():
    """App start: munnaadi upload panna files (Results list) thirumba. Restart-la nadandhutu irundha job = Stopped."""
    try:
        with open(JOBS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:  # noqa: BLE001 - file illa / kettu pochu -> kaali list
        return
    for job in saved[-JOBS_KEEP:]:
        if not isinstance(job, dict) or not job.get("id"):
            continue
        job["busy"] = False
        if job.get("state") in ("RUNNING", "QUEUED"):
            job["state"] = "STOPPED"
            for r in job.get("rows") or []:
                if r.get("status") in ("PENDING", "CHECKING"):
                    r.update(status="NOT CHECKED", error="Stopped — the app was restarted", step="")
        JOBS[job["id"]] = job
        JOB_ORDER.append(job["id"])


def _save_jobs():
    """Results list-ai disk-la save (jobs_saved.json)."""
    with _SAVE_LOCK:
        data = [JOBS[i] for i in list(JOB_ORDER) if i in JOBS][-JOBS_KEEP:]
        text = json.dumps(data, ensure_ascii=False, default=str)
        if text == globals().get("_LAST_SAVED"):
            return
        tmp = JOBS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, JOBS_FILE)
        globals()["_LAST_SAVED"] = text


def _save_loop():
    while True:
        time.sleep(3)
        try:
            _save_jobs()
        except Exception as e:  # noqa: BLE001
            print(f"[jobs] not saved ({e})")


REC_STOP_NOTE = "Stopped By User"   # Records-la (Failed + Retry)


def _track_failed(rows, note):
    """Check aagaadha rows -> Records Flown = Failed (reason) - Flown page maadhiri Records-layum Retry varum."""
    a = globals().get("automation")
    if a is None or not rows:
        return
    people = [(r["pnr"], r.get("first_name") or "", r["last_name"]) for r in rows]
    threading.Thread(target=lambda: [a.track(p, f, l, "flown", "Failed", note) for p, f, l in people], daemon=True).start()
MASTER_LOCK = threading.Lock()

PNR_RE = re.compile(r"^[A-Z0-9]{6}$")

DEFAULT_PARALLEL = 10           # fallback if the shared settings database is unavailable
MAX_PARALLEL = 15


# --------------------------------------------------------------------------
# Master results store
# --------------------------------------------------------------------------
def load_master():
    with MASTER_LOCK:
        if not os.path.exists(MASTER_FILE):
            return []
        try:
            with open(MASTER_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []


def append_master(record):
    with MASTER_LOCK:
        data = []
        if os.path.exists(MASTER_FILE):
            try:
                with open(MASTER_FILE, encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = []
        data.append(record)
        tmp = MASTER_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, MASTER_FILE)
    # Settings -> Records: Flown / UnFlown / Failed (manual + automatic checks)
    if globals().get("automation") is not None:
        threading.Thread(target=automation.track_flown, daemon=True,
                         args=(record.get("pnr", ""), record.get("status", ""), record.get("passengers") or [],
                               record.get("error", "")), kwargs={"legs": record.get("legs") or []}).start()


# --------------------------------------------------------------------------
# Excel reading
# --------------------------------------------------------------------------
def _norm(h):
    return re.sub(r"[^a-z]", "", str(h).lower())


def _find_columns(header):
    """Return (pnr_col, last_name_col, full_name_col, first_name_col) indexes from a header row."""
    norm = [_norm(h) for h in header]

    pnr_col = next((i for i, h in enumerate(norm) if h in ("pnr", "pnrno", "pnrnumber", "pnrcode", "bookingref",
                                                         "bookingreference")), None)
    if pnr_col is None:
        pnr_col = next((i for i, h in enumerate(norm) if "pnr" in h), None)

    last_col = next((i for i, h in enumerate(norm) if h in ("lastname", "surname", "familyname", "lname")), None)
    if last_col is None:
        last_col = next((i for i, h in enumerate(norm) if "lastname" in h or "surname" in h), None)

    full_col = next((i for i, h in enumerate(norm) if h in ("name", "passengername", "paxname", "fullname",
                                                          "guestname", "customername", "travellername")), None)

    first_col = next((i for i, h in enumerate(norm) if h in ("firstname", "fname", "givenname")), None)
    if first_col is None:
        first_col = next((i for i, h in enumerate(norm) if "firstname" in h or "givenname" in h), None)
    return pnr_col, last_col, full_col, first_col


def _pnr_columns(header):
    """Ellaa PNR maadhiri columns (Airline PNR, PNR, SPNR, Booking Ref ...), order: Airline PNR -> PNR -> matha.
    Ovvoru row-layum idhula 6 letter/number irukkura mudhal value dhaan PNR (read_excel)."""
    norm = [_norm(h) for h in header]
    exact = ("pnr", "pnrno", "pnrnumber", "pnrcode", "bookingref", "bookingreference")
    groups = ([i for i, h in enumerate(norm) if h.startswith("airline") and ("pnr" in h or "ref" in h)],
              [i for i, h in enumerate(norm) if h in exact],
              [i for i, h in enumerate(norm) if "pnr" in h])
    out = []
    for g in groups:
        out += [i for i in g if i not in out]
    return out


def _sector_column(header):
    """Excel 'Sector' / 'Route' / 'Journey' column (optional)."""
    norm = [_norm(h) for h in header]
    return next((i for i, h in enumerate(norm) if h in ("sector", "route", "journey", "segment", "fromto", "sectors")), None)


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


# Airline column ("6E 2013", "AI 2786") / Supplier ("6E") -> 6E (IndiGo) rows mattum Flown check aagum
# (Boarding Pass / Web Checkin page maadhiri). Column illana ellaa rows-um 6E-aa edukkum.
AIRLINE_HEADERS = {"airline", "airlines", "carrier", "airlinecode", "flight", "flightno", "flightnumber", "flights"}
SUPPLIER_HEADERS = {"supplier", "suppliercode", "carriercode"}
_FLIGHT_RE = re.compile(r"\b([A-Z0-9]{2})\s*-?\s*\d{1,4}[A-Z]?\b")


def _airline_columns(header):
    norm = [_norm(h) for h in header]
    find = lambda names: next((i for i, h in enumerate(norm) if h in names), None)
    return find(AIRLINE_HEADERS), find(SUPPLIER_HEADERS)


def _intl_codes(sector):
    """Sector-la India illaadha airport codes (backend/airports.py - Web Checkin maadhiri). Theriyaatti []."""
    try:
        import sys
        parent = os.path.dirname(BASE_DIR)
        if parent not in sys.path:
            sys.path.insert(0, parent)
        import airports
        return airports.international_codes(sector)
    except Exception:  # noqa: BLE001
        return []


def _airline_of(text, sup):
    """'6E' / 'AI' / 'AI+6E' ...  (6E+ = 6E-um matha airline-um)"""
    text, sup = (text or "").upper(), (sup or "").upper().replace(" ", "")
    if "INDIGO" in text or sup in ("6E", "INDIGO"):
        return "6E" if not text or "INDIGO" in text or all(c == "6E" for c in _FLIGHT_RE.findall(text)) else "6E+"
    codes = list(dict.fromkeys(_FLIGHT_RE.findall(text)))
    return "+".join(codes) if codes else (sup or "Not given")


def read_excel(file_storage, stats=None):
    """
    Returns (entries, issues, info)
      entries: [{"excel_row", "pnr", "last_name", "first_name"}]   -> rows to check
      issues:  [{"excel_row", "pnr", "last_name", "problem"}] -> rows skipped
      info:    text describing which sheet/columns were used
    Rows with the same PNR are all kept: the PNR is checked only once and the
    result is filled into every row of that PNR (see run_job).
    Airline / Supplier column irundhaa 6E (IndiGo) rows mattum entries/issues-la varum;
    matha airline rows stats["others"]-la (check aagaadhu).
    stats (dict, optional): total, has_airline, others [{excel_row, pnr, name, airline}]
    """
    wb = load_workbook(file_storage, read_only=True, data_only=True)

    for ws in wb.worksheets:
        rows = [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
        for h_idx, header in enumerate(rows[:30]):
            pnr_col, last_col, full_col, first_col = _find_columns(header)
            if pnr_col is None or (last_col is None and full_col is None):
                continue
            pnr_cols = _pnr_columns(header) or [pnr_col]   # Airline PNR / PNR / SPNR - 6 character value edukkum
            sector_col = _sector_column(header)
            air_col, sup_col = _airline_columns(header)
            others, intl = [], []
            if stats is not None:
                stats.update(total=0, has_airline=air_col is not None or sup_col is not None, others=others, intl=intl)

            info = (f"Sheet '{ws.title}', header row {h_idx + 1}: "
                    + (f"PNR = column '{header[pnr_col]}', " if len(pnr_cols) == 1 else
                       "PNR = the 6-character one of columns " + ", ".join(f"'{header[c]}'" for c in pnr_cols) + ", ")
                    + (f"Last Name = column '{header[last_col]}'" if last_col is not None
                       else f"Last Name = last word of column '{header[full_col]}'"))

            def get(row, col):
                return row[col] if col is not None and col < len(row) else ""

            entries, issues = [], []
            for r_idx in range(h_idx + 1, len(rows)):
                row = rows[r_idx]
                if not any(row):
                    continue
                excel_row = r_idx + 1
                cands = [get(row, c).upper().replace(" ", "") for c in pnr_cols]
                pnr = next((v for v in cands if PNR_RE.match(v)), next((v for v in cands if v), ""))
                full = get(row, full_col)
                first = get(row, first_col)
                if last_col is not None:
                    name = get(row, last_col)
                else:
                    parts = full.split()
                    name = parts[-1] if parts else ""
                    if not first and len(parts) > 1:
                        first = " ".join(parts[:-1])

                if stats is not None:
                    stats["total"] += 1
                if air_col is not None or sup_col is not None:
                    air = _airline_of(get(row, air_col), get(row, sup_col))
                    if air != "6E":   # IndiGo illa -> Flown check aagaadhu
                        others.append({"excel_row": excel_row, "pnr": pnr,
                                       "name": " ".join(x for x in (first, name) if x) or full, "airline": air})
                        continue
                raw_sector = get(row, sector_col) if sector_col is not None else ""
                codes = _intl_codes(raw_sector)
                if codes:   # 6E International sector -> idhuvum Flown check aagum (popup-la thaniya kaatta list)
                    intl.append({"excel_row": excel_row, "pnr": pnr,
                                 "name": " ".join(x for x in (first, name) if x) or full,
                                 "sector": raw_sector, "codes": ", ".join(codes)})

                problems = []
                if not pnr:
                    problems.append("PNR missing")
                elif not PNR_RE.match(pnr):
                    problems.append("Invalid PNR (must be 6 letters/numbers)")
                if not first:
                    problems.append("First Name missing")
                if not name:
                    problems.append("Last Name missing")

                if problems:
                    issues.append({"excel_row": excel_row, "pnr": pnr, "last_name": name,
                                   "problem": ", ".join(problems)})
                else:
                    sector = get(row, sector_col) if sector_col is not None else ""
                    frm, to = parse_sector(sector)
                    if codes:   # International 'TCR->BLR->HAN' -> mudhal From, kadaisi To (connecting legs ellaam)
                        allc = re.findall(r"[A-Z]{3}", re.sub(r"[^A-Z]", " ", sector.upper()))
                        if len(allc) > 2:
                            frm, to = allc[0], allc[-1]
                    entries.append({"excel_row": excel_row, "pnr": pnr, "last_name": name,
                                    "first_name": first, "full_name": full,
                                    "sector": f"{frm}-{to}" if to else frm, "intl": bool(codes)})
            unique = len({e["pnr"] for e in entries})
            info += f" · {len(entries)} rows, {unique} unique PNRs (each PNR is checked only once)"
            if others:
                info += f" · {len(others)} row(s) of other airlines skipped (only IndiGo 6E is checked)"
            if intl:
                info += f" · {len(intl)} International 6E row(s) included"
            return entries, issues, info

    try:
        first = [str(c).strip() for c in next(wb.worksheets[0].iter_rows(max_row=1, values_only=True), ()) if c not in (None, "")]
    except Exception:
        first = []
    raise ValueError("Could not find the PNR and Last Name columns. Make sure the Excel has a header row "
                     "with 'PNR' and 'Last Name' (or 'Surname' / 'Passenger Name')."
                     + (f" Columns found in row 1: {', '.join(first[:8])}." if first else " Row 1 is empty."))


# --------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------
def _record_upload(entries, file_name, job_id, company=None):
    """Settings -> Records: Flown page-la check panna file / single PNR (upload time + passengers)."""
    if globals().get("automation") is None:
        return
    try:
        automation.register_upload(file_name, "flown", f"fl{job_id}", mode="manual", company=company, passengers=
                                   [(e.get("excel_row") or i, e["pnr"], e.get("first_name") or "", e["last_name"], "", "")
                                    for i, e in enumerate(entries, start=1)])
    except Exception as e:  # noqa: BLE001
        print(f"[records] Flown upload not recorded ({e})")


def new_job(entries, kind, source, issues=None, info="", parallel=1, start_at=None):
    """start_at (epoch seconds): Set time - andha time varaikkum wait panni appuram dhaan check (illana udane)."""
    job_id = uuid.uuid4().hex[:8]
    job = {
        "start_at": int(start_at) if start_at else None,
        "id": job_id,
        "kind": kind,
        "company": _company.current(),
        "parallel": parallel,
        "source": source,
        "info": info,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "state": "QUEUED",
        "log": [],
        "issues": issues or [],
        "rows": [
            {"no": i + 1, "excel_row": e.get("excel_row", ""), "pnr": e["pnr"], "last_name": e["last_name"],
             "first_name": e.get("first_name", ""), "full_name": e.get("full_name", ""), "sector": e.get("sector", ""),
             "status": "PENDING", "pnr_status": "", "pax_name": "", "checked_with": "", "legs": [],
             "passengers": [], "pax_count": "", "details": "", "error": "", "checked_at": ""}
            for i, e in enumerate(entries)
        ],
    }
    JOBS[job_id] = job
    JOB_ORDER.append(job_id)
    threading.Thread(target=run_job, args=(job_id,), daemon=True).start()
    return job


def place_window(driver, n, total):
    """Tile the Chrome windows on the screen (5 per row) so every window can be watched."""
    if chrome_hidden():  # Background Mode: screen-la kaattaadhu
        return
    if total <= 1:
        return
    try:
        sw, sh = driver.execute_script("return [screen.availWidth, screen.availHeight]")
        cols = min(total, 5)
        rows = (total + cols - 1) // cols
        w, h = sw // cols, sh // rows
        driver.set_window_rect(x=(n % cols) * w, y=(n // cols) * h, width=max(w, 500), height=max(h, 400))
    except Exception:
        pass


TITLES = {"MR", "MRS", "MS", "MISS", "MSTR", "MASTER", "DR", "INF", "CHD"}


def _tokens(text):
    return [t for t in re.split(r"[^A-Z]+", (text or "").upper()) if t and t not in TITLES]


def match_passengers(rows, passengers):
    """
    For each Excel row of one PNR, find that person in the passenger list read from the site.
    Returns {row_no: passenger or None}. A passenger is given to only one row (so two rows with the
    same last name, e.g. a family, get the two different passengers).
    """
    used, out = set(), {}
    pax_tokens = [set(_tokens(p["name"])) for p in passengers]

    def score(row, i):
        last = _tokens(row["last_name"])
        if not last or not set(last) <= pax_tokens[i]:
            return 0
        s = 1
        first = _tokens(row.get("first_name") or "") or _tokens(row.get("full_name") or "")
        first = [t for t in first if t not in last]
        if first:
            hit = sum(t in pax_tokens[i] for t in first)
            if hit == 0:
                return 0          # first name given but it does not match -> different person
            s += hit
        return s

    # Rows with more name detail first, so "ARUN KUMAR" takes his passenger before a plain "KUMAR".
    for row in sorted(rows, key=lambda r: -len(_tokens(r.get("first_name") or r.get("full_name") or ""))):
        best, best_s = None, 0
        for i in range(len(passengers)):
            if i in used:
                continue
            s = score(row, i)
            if s > best_s:
                best, best_s = i, s
        if best is not None:
            used.add(best)
        out[row["no"]] = passengers[best] if best is not None else None
    return out


def fill_group(rows, res, used_name):
    """Put the one PNR check result into every Excel row of that PNR."""
    passengers = res.get("passengers", []) or []
    pnr_status = res["status"]
    base = dict(passengers=passengers, pnr_status=pnr_status, pax_count=res.get("pax_count") or "",
                details=" | ".join(res.get("details", [])),
                checked_with=f"{rows[0]['pnr']} / {used_name}" + (f" (1 check for {len(rows)} rows)"
                                                                  if len(rows) > 1 else ""),
                checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if not passengers or pnr_status in ("FAILED", "ERROR"):
        for r in rows:
            r.update(base, status=pnr_status, pax_name="", error=res.get("error", "") or res.get("note", ""))
        return

    matched = match_passengers(rows, passengers)
    uniform = pnr_status if pnr_status in ("FLOWN", "UN-FLOWN") else None
    for r in rows:
        p = matched.get(r["no"])
        if p:
            r.update(base, status=p["status"] or pnr_status, pax_name=p["name"], error=res.get("note", ""))
        else:
            note = "Name not found in this PNR's passenger list"
            if uniform:
                note += f"; all passengers are {uniform}"
            r.update(base, status=uniform or "NOT FOUND", pax_name="", error=note)
        # Sector kuduthaa: andha sector-oda ellaa legs-um (AMD-MAA = AMD-BLR + BLR-MAA)
        sec = (sector_status(res, r["last_name"], r.get("first_name", ""), r["sector"]) if r.get("sector")
               else legs_summary(res, r["last_name"], r.get("first_name", "")))
        if sec:
            r.update(status=sec[0], pax_name=r.get("pax_name") or sec[2], legs=sec[3],
                     error="" if sec[3] else sec[1])


def _apply_row_status(res, rows):
    """Sector-wise result (row-la) -> master / Records passengers status-um adhe (FLOWN / UN-FLOWN)."""
    for r in rows:
        if not r.get("sector") or r.get("status") not in ("FLOWN", "UN-FLOWN"):
            continue
        for p in res.get("passengers") or []:
            if r.get("pax_name") and (p.get("name") or "").upper().endswith(r["pax_name"].upper().split()[-1]) \
                    and set(r["pax_name"].upper().split()) <= set((p.get("name") or "").upper().split()):
                p["status"] = r["status"]


def run_job(job_id):
    job = JOBS[job_id]
    my_run = job.get("run", 0)   # Retry starts a new run; an old (stopped) run must not touch it

    def stopped():
        return job["state"] == "STOPPED" or job.get("run", 0) != my_run
    log_lock = threading.Lock()

    def log(msg):
        with log_lock:           # many Chrome windows log at the same time
            job["log"].append(f"{datetime.now():%H:%M:%S}  {msg}")
            job["log"] = job["log"][-500:]
            print(msg)

    todo = [r for r in job["rows"] if r["status"] == "PENDING"]   # Retry: already checked rows stay as they are
    if not todo:
        job["state"] = "DONE"
        return

    # Set time: andha time varaikkum wait (Stop pannaa niruththum; Stop rows-ai stop_job update pannum)
    if job.get("start_at") and job["start_at"] > time.time():
        log(f"Scheduled — checking starts at {datetime.fromtimestamp(job['start_at']):%d %b %H:%M}.")
        while job["start_at"] and time.time() < job["start_at"]:
            if stopped():
                log("Job stopped before its start time.")
                return
            time.sleep(2)
        job["start_at"] = None

    # Group rows by PNR (in Excel order): each PNR is opened on the site only once.
    groups = {}
    for row in todo:
        groups.setdefault(row["pnr"], []).append(row)

    manual_wait = 90 if job["kind"] == "single" else 0

    def _live_step(rows, m):
        text = re.sub(r"^\[[^\]]*\]\s*", "", str(m)).strip()
        if text and not text.startswith(("  ", "Note:")) and ":" not in text[:4]:
            for r in rows:
                if r.get("status") == "CHECKING":
                    r["step"] = text

    def process_group(driver, pnr, rows, tag):
        for r in rows:
            r["status"] = "CHECKING"
        # Try with the top row's last name; if the site rejects it, try the next different last name.
        names = list(dict.fromkeys(r["last_name"].strip() for r in rows))[:3]
        res, used = None, names[0]
        for n, name in enumerate(names):
            if stopped():
                break
            used = name
            if n:
                log(f"{tag} [{pnr}] Trying again with last name '{name}'...")
            else:
                log(f"{tag} [{pnr}] Checking once with last name '{name}' for {len(rows)} row(s)...")
            try:
                res = check_booking(driver, pnr, name, manual_wait=manual_wait,
                                    log=lambda m: (log(f"{tag} {m}"), _live_step(rows, m)))
            except Exception as e:
                err = str(e).splitlines()[0][:200] if str(e) else repr(e)
                res = {"status": "ERROR", "passengers": [], "pax_count": None, "details": [], "error": err}
                log(f"{tag} [{pnr}] Error: {err}")
            if res["status"] not in ("FAILED", "ERROR"):
                break
        if res is None or stopped():   # Stop pressed (before / while checking this PNR)
            for r in rows:
                r.update(status="NOT CHECKED", error=STOP_REASON, step="")
            return
        fill_group(rows, res, used)
        _apply_row_status(res, rows)
        log(f"{tag} [{pnr}] Result: {res['status']} -> filled into {len(rows)} row(s)")
        append_master({
            "checked_at": rows[0]["checked_at"], "pnr": pnr, "last_name": used,
            "status": res["status"], "passengers": res.get("passengers", []),
            "pax_count": res.get("pax_count") or "", "details": rows[0]["details"],
            # Records View: Flown page-la kaattura adhe sector-wise result (row-wise), illana site legs
            "legs": [{"name": r.get("pax_name") or f"{r.get('first_name') or ''} {r['last_name']}", "legs": r["legs"]}
                     for r in rows if r.get("legs")] or res.get("legs") or [],
            "error": res.get("error", "") or res.get("note", ""), "source": job["source"],
        })

    def driver_alive(driver):
        try:
            driver.current_url
            return True
        except Exception:
            return False

    work = queue.Queue()
    for item in groups.items():
        work.put(item)

    def worker(n):
        tag = f"[Chrome {n + 1}]"
        time.sleep(n * 2)        # start the windows a little apart (lighter on PC + site)
        driver = None
        try:
            while not stopped():
                try:
                    pnr, rows = work.get_nowait()
                except queue.Empty:
                    break
                if driver is None or not driver_alive(driver):
                    if driver is not None:
                        log(f"{tag} Window was closed / crashed. Opening a new one...")
                    try:
                        driver = create_driver()
                        JOB_DRIVERS.setdefault(job_id, set()).add(driver)
                        if stopped():
                            break
                        place_window(driver, n, workers)
                    except Exception as e:
                        log(f"{tag} Could not start Chrome: {e}")
                        work.put((pnr, rows))      # leave it for another window
                        return
                process_group(driver, pnr, rows, tag)
        finally:
            if driver:
                JOB_DRIVERS.get(job_id, set()).discard(driver)
                try:
                    driver.quit()
                except Exception:
                    pass

    with RUN_LOCK:
        if job.get("run", 0) != my_run:   # Retry pressed while this run was still waiting
            return
        if stopped():    # stopped while waiting for its turn
            for row in todo:
                row.update(status="NOT CHECKED", error=STOP_REASON)
            log("Job stopped.")
            return
        job["state"] = "RUNNING"
        job["busy"] = True
        workers = max(1, min(job.get("parallel", 1), len(groups)))
        try:
            log(f"{len(todo)} rows, {len(groups)} unique PNRs. "
                f"Opening {workers} Chrome window(s) to check {workers} PNR(s) at the same time...")
            threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in range(workers)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            if not work.empty() and not stopped():
                log("Chrome could not start, some PNRs were not checked.")
                while not work.empty():
                    left = work.get_nowait()[1]
                    for r in left:
                        r.update(status="ERROR", error="Chrome could not start")
                    _track_failed(left, "Not checked — Chrome could not start")
        finally:
            job["busy"] = False
            if job.get("run", 0) != my_run:
                return
            for row in job["rows"]:
                if row["status"] in ("PENDING", "CHECKING"):
                    row["status"] = "NOT CHECKED"
                    row["error"] = row["error"] or STOP_REASON
            if not stopped():
                job["state"] = "DONE"
            log(f"Job {job['state'].lower()}.")


# --------------------------------------------------------------------------
# Excel output helpers
# --------------------------------------------------------------------------
HEADER_FILL = PatternFill("solid", fgColor="1F3FBF")
STATUS_FILLS = {"FLOWN": "E3F5EA", "UN-FLOWN": "FFF3D6", "FAILED": "FDE7E5", "ERROR": "FDE7E5",
                "NOT FOUND": "FDE7E5"}


def write_sheet(ws, headers, rows, widths, status_idx=None):
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEADER_FILL
    for r in rows:
        ws.append(r)
        if status_idx is not None:
            color = STATUS_FILLS.get(str(r[status_idx]))
            if color:
                ws.cell(row=ws.max_row, column=status_idx + 1).fill = PatternFill("solid", fgColor=color)
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    ws.freeze_panes = "A2"


def xlsx_response(wb, name):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def _auto_locked():
    """Web Checkin / Boarding Pass upload Automatic-aa irundhaa Manual off."""
    a = globals().get("automation")
    try:
        return bool(a is not None and a.auto_locked())
    except Exception:  # noqa: BLE001
        return False


def _manual_blocked():
    if _auto_locked():
        return jsonify(error="Manual is off — an Automatic upload is active."), 403
    return None


@app.route("/")
def index():
    return render_template_string(PAGE, locked=_auto_locked())


@app.get("/auto/status")
def auto_status():
    """Automatic view: flown_automatic_checks + automatic-upload passengers (automation.auto_flown_view)."""
    empty = {"rows": [], "counts": {"total": 0, "success": 0, "pending": 0, "failed": 0}, "locked": False, "pending": 0}
    a = globals().get("automation")
    if a is None:
        return jsonify({**empty, "error": "Automatic checks are not available right now (database not connected)."}), 503
    try:
        view = a.auto_flown_view(_company.current())
        live = dict(globals().get("AUTO_LIVE") or {})
        for r in view["rows"]:   # automatic check odittu irundhaa: IndiGo-la ippo enna step
            step = live.get(((r.get("pnr") or "").upper(), (r.get("last_name") or "").upper()))
            if step:
                r.update(state="pending", label="Checking now", live=step)
        return jsonify(view)
    except Exception as e:  # noqa: BLE001
        print(f"[auto:flown] status failed ({e})")
        return jsonify({**empty, "error": "Database not reachable. Trying again shortly."}), 503


@app.post("/held/run")
def held_run():
    """All files-la "Save for later" (held) file -> Run: indha file passengers ellaarukkum Flown check mattum
    (ippove, adutha automatic round-la). Check-in / Download / WhatsApp idhu pannaadhu."""
    a = globals().get("automation")
    if a is None:
        return jsonify(error="Run is not available right now (database not connected)."), 503
    body = request.get_json(silent=True) or {}
    try:
        file_id = int(body.get("file_id") or 0)
    except (TypeError, ValueError):
        file_id = 0
    gate = a.gate_state(file_id) if file_id else None
    if gate and "flown" in gate["gates"]:   # Step Run toggle ON: 'Waiting' checks -> departure + set minutes-la check
        err = a.gate_order_error(gate, "flown") if "flown" not in gate["ran"] else ""
        if err:
            return jsonify(error=err), 409
        try:
            waiting = a.run("SELECT COUNT(*) AS n FROM flown_automatic_checks c WHERE c.Status = 'Waiting' AND EXISTS "
                            "(SELECT 1 FROM settings_records_passengers p WHERE p.FileId = ? AND UPPER(p.PNR) = UPPER(c.PNR) "
                            "AND UPPER(p.LastName) = UPPER(c.LastName))", (file_id,), fetch=True)[0]["n"]
        except Exception as e:  # noqa: BLE001
            print(f"[flown] gate run failed ({e})")
            return jsonify(error="Database not reachable. Try again shortly."), 503
        if "flown" not in gate["ran"] and not waiting:
            return jsonify(error="No boarding pass is downloaded for this file yet. Press Run after the Boarding Pass "
                                 "download finishes."), 409
        got, err = a.gate_claim(file_id, "flown", _company.current())
        if err:
            return jsonify(error=err), 409
        n = a.gate_flown_release(file_id)
        a.log("flown", gate.get("FileName") or f"File #{file_id}", "Run Started",
              f"Flown check for {n} passenger(s) from All files — checked after departure at the set time", mode="auto-set")
        threading.Thread(target=_auto_flown_tick, daemon=True).start()
        return jsonify(ok=True, message=f"Started · Flown check for {n} passenger{'s' if n != 1 else ''} "
                                        "(after departure, at the set time)")
    held, err = a.held_claim(file_id, "flown", _company.current()) if file_id else (None, "Choose a saved file first.")
    if err:
        return jsonify(error=err), 409
    try:
        n = a.held_flown(file_id)
    except Exception as e:  # noqa: BLE001
        a.held_unclaim(file_id, "flown")
        print(f"[flown] held run failed ({e})")
        return jsonify(error="Database not reachable. Try again shortly."), 503
    a.log("flown", held.get("FileName") or f"File #{file_id}", "Run Started",
          f"Flown check for {n} passenger(s) (Run from All files)", mode="manual")
    threading.Thread(target=_auto_flown_tick, daemon=True).start()   # Chrome free-aa irundhaa udane check
    return jsonify(ok=True, message=f"Started · Flown check for {n} passenger{'s' if n != 1 else ''}")


@app.post("/auto/retry")
def auto_retry():
    """Automatic list: Stopped / Failed passenger -> Retry (check again on the next automatic round)."""
    a = globals().get("automation")
    if a is None:
        return jsonify(error="Database not connected."), 503
    body = request.get_json(silent=True) or {}
    pnr, last = (body.get("pnr") or "").strip().upper(), (body.get("last_name") or "").strip().upper()
    if not pnr or not last:
        return jsonify(error="PNR and Last Name are needed."), 400
    try:   # this company's passenger, and only Stopped / Failed
        row = next((r for r in a.auto_flown_view(_company.current())["rows"]
                    if (r.get("pnr") or "").upper() == pnr and (r.get("last_name") or "").upper() == last), None)
        if not row:
            return jsonify(error="Passenger not found."), 404
        if not (row["state"] == "stopped" or row["label"] == "Failed"):
            return jsonify(error="Only Stopped or Failed checks can be retried."), 400
        msg = a.retry_flown(row["pnr"], row["last_name"], row.get("first_name") or "", row.get("sector") or "")
    except Exception as e:  # noqa: BLE001
        print(f"[auto:flown] retry failed ({e})")
        return jsonify(error="Database not reachable. Try again shortly."), 503
    threading.Thread(target=_auto_flown_tick, daemon=True).start()   # Chrome free-aa irundhaa udane check
    return jsonify(ok=True, message=msg)


# Browser tab icon: gradient square + white plane (BP project-la ellaa app-um ore icon)
FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><image href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQUAAAAJcEhZcwAADsMAAA7DAcdvqGQAAAieSURBVHhe7ZtrUJNXGscze5m9dXc/1A/baTv7ZWe2+2V33NkZbQUkyq0V1+JlXXXaqlXcztpaZuo4bQcR0Xqja+1qYbYVjDdsVZQiK1VALiEBEsgFDJAQyEUIuUDI/Qr/PSc5KIgBdPtBSH4zZyacc95wnv95nuecvO95OTOxdi1+fOKE5Xml0vWuXu8tGh7yN9Li8YziaSnjY6LjU6t9H1y9bPrdmkW6nzITnoztC/EjicSZbDT6yug/GR3FnICOk47XYvHXtMtdK+Pj+37CTJo9dTXuFw0G7zm/b45YHQG/fwxmk69SwHe8xEybGbHYtdBmC8rZd8wLnM6gRi7zJnE4YFZGgBrvcgU17Lp5hdcz6m5vd6UzU6dC3X6+zfzDkMk10ElmJj+AJgqz2X+d9ZvXWK0BcXKy4efM9DA028/1hDdbgsExKLvd25npbPZJpmTtUcHISKB95cudz4QEoJsGum5GE9TbqdeHBKA7p7myyfk+0Wm9n4eWRbrTY3VRBd06p6f3/4xDP7C6qMJuD2rXLh/+FYd+YHVRBc17xAOe5URbAhwnJkBMgJgAMQFiAsQEiAkQEyAmQEyAmACTBThxrAJ5OWXI3VeGfbmk7C9HTt4NZB+sQPah75B/6g58/gDrPT3+QBDVQg2O8dqQXdCEvYVNyP5ShOwzUuSclcPu8rGej4fJ4QVPOYRtzVq8zu/Ce+JuXO3th93rZT1mJqIAGYmnsX7FdWSsvIoV6eeQ9tfzSFl9CakbK5C6pRoJG6/A6/Wz3pEJBkdxnNeC5L2tSPpIgNRcGdIOyJF6pBNpn6uRclINy4iH9Z49WqsbcXU6PCMexoK2IfxWOojft2nwZ6kKmeI2DLndrOf0RBRAKlGjVaRGQ70CGRnFSF15Fq9vPA++oBuitj5I5FoEZ3ELSa21YPmHAiR+UI2sTxsg7uiHqJ2UDgNECiNEnSZ4fUHWe3b4iEe9Wa3GggYDflGvw1d3B9BiGMJRiRJ/bJTiFUk7PmkVY3RsjF0RmYgCjBMIjGL933lIW3URm94uwejo5C/1kzBQqk0QtmohkulxzzDCWsIoVEYigBDc3XdC7j8bRpx+yLUOCJUjkOkcGHZODhGV2YkX6ox4tkaLLY19rJaMhXjbRqEEi/jNSBTwYXY54Qn44STFHfCFBFEOmyA2PHjmM6MATocHf1tfTAS4gA1bLsI1IV57NSa8n1eF+B23wd0lAPf9RiT88xYKLrbCw8LD5fZj8/7qkBdw99Qil8S+oseMsQizU9tuxKpiJZaXmJB0zYGEUuJBl3pRpTCxHoDMYAsL0DCAYxI9qw2zkwogEIHbJIDR6cSFTinebKvBe4IbyBVV4w2dGOskt1jv/0MAo8mGpK2liNt2E4vfuoLCc004USzAkswyLNstRN4X/FD8UwwmO/Z/SXLAx0Kk5LSSfNCCPJ4McpUl1D6OQGFG0nkDuGc02MK7i2IS47tLu7GopBeLa9yo6Q73bx+044XaQSbAvVCdNxhEQ78JC/kSLBaKsKG+DgESol/IW7CaCLBGdBOb+GUQGbRQDRlD11CeQIBwhi26IMTSrZWI21yKnr7w7LRIdEjcVQvuzkpc++4uAkwACg0debcJB09TAZqRdECC5Py7KLqpJN5A4tofxLpCKbhFfcj6ugce8jddPYr4A4i76cCOynuQ6MLhNVmAsAeckmvwklSHPwllWCJTEDc3hOpPypqRIb6NteJKdJoHQnUTeWwB3J6wB2TtLUfCFrIk5t+GnfT5ML8Wy7KEKLoshc0xfQamIfDO8RZw85qQcqoX8h4LrA4fEgs6sYynR7VsEGqDA69d0CPu0j3Udg2zK8M8SoDdzUr8odOIzaIOMsuDoToKFWC1pAZv1V8P5YOHeXwB3GEB9h27FRIg8+MKWEdc4F2RoJdkfOohd5UmWG2eaVcJfpseycc6kPSZApfr+uD2BrD033IsK9aghK+HYdiDiyIr7CSH3BtyQWnywEn6UCYKcKQ1LIBqyA6VzQUv8ZqJUAHWSO/gH/xy0vY9CDCeAxqbepC47TZe2VoO3mUxzEMO6AeGsf9kA5L2iLAiq4J4ix9GiwMNrf2oF2lCpUGsRZ1Ii9yiVnAPNIc8oF4adtf8MpL8zvYj8T8KCLsssBARZZoRJF3oxst1AZwShI3teIQAkRgXILOx/Mk8wEEEePW1YqSvKcXyVbz7AtAl5avzQsRnViHhnRrE7fgvEnZWg5vFx9JdNWiWhO+y1zX3YsVhDVL2SZFGNkGpee149WAHkj+RI+VfXThY0gEP2wcM273YWaJCUokRyy4OIuFMHxKumrHkhhUbyvowaAvnH+mADS+2OLFAbEeOSBeqi0R+mwDrVUSE2tInE4C6/PHPKnH00yqcOFl9f3kbRyjuwyGS8bdnV+LdA1VkCWyDqtfMWkHCYRCHz7Tj0OkmUppxqEiEw8ViFJQq0EhinSa6iTiIy5e3mvDRtV5sL1Fiz7d9+EZixjDZ9o6jtriQIxnCXqkZ35DEOh3f9ihwXNWGQnkjfMGpW/cZBZjvxASICRATICZATICYADEBYgLEBIh6ARyOwIMf0VHEfQHo2VlWF1XQiV+VYP01J9qOyY5z/9C0Tus7GulO7XxmYMB/Pj6+5occQaPrLz5fdAkQCIxBoXCvC50Vpqem6elp1hYV0PgvKDD9JiQAhZ6fp+foowF6m16j8e2f9P5QNHnBlNkfRyJxLCFro5X1m5dMiv2pgIbCJvqu3XyEPqrQaT25GRlf/4AZPBXaqO7xvu31Bmf3kH2OQGeeGk/fhmWmTgc49CVDmy2ofPiR+FyDjp/GPHX7aWf+UaSlKX9JsyX9AqrgXIKuaC5X0KrXe488MuHNHnDofrmry/0G3TnRlYL+iHhaCx3foMF/mS7rhSfNzz32rE8H3TbS5ZL+gnpaCx3fLOOcweH8DzC1jAx97At9AAAAAElFTkSuQmCC" width="64" height="64"/></svg>"""   # TeSePr icon


@app.route("/favicon.svg")
@app.route("/favicon.ico")
def favicon():
    resp = app.response_class(FAVICON_SVG, mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.post("/check")
def check_single():
    blocked = _manual_blocked()
    if blocked:
        return blocked
    pnr =request.form.get("pnr", "").strip().upper().replace(" ", "")
    first = request.form.get("first_name", "").strip()
    name = request.form.get("last_name", "").strip()
    if not pnr or not first or not name:
        return jsonify(error="Please enter PNR, First Name and Last Name."), 400
    if not PNR_RE.match(pnr):
        return jsonify(error="Invalid PNR. It must be 6 letters/numbers."), 400
    frm, to = parse_sector(request.form.get("sector", ""))
    if request.form.get("sector", "").strip() and not frm:
        return jsonify(error="Enter the sector as airport codes, e.g. AMD-MAA."), 400
    entry = {"pnr": pnr, "last_name": name, "first_name": first, "sector": f"{frm}-{to}" if to else frm}
    job = new_job([entry], "single", "Single check")
    threading.Thread(target=_record_upload, args=([entry], f"Single Check - {pnr}", job["id"], job["company"]),
                     daemon=True).start()
    return jsonify(id=job["id"])


def _excel_errors():
    try:
        import sys
        sys.path.insert(0, os.path.dirname(BASE_DIR))
        import excel_errors
        return excel_errors
    except Exception:
        return None


@app.post("/upload")
def upload():
    blocked = _manual_blocked()
    if blocked:
        return blocked
    f = request.files.get("file")
    ee = _excel_errors()
    if not f or not f.filename.lower().endswith((".xlsx", ".xlsm")):
        return jsonify(error=(ee.ext_error(f.filename if f else "") if ee else "") or "Please upload an .xlsx file."), 400
    data = f.read()
    stats = {}
    try:
        entries, issues, info = read_excel(io.BytesIO(data), stats)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=ee.open_error(data, e) if ee else f"Could not read the Excel file: {e}"), 400
    if not entries and not issues:
        if stats.get("others"):
            return jsonify(error="No IndiGo (6E) rows to check in this Excel — "
                                 f"{len(stats.get('others') or [])} other-airline row(s). Flown checks only IndiGo (6E)."), 400
        return jsonify(error="No passenger rows found under the header. Fill PNR and Last Name from the next row."), 400
    parallel = DEFAULT_PARALLEL
    if automation is not None:
        parallel = automation.num(automation.settings(), "flown.parallel", DEFAULT_PARALLEL)
        try:   # Settings -> Clients -> Chrome Windows: this company's limit (inside the common limit)
            import clients
            own = (clients.company_windows(_company.current()) or {}).get("flown.parallel")
            if own:
                parallel = min(parallel, own)
        except Exception as e:  # noqa: BLE001
            print(f"[flown] company Chrome Windows not read ({e})")
    parallel = max(1, min(parallel, MAX_PARALLEL))
    start_at = None   # Set time (Today / Tomorrow + HH:MM) -> epoch seconds; kaali = udane
    raw = (request.form.get("start_at") or "").strip()
    if raw:
        try:
            start_at = int(float(raw))
        except ValueError:
            return jsonify(error="The start time is not valid. Choose Today / Tomorrow and a time again."), 400
        if start_at < time.time() + 60:
            return jsonify(error="The start time has already passed. Choose a time at least 5 minutes from now."), 400
        if start_at > time.time() + 3 * 86400:
            return jsonify(error="Choose a start time for today or tomorrow."), 400
        info += f" · Starts at {datetime.fromtimestamp(start_at):%d %b %H:%M}"
    job = new_job(entries, "bulk", f.filename, issues, info, parallel=parallel, start_at=start_at)
    threading.Thread(target=_record_upload, args=(entries, f.filename, job["id"], job["company"]), daemon=True).start()
    return jsonify(id=job["id"], count=len(entries), pnrs=len({e["pnr"] for e in entries}), parallel=parallel, start_at=start_at,
                   issues=len(issues), info=info, different_airline=len(stats.get("others") or []),
                   international=len(stats.get("intl") or []))


@app.post("/upload/check")
def upload_check():
    """Verify & Upload popup (upload-kku munnaadi): Total Excel count, 6E rows (Domestic + International - rendum check aagum),
    Different Airline rows (check aagaadhu) - lists-oda. Edhuvum run aagaadhu."""
    f = request.files.get("file")
    ee = _excel_errors()
    if not f or not f.filename.lower().endswith((".xlsx", ".xlsm")):
        return jsonify(error=(ee.ext_error(f.filename if f else "") if ee else "") or "Please upload an .xlsx file."), 400
    data = f.read()
    stats = {}
    try:
        entries, issues, _info = read_excel(io.BytesIO(data), stats)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=ee.open_error(data, e) if ee else f"Could not read the Excel file: {e}"), 400
    if not stats.get("total"):
        return jsonify(error="No passenger rows found under the header. Fill PNR and Last Name from the next row."), 400
    others, intl = stats.get("others") or [], stats.get("intl") or []
    return jsonify(
        total=stats["total"], e6=len(entries), ready=len(entries),
        pnrs=len({e["pnr"] for e in entries}), has_airline=stats.get("has_airline", False),
        entries=[{"row": e["excel_row"], "pnr": e["pnr"], "first": e.get("first_name", ""),
                  "last": e["last_name"], "sector": e.get("sector", ""), "intl": bool(e.get("intl"))} for e in entries],
        others=[{"row": o["excel_row"], "pnr": o["pnr"], "name": o["name"], "airline": o["airline"]} for o in others],
        intl=[{"row": o["excel_row"], "pnr": o["pnr"], "name": o["name"], "sector": o["sector"], "codes": o["codes"]}
              for o in intl],
        issues=[{"row": i["excel_row"], "pnr": i["pnr"], "name": i["last_name"], "problem": i["problem"]} for i in issues])


AUTO_JOB = "auto"


def _auto_job():
    """Automatic Flown checks (Boarding Pass download aanadhum departure kazhichu) -> Results-la oru job maadhiri."""
    from datetime import timedelta
    if globals().get("automation") is None:
        return None
    try:
        s = automation.settings()
        rows = automation.run("SELECT c.* FROM flown_automatic_checks c WHERE EXISTS (SELECT 1 FROM settings_records_passengers p "
                              "JOIN settings_records_files f ON f.FileId = p.FileId WHERE p.PNR = c.PNR AND f.CompanyId = ?) "
                              "ORDER BY c.DepartureAt DESC, c.Id DESC LIMIT 500", (_company.current(),), fetch=True)
    except Exception as e:  # noqa: BLE001
        return {"id": AUTO_JOB, "state": "AUTO", "rows": [], "issues": [], "log": [], "info": f"Database not reachable: {e}"}
    out = []
    for i, r in enumerate(rows, start=1):
        dep = r["DepartureAt"]
        trip = f"{r['Sector'] or ''} {r['Flight'] or ''}".strip()
        legs = []
        if r["Status"] == "Done":
            status, note = (r["Result"] or "DONE").upper(), ""
            for part in (r.get("ResultDetail") or "").split(" · "):
                m = re.match(r"\s*([A-Z]{3}-[A-Z]{3}):\s*(.+)$", part)
                if m:
                    word = m.group(2).strip()
                    legs.append({"sector": m.group(1), "label": word,
                                 "status": "UN-FLOWN" if word.lower().startswith(("no", "un")) else
                                           "FLOWN" if word.lower() == "flown" else "NOT FLOWN YET"})
        elif r["Status"] == "Failed":
            status, note = "FAILED", r["ResultDetail"] or "Check failed"
        else:
            due = r["NextCheckAt"] or dep + timedelta(minutes=r["AfterDepMin"] if r["AfterDepMin"] is not None
                                                      else automation.num(s, "flown.after_dep_min"))
            status = "PENDING"
            note = f"Check at {due:%d %b, %I:%M %p}" + (f" (try {r['Attempts'] + 1})" if r["Attempts"] else "")
        out.append({"no": i, "excel_row": "", "pnr": r["PNR"], "sector": r.get("Sector") or "", "first_name": r.get("FirstName") or "",
                    "last_name": r["LastName"], "pax_name": r["PassengerName"] or "", "status": status,
                    "pnr_status": "", "pax_count": "", "error": note, "legs": legs,
                    "checked_with": f"{trip} · departed {dep:%d %b %Y, %I:%M %p}",
                    "checked_at": r["CheckedAt"].strftime("%Y-%m-%d %H:%M:%S") if r.get("CheckedAt") else ""})
    return {"id": AUTO_JOB, "kind": "auto", "source": "Automatic checks (after departure)", "created": "",
            "state": "AUTO", "rows": out, "issues": [], "log": [],
            "info": "Passengers whose boarding pass was downloaded are checked automatically after the flight departs."}


def _my_job(job_id):
    """The job if it belongs to the login's company, else None."""
    job = JOBS.get(job_id)
    return job if job and (job.get("company") or _company.ORG) == _company.current() else None


ALL_JOB = "all"


def _all_job():
    """"All files": indha company-oda ellaa uploads-oda rows onna (puthusu mela). Row-kku andha file / job theriyum."""
    rows = []
    for i in reversed(list(JOB_ORDER)):
        j = _my_job(i)
        if not j or j.get("hidden"):   # Clear (X) panna file "All files" display-la illa; dropdown-la irukkum
            continue
        for r in j["rows"]:
            rows.append({**r, "no": len(rows) + 1, "orig_no": r["no"], "job_id": i, "job_state": j["state"],
                         "file": j.get("source") or ""})
    return {"id": ALL_JOB, "state": "ALL", "source": "All files", "rows": rows, "issues": [], "log": [], "info": ""}


@app.get("/job/<job_id>")
def job_status(job_id):
    if job_id == ALL_JOB:
        return jsonify(_all_job())
    if job_id == AUTO_JOB:
        return jsonify(_auto_job() or {"id": AUTO_JOB, "state": "AUTO", "rows": [], "issues": [], "log": [], "info": ""})
    job = _my_job(job_id)
    if not job:
        return jsonify(error="Job not found."), 404
    return jsonify(job)


@app.get("/api/busy")
def busy():
    """Portal top bar green dot: Flown check job odudhaa / automatic check nadakkudhaa."""
    co = _company.current()
    now = time.time()
    running = any(j.get("state") in ("RUNNING", "QUEUED") and (j.get("company") or _company.ORG) == co
                  and not (j.get("start_at") and j["start_at"] > now)   # Set time-kku wait panradhu = busy illa
                  for j in list(JOBS.values()))
    return jsonify(busy=running or bool(globals().get("AUTO_LIVE")))


@app.get("/jobs")
def jobs():
    out = [{"id": j["id"], "kind": j["kind"], "source": j["source"], "created": j["created"],
            "state": j["state"], "count": len(j["rows"]), "start_at": j.get("start_at"), "hidden": bool(j.get("hidden"))}
           for j in (JOBS[i] for i in reversed(JOB_ORDER)) if _my_job(j["id"])]
    auto = _auto_job()
    if auto is not None:  # Automatic checks eppovume list-la (kadaisi-la)
        out.append({"id": AUTO_JOB, "kind": "auto", "source": auto["source"], "created": "", "state": "AUTO",
                    "count": len(auto["rows"])})
    return jsonify(out)


@app.post("/api/retry")
def records_retry():
    """Records page Retry (Flown Failed passengers) -> pudhu Flown check job (Flown page Results-la theriyum)."""
    body = request.get_json(silent=True) or {}
    entries = []
    for p in body.get("passengers") or []:
        pnr = str(p.get("pnr") or "").strip().upper().replace(" ", "")
        last = str(p.get("last_name") or "").strip()
        if not pnr or not last:
            continue
        frm, to = parse_sector(str(p.get("sector") or ""))
        entries.append({"excel_row": len(entries) + 1, "pnr": pnr, "last_name": last,
                        "first_name": str(p.get("first_name") or "").strip(), "sector": f"{frm}-{to}" if to else frm})
    if not entries:
        return jsonify(error="No passengers to retry."), 400
    file = str(body.get("file") or "").strip()
    job = new_job(entries, "excel", f"Retry · {file}" if file else "Retry from Records")
    return jsonify(ok=True, queued=len(entries), id=job["id"])


@app.post("/jobs/clear")
def clear_finished():
    """Clear finished (X): mudinja (Done / Stopped) uploads "All files" display-la irundhu mattum maraiyum (hidden).
    "All files" dropdown-la day-wise apdiye irukkum (Single Upload-um) - choose panna results theriyum.
    Odittu irukkuradhu, Automatic checks clear aagaadhu."""
    gone = [i for i in JOB_ORDER if i in JOBS and _my_job(i) and not JOBS[i].get("hidden")
            and JOBS[i]["state"] in ("DONE", "STOPPED") and not JOBS[i].get("busy")]
    for i in gone:
        JOBS[i]["hidden"] = True
        JOB_DRIVERS.pop(i, None)
    _save_jobs()
    n = len(gone)
    return jsonify(ok=True, count=n, message=f"Cleared {n} finished file{'s' if n != 1 else ''}" if n
                   else "Nothing to clear — no finished files")


def _close_windows(job_id):
    """Stop: ChromeDriver + its Chrome windows force close (driver.quit() waits until the page load ends)."""
    import subprocess
    for d in list(JOB_DRIVERS.get(job_id, ())):
        try:
            pid = d.service.process.pid
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
        try:
            d.quit()
        except Exception:
            pass


@app.post("/job/<job_id>/stop")
def stop_job(job_id):
    """Stop = stop NOW: flag + close this job's Chrome windows (the PNR being checked ends at once)."""
    job = _my_job(job_id)
    if not job:
        return jsonify(error="Job not found."), 404
    if job["state"] not in ("QUEUED", "RUNNING"):
        return jsonify(ok=True, message="Already stopped")
    job["state"] = "STOPPED"
    stopped = []
    for r in job["rows"]:   # screen-la udane: check aagaadha rows = Not Checked (Stopped By User)
        if r["status"] in ("PENDING", "CHECKING"):
            r.update(status="NOT CHECKED", error=STOP_REASON, step="")
            stopped.append(r)
    _track_failed(stopped, REC_STOP_NOTE)
    job["log"].append(f"{datetime.now():%H:%M:%S}  Stop pressed - closing Chrome...")
    threading.Thread(target=_close_windows, args=(job_id,), daemon=True).start()
    return jsonify(ok=True, message="Stopped")


RETRY_STATUSES = ("PENDING", "NOT CHECKED", "ERROR", "FAILED")   # Stop / Chrome problem / site error -> check again


@app.post("/job/<job_id>/retry")
def retry_job(job_id):
    """Stopped (or finished) upload -> check again only the rows that were not checked / failed."""
    blocked = _manual_blocked()
    if blocked:
        return blocked
    job = _my_job(job_id)
    if not job:
        return jsonify(error="Job not found."), 404
    if job["state"] in ("QUEUED", "RUNNING"):
        return jsonify(error="This file is still running."), 409
    if job.get("busy"):
        return jsonify(error="Chrome is still closing — try Retry again in a few seconds."), 409
    only = (request.get_json(silent=True) or {}).get("rows")   # row-la Retry -> andha row(s) mattum
    rows = [r for r in job["rows"] if r["status"] in RETRY_STATUSES and (not only or r["no"] in only)]
    if only:   # same PNR rows are checked together on the site -> those come along
        pnrs = {r["pnr"] for r in rows}
        rows = [r for r in job["rows"] if r["status"] in RETRY_STATUSES and r["pnr"] in pnrs]
    if not rows:
        return jsonify(error="Nothing to retry — every row is already checked."), 400
    for r in rows:
        r.update(status="PENDING", error="", step="", checked_at="")
    job["run"] = job.get("run", 0) + 1
    job["start_at"] = None   # Retry = udane check
    job["state"] = "QUEUED"
    job.pop("hidden", None)   # Clear panna file-ai Retry panna thirumba "All files" display-la varum
    job["log"].append(f"{datetime.now():%H:%M:%S}  Retry: checking {len(rows)} row(s) again...")
    threading.Thread(target=run_job, args=(job_id,), daemon=True).start()
    return jsonify(ok=True, count=len(rows), message=f"Retry started for {len(rows)} row(s)")


@app.get("/job/<job_id>/download")
def download(job_id):
    job = _auto_job() if job_id == AUTO_JOB else _all_job() if job_id == ALL_JOB else _my_job(job_id)
    if not job:
        return "Job not found", 404
    out = [[r["no"], r["excel_row"], r["pnr"], r.get("sector", ""), r.get("first_name", ""), r["last_name"], r.get("pax_name", ""),
            r["status"], " | ".join(f"{l['sector']}: {l['label']}" for l in r.get("legs") or []), r["pax_count"], r.get("pnr_status", ""), r.get("checked_with", ""), r["error"],
            r["checked_at"]] for r in job["rows"]]
    wb = Workbook()
    write_sheet(wb.active, ["No", "Excel Row", "PNR", "Sector", "First Name", "Last Name", "Passenger (on site)",
                            "Flown Status", "Leg Status", "Total Pax", "PNR Status", "Checked With", "Error / Note",
                            "Checked At"],
                out, (6, 10, 12, 12, 18, 18, 30, 15, 34, 10, 14, 32, 45, 20), status_idx=7)
    wb.active.title = "Results"
    if job["issues"]:
        write_sheet(wb.create_sheet("Missing or Invalid"), ["Excel Row", "PNR", "Last Name", "Problem"],
                    [[i["excel_row"], i["pnr"], i["last_name"], i["problem"]] for i in job["issues"]],
                    (10, 12, 20, 50))
    return xlsx_response(wb, f"results_{job_id}.xlsx")


@app.get("/master/summary")
def master_summary():
    latest = latest_success()
    counts = {}
    pax = 0
    for r in latest:
        for p in record_passengers(r):
            pax += 1
            counts[p["status"]] = counts.get(p["status"], 0) + 1
    return jsonify(pnrs=len(latest), passengers=pax, counts=counts)


SUCCESS_STATUSES = ("FLOWN", "UN-FLOWN", "PARTIAL", "CONFIRMED")


def latest_success():
    """Latest successful record per PNR + Last Name, newest first."""
    latest = {}
    for r in load_master():     # records are in time order, so later ones overwrite earlier ones
        if r["status"].startswith(SUCCESS_STATUSES):
            latest[(r["pnr"], r["last_name"].upper())] = r
    return sorted(latest.values(), key=lambda r: r["checked_at"], reverse=True)


def record_passengers(r):
    """Passenger list of a master record (older records only have the 'Hello NAME' greeting)."""
    if r.get("passengers"):
        return [{"name": p["name"], "status": p["status"] or "UNKNOWN"} for p in r["passengers"]]
    name = parse_details(r.get("details", ""))["passenger"]
    status = r["status"] if r["status"] in ("FLOWN", "UN-FLOWN") else "UNKNOWN"
    return [{"name": name or r["last_name"].upper(), "status": status}]


def parse_details(details):
    """'Your Itinerary | Hello HARJINDER SINGH | 1 Pax | PNR: | Confirmed' -> dict of common fields."""
    out = {"passenger": "", "pax": "", "booking": ""}
    for part in (p.strip() for p in (details or "").split("|")):
        if part.startswith("Hello "):
            out["passenger"] = part[6:].strip()
        elif re.fullmatch(r"\d+\s*Pax", part, re.I):
            out["pax"] = int(re.match(r"\d+", part).group())
        elif part.lower() in ("confirmed", "cancelled", "canceled", "on hold", "hold"):
            out["booking"] = part.title()
    return out


@app.get("/master/download")
def master_download():
    """One row per PNR + Last Name, latest successful result only, common fields as columns."""
    pax_rows, pnr_rows = [], []
    for r in latest_success():
        d = parse_details(r.get("details", ""))
        pax = record_passengers(r)
        total = r.get("pax_count") or d["pax"] or len(pax)
        for p in pax:
            pax_rows.append([r["pnr"], r["last_name"].upper(), p["name"], p["status"], total,
                             r["status"], r["checked_at"]])
        n_flown = sum(p["status"] == "FLOWN" for p in pax)
        n_unflown = sum(p["status"] == "UN-FLOWN" for p in pax)
        pnr_rows.append([r["pnr"], r["last_name"].upper(), total, n_flown, n_unflown, r["status"], r["checked_at"]])

    wb = Workbook()
    ws = wb.active
    ws.title = "Passengers"
    write_sheet(ws, ["S.No", "PNR", "Last Name", "Passenger Name", "Flown Status", "Total Pax", "PNR Status",
                     "Last Checked"],
                [[i + 1] + row for i, row in enumerate(pax_rows)], (7, 12, 18, 32, 15, 10, 14, 20), status_idx=4)
    write_sheet(wb.create_sheet("PNR Summary"), ["S.No", "PNR", "Last Name", "Total Pax", "Flown", "Un-Flown",
                                                 "PNR Status", "Last Checked"],
                [[i + 1] + row for i, row in enumerate(pnr_rows)], (7, 12, 18, 10, 9, 10, 14, 20), status_idx=6)
    return xlsx_response(wb, f"master_results_{datetime.now():%Y%m%d_%H%M}.xlsx")


@app.get("/sample")
def sample():
    wb = Workbook()
    write_sheet(wb.active, ["S.No", "Passenger", "PNR", "Last Name", "Sector", "Remarks"],
                [[1, "Arun Kumar", "ABC123", "Kumar", "MAA-DEL", ""],
                 [2, "Priya Ravi", "XYZ789", "Ravi", "BLR-BOM", ""]],
                (6, 20, 12, 20, 12, 20))
    return xlsx_response(wb, "sample_pnr_list.xlsx")


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Flown Checker</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg?v=3">
<meta name="color-scheme" content="light">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;700&display=swap" rel="stylesheet">
<style>
 /* Theme = Boarding Pass app-oda theme (BP project-la ellaa app-um ore maadhiri) */
 :root{--bg:var(--c-f4f6fb, #f4f6fb);--card:#fff;--soft:var(--c-f8f9fd, #f8f9fd);--ink:var(--c-0f172a, #0f172a);--ink2:var(--c-334155, #334155);--mute:var(--c-64748b, #64748b);--line:var(--c-e5e8f1, #e5e8f1);--line2:var(--c-d3d8e6, #d3d8e6);
       --pri:#4f46e5;--pri-soft:var(--c-eef0ff, #eef0ff);--grad:linear-gradient(135deg,#4f46e5 0%,#6366f1 45%,#0ea5e9 100%);--green:#10b981;
       --ok:var(--c-047857, #047857);--okbg:var(--c-ecfdf5, #ecfdf5);--okline:var(--c-a7f3d0, #a7f3d0);--warn:var(--c-b45309, #b45309);--warnbg:var(--c-fffbeb, #fffbeb);--warnline:var(--c-fde68a, #fde68a);
       --bad:var(--c-be123c, #be123c);--badbg:var(--c-fff1f3, #fff1f3);--badline:var(--c-fecdd3, #fecdd3);--info:var(--c-2563eb, #2563eb);--infobg:var(--c-eff6ff, #eff6ff);--infoline:var(--c-bfdbfe, #bfdbfe);
       --shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px rgba(15,23,42,.06);--radius:16px;
       --font:"Plus Jakarta Sans",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:"JetBrains Mono",ui-monospace,Consolas,monospace;
       color-scheme:light}
 *{box-sizing:border-box}
 body{margin:0;font:14px/1.5 var(--font);color:var(--ink);padding:18px 24px;
   background:radial-gradient(700px 400px at 0% 0%,rgba(99,102,241,.10),transparent 60%),
              radial-gradient(700px 420px at 100% 100%,rgba(14,165,233,.10),transparent 60%),var(--bg);background-attachment:fixed}
 header{margin:0 0 16px;background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
   box-shadow:var(--shadow);padding:14px 18px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
 .brand{display:flex;align-items:center;gap:12px;min-width:0}
 .logo{width:46px;height:46px;border-radius:13px;display:grid;place-items:center;background:var(--grad);color:#fff;
   box-shadow:0 8px 20px rgba(79,70,229,.3);flex:none}
 .logo svg{width:25px;height:25px;transform:rotate(45deg)}
 header h1{margin:0;font-size:1.35rem;font-weight:800;letter-spacing:-.02em}
 header .m{font-size:.83rem;font-weight:600;color:var(--ok);background:var(--okbg);border:1px solid var(--okline);padding:8px 14px;border-radius:999px}
 main{display:grid;gap:16px}
 .grid{display:grid;grid-template-columns:1fr 1fr;gap:16px} @media(max-width:760px){.grid{grid-template-columns:1fr}}
 .card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:20px;box-shadow:var(--shadow);min-width:0}
 .card h2{margin:0 0 12px;font-size:1rem;font-weight:800}
 label{display:block;font-size:.72rem;color:var(--mute);margin:12px 0 6px;font-weight:700;letter-spacing:.05em;text-transform:uppercase}
 input[type=text],input[type=file],input[type=number]{width:100%;padding:11px 13px;border:1px solid var(--line2);border-radius:11px;
   font:600 .94rem var(--font);color:var(--ink);background:var(--card, #fff);outline:none;transition:.2s}
 input[type=text]::placeholder{color:var(--c-b6bdcc, #b6bdcc);font-weight:500}
 input:focus,select:focus{border-color:var(--pri);box-shadow:0 0 0 4px rgba(79,70,229,.12)}
 button,.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;margin-top:12px;padding:11px 18px;border:0;border-radius:12px;
   background:var(--grad);color:#fff;font:700 .9rem var(--font);cursor:pointer;text-decoration:none;white-space:nowrap;
   box-shadow:0 6px 16px rgba(79,70,229,.28);transition:.2s ease}
 button:hover,.btn:hover{transform:translateY(-1px);box-shadow:0 10px 22px rgba(79,70,229,.35)}
 .btn.green{background:var(--green);box-shadow:0 4px 12px rgba(16,185,129,.3)} .btn.green:hover{background:var(--c-059669, #059669)}
 button.sec,.btn.sec{background:var(--card, #fff);color:var(--ink2);border:1px solid var(--line2);box-shadow:none}
 button.sec:hover,.btn.sec:hover{border-color:var(--pri);color:var(--pri);background:var(--pri-soft)}
 .hint{font-size:.8rem;color:var(--mute);margin-top:10px;line-height:1.5} .hint b{color:var(--ink2)}
 .msg{margin-top:10px;font-size:.84rem;font-weight:600} .msg:empty{display:none}
 .msg.err{color:var(--bad)} .msg.warn{color:var(--warn)}
 .bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between}
 /* Results toolbar (Records page maadhiri): All files, Status dropdown (count), Showing X of Y */
 /* Download Excel = download icon button */
 #dlBtn.dlicon{display:inline-grid;place-items:center;width:38px;height:38px;padding:0;border-radius:12px}
 #dlBtn.dlicon.off{opacity:.45;cursor:not-allowed;box-shadow:none;filter:grayscale(.2);transform:none}
 /* Clear finished = X icon button */
 #clearBtn.xbtn{display:inline-grid;place-items:center;width:38px;height:38px;padding:0;border-radius:12px}
 #clearBtn.xbtn:hover:not(:disabled){border-color:var(--bad);color:var(--bad);background:var(--badbg)}
 #clearBtn.xbtn:disabled{opacity:.45;cursor:not-allowed;border-color:var(--line2);color:var(--mute);background:var(--card)}
 .ftool{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:12px}
 .ftool .stats:empty,.ftool:has(.stats:empty){display:none}
 .sdd{position:relative;flex:none}
 .sdd-btn{display:inline-flex;align-items:center;gap:8px;height:38px;margin:0;padding:0 11px 0 13px;border-radius:12px;border:1px solid var(--line2);background:var(--card);font:700 .8rem var(--font);color:var(--ink2);cursor:pointer;white-space:nowrap;box-shadow:none;transform:none}
 .sdd-btn:hover,.sdd-btn[aria-expanded="true"]{border-color:var(--pri);background:var(--card);color:var(--ink2);box-shadow:none;transform:none}
 .sdd-btn.on,.sdd-btn.on:hover{border-color:var(--pri);background:var(--pri-soft);color:var(--pri)}
 .sdd i{font-style:normal;min-width:22px;padding:1px 6px;border-radius:99px;background:var(--soft);border:1px solid var(--line);color:var(--mute);font-size:.7rem;font-weight:800;text-align:center}
 .sdd-btn.on i{background:var(--card);border-color:var(--pri);color:var(--pri)}
 .sdd-btn .chev{width:14px;height:14px;transition:transform .15s ease}
 .sdd-btn[aria-expanded="true"] .chev{transform:rotate(180deg)}
 .sdd .dot{width:8px;height:8px;border-radius:50%;background:var(--c,#94a3b8);flex:none}
 .sdd-btn .dot{display:none} .sdd-btn.on .dot{display:inline-block}
 .sdd-menu{position:absolute;top:calc(100% + 6px);left:0;z-index:60;display:flex;flex-direction:column;gap:2px;min-width:230px;padding:6px;background:var(--card);border:1px solid var(--line2);border-radius:14px;box-shadow:0 18px 40px rgba(15,23,42,.16)}
 .sdd-menu[hidden]{display:none}
 .sdd-menu button{display:flex;align-items:center;gap:8px;width:100%;margin:0;padding:8px 8px 8px 12px;border:0;border-radius:10px;background:none;font:700 .8rem var(--font);color:var(--ink2);cursor:pointer;text-align:left;box-shadow:none;transform:none}
 .sdd-menu button i{margin-left:auto}
 .sdd-menu button:hover{background:var(--soft);color:var(--ink2);box-shadow:none;transform:none}
 .sdd-menu button.on,.sdd-menu button.on:hover{background:var(--pri-soft);color:var(--pri)}
 .fcount{font-size:.8rem;font-weight:600;color:var(--mute)} .fcount b{color:var(--ink)}
 @media(max-width:600px){.ftool>*{flex:1 1 100%}.sdd-btn{width:100%}.sdd-menu{right:0}}
 .actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap} .actions>*{margin:0}
 .stats{display:flex;gap:8px;flex-wrap:wrap}
 .pill{padding:4px 11px;border-radius:99px;font-size:.74rem;font-weight:700;background:var(--soft);border:1px solid var(--line);color:var(--ink2)}
 .table-wrap{overflow-x:auto;margin-top:12px;max-height:520px;overflow-y:auto;border:1px solid var(--line);border-radius:12px}
 table{width:100%;border-collapse:collapse;font-size:.84rem} th,td{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
 th{background:var(--soft);font-size:.7rem;font-weight:800;color:var(--mute);text-transform:uppercase;letter-spacing:.07em;position:sticky;top:0}
 tbody tr:hover{background:var(--c-fafbff, #fafbff)}
 .st{padding:3px 10px;border-radius:99px;font-weight:700;font-size:.74rem;white-space:nowrap;border:1px solid transparent}
 .s-FLOWN{background:var(--okbg);color:var(--ok);border-color:var(--okline)} .s-UN-FLOWN{background:var(--warnbg);color:var(--warn);border-color:var(--warnline)}
 .s-FAILED,.s-ERROR{background:var(--badbg);color:var(--bad);border-color:var(--badline)} .s-CHECKING{background:var(--infobg);color:var(--info);border-color:var(--infoline)}
 .s-CONFIRMED{background:var(--pri-soft);color:var(--pri);border-color:var(--c-dcdfff, #dcdfff)} .s-PENDING,.s-NOT,.s-UNKNOWN{background:var(--c-f1f5f9, #f1f5f9);color:var(--mute);border-color:var(--c-e2e8f0, #e2e8f0)}
 .s-PARTIAL{background:var(--c-f3e8ff, #f3e8ff);color:var(--c-6b2fa3, #6b2fa3);border-color:var(--c-e9d5ff, #e9d5ff)}
 .legs{display:flex;flex-direction:column;gap:5px} .leg{display:flex;align-items:center;gap:8px;white-space:nowrap}
 .leg b{font-family:var(--mono);font-size:.78rem;color:var(--ink);min-width:64px}
 .pax{display:flex;justify-content:space-between;gap:10px;padding:2px 0;white-space:nowrap}
 .issues{border-color:var(--warnline);background:var(--warnbg)} .issues h2{color:var(--warn)}
 .prob{color:var(--bad);font-weight:700}
 pre{background:var(--c-0f172a, #0f172a);color:var(--c-cbd5e1, #cbd5e1);padding:12px;border-radius:12px;max-height:180px;overflow:auto;font:500 .75rem var(--mono);margin:12px 0 0}
 pre:empty{display:none}
 select{padding:10px 12px;border-radius:11px;border:1px solid var(--line2);font:600 .85rem var(--font);color:var(--ink2);background:var(--card, #fff);max-width:100%;outline:none}
 .info{font-size:.8rem;color:var(--mute);margin-top:6px}
 ::-webkit-scrollbar{width:8px;height:8px} ::-webkit-scrollbar-thumb{background:var(--c-cfd5e3, #cfd5e3);border-radius:99px}
 @media(max-width:600px){body{padding:12px 16px} .card{padding:16px} header h1{font-size:1.1rem}}

/* ===== TeSePr standard header: ellaa app-layum ore height / font size ===== */
header { min-height: 76px; padding: 10px 20px; box-sizing: border-box; align-items: center; }
header .brand { gap: 12px; }
header .logo { width: 46px; height: 46px; border-radius: 13px; flex: none; }
header .logo svg { width: 24px; height: 24px; }
.logo svg.ico { transform: none; width: 24px; height: 24px; color: #fff; }
header h1 { font-family: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         font-size: 1.35rem; font-weight: 800; line-height: 1.2; letter-spacing: -.02em; margin: 0; white-space: nowrap; }
header .tabs a { padding: 8px 12px; font-size: .82rem; }
header .tabs a svg { width: 16px; height: 16px; }
header .m { font-size: .82rem; font-weight: 600; padding: 8px 14px; line-height: 1.3; border-radius: 999px; }
header .actions .btn { margin: 0; padding: 0 16px; height: 38px; font-size: .85rem; }
@media (max-width: 600px) { header h1 { font-size: 1.1rem; } }

/* ===== Responsive: phone / tablet / laptop / big PC ===== */
body > header, body > main { max-width: 1720px; margin-left: auto; margin-right: auto; }
header > *, .bar > *, .actions > *, .grid > * { min-width: 0; }
#jobSel { min-width: 0; text-overflow: ellipsis; }
@media (max-width: 1100px) { th, td { padding: 9px 10px; } }
@media (max-width: 900px) {
  /* Results / issues table -> cards (label : value) */
  .table-wrap { max-height: 70vh; overflow-x: hidden; border: 0; border-radius: 0; }
  .table-wrap table, .table-wrap tbody, .table-wrap tr, .table-wrap td { display: block; width: 100%; }
  .table-wrap thead { display: none; }
  .table-wrap tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 20px; padding: 10px 14px;
                   margin-bottom: 8px; border: 1px solid var(--line); border-radius: 12px; background: var(--card, #fff); }
  .table-wrap td { display: grid; grid-template-columns: 112px minmax(0, 1fr); gap: 2px 10px; align-items: baseline;
                   padding: 6px 0; border-bottom: 1px dashed var(--line); overflow-wrap: anywhere; }
  .table-wrap td > * { grid-column: 2; justify-self: start; }
  .table-wrap td::before { grid-column: 1; font-size: .66rem; font-weight: 800; color: var(--mute); text-transform: uppercase; letter-spacing: .06em; }
  .table-wrap td:empty { display: none; }
  .table-wrap td[colspan] { display: block; grid-column: 1 / -1; border: 0; }
  .table-wrap td[colspan]::before { content: none; }
  .table-wrap .st { white-space: normal; }
  #rows td:nth-child(1)::before { content: "#"; }
  #rows td:nth-child(2)::before { content: "Excel Row"; }
  #rows td:nth-child(3)::before { content: "PNR"; }
  #rows td:nth-child(4)::before { content: "Name (Excel)"; }
  #rows td:nth-child(5)::before { content: "Passenger"; }
  #rows td:nth-child(6)::before { content: "Flown Status"; }
  #rows td:nth-child(7)::before { content: "PNR Status"; }
  #rows td:nth-child(8)::before { content: "Error / Note"; }
  #rows td:nth-child(8) { grid-column: 1 / -1; }
  #issueRows td:nth-child(1)::before { content: "Excel Row"; }
  #issueRows td:nth-child(2)::before { content: "PNR"; }
  #issueRows td:nth-child(3)::before { content: "Last Name"; }
  #issueRows td:nth-child(4)::before { content: "Problem"; }
  .issues .table-wrap tr { background: var(--card, #fff); }
  .bar { flex-direction: column; align-items: stretch; }
  .bar .actions > * { flex: 1 1 auto; min-height: 42px; }
  .bar #jobSel { flex: 1 1 100%; width: 100%; }
}
@media (max-width: 760px) {
  body { padding: 10px; }
  main, .grid { gap: 10px; }
  header { padding: 12px 14px; min-height: 0; margin-bottom: 10px; gap: 10px; }
  header .brand { width: 100%; }
  header .logo { width: 40px; height: 40px; border-radius: 12px; }
  header .logo svg, .logo svg.ico { width: 21px; height: 21px; }
  header h1 { white-space: normal; font-size: 1.15rem; }
  header > .actions { width: 100%; }
  header .m { flex: 1 1 100%; text-align: center; }
  header .actions .btn { flex: 1 1 auto; height: 42px; }
  .card { padding: 14px; }
  #single button, #bulk button, #bulk .btn { width: 100%; min-height: 44px; }
  #bulk .btn.sec { margin-top: 8px; }
  input[type=file] { padding: 9px 10px; font-size: .85rem; }
  .table-wrap tr { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); column-gap: 12px; padding: 8px 12px; }
  .table-wrap td { grid-column: 1 / -1; grid-template-columns: 104px minmax(0, 1fr); }
  #rows td:nth-child(-n+2) { grid-column: auto; grid-template-columns: auto minmax(0, 1fr); }
  .pax { white-space: normal; }
}

/* ===== Manual | Automatic switch + Automatic queue (Boarding Pass page maadhiri) ===== */
[hidden] { display: none !important; }
header .hsw { margin: 0; }
header .qsearch { margin: 0 0 0 auto; width: 340px; max-width: 100%; }
header .qs-box, header .qs-btn { height: 38px; }
@media (max-width: 760px) { header .qsearch { width: 100%; margin: 0; order: 5; } }
@media (max-width: 760px) { header .hsw { flex: 1 1 100%; } }
.modebar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 14px 20px; }
.modebar h2 { margin: 0; }
.seg { display: inline-flex; gap: 4px; padding: 4px; border-radius: 13px; background: var(--soft); border: 1px solid var(--line); }
.seg button { margin: 0; padding: 8px 20px; border-radius: 10px; background: transparent; color: var(--mute); box-shadow: none; font-size: .86rem; }
.seg button:hover { transform: none; box-shadow: none; color: var(--pri); }
.seg button.on { background: var(--grad); color: #fff; box-shadow: 0 4px 12px rgba(79,70,229,.28); }
.seg button.off { opacity: .45; cursor: not-allowed; color: var(--mute); }
.seg button svg { width: 14px; height: 14px; }
#manualView { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: 16px; align-items: start; }
.side, .mainc { display: grid; gap: 16px; min-width: 0; }
.utabs { display: flex; width: 100%; background: var(--card); box-shadow: var(--shadow); }
.utabs button { flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 7px; padding: 10px 12px; }
.card h2.ut { display: flex; align-items: center; gap: 9px; }
.ut .ui { width: 26px; height: 26px; border-radius: 8px; background: var(--grad); color: #fff; display: grid; place-items: center; flex: none; }
.ut .ui svg { width: 14px; height: 14px; }
.drop { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; text-align: center; cursor: pointer;
        margin: 0; padding: 26px 14px; border: 2px dashed var(--c-c7cdf5, #c7cdf5); border-radius: 14px; background: var(--c-fafaff, #fafaff); text-transform: none;
        letter-spacing: 0; transition: .2s; }
.drop:hover, .drop.over { border-color: var(--pri); background: var(--pri-soft); }
.drop input { display: none; }
.drop .dic { width: 52px; height: 52px; border-radius: 14px; display: grid; place-items: center; background: var(--okbg); color: var(--ok);
             border: 1px solid var(--okline); margin-bottom: 8px; }
.drop .dic svg { width: 26px; height: 26px; }
.drop b { color: var(--ink); font-size: .95rem; overflow-wrap: anywhere; }
.drop small { color: var(--mute); font-size: .8rem; font-weight: 500; }
.drop.has { border-style: solid; border-color: var(--okline); background: var(--okbg); }
#bulk button[type=submit], #single button[type=submit] { width: 100%; min-height: 44px; margin-top: 16px; display: inline-flex; align-items: center; justify-content: center; gap: 8px; }
#bulk button[disabled] { background: var(--c-e5e8f1, #e5e8f1); color: var(--c-94a3b8, #94a3b8); box-shadow: none; cursor: not-allowed; transform: none; }
.dl { display: inline-flex; align-items: center; gap: 6px; margin-top: 14px; color: var(--pri); font-weight: 600; font-size: .86rem; text-decoration: none; }
.dl:hover { text-decoration: underline; }
.dl svg { width: 14px; height: 14px; }
@media (max-width: 1000px) { #manualView { grid-template-columns: 1fr; } }
.astats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.astat { min-width: 0; padding: 14px 16px; border-radius: 14px; border: 1px solid var(--line); background: var(--soft); display: flex; align-items: center; gap: 12px; }
.astat .si { width: 40px; height: 40px; border-radius: 11px; display: grid; place-items: center; flex: none; }
.astat .si svg { width: 20px; height: 20px; }
.astat .n { font-size: 1.6rem; font-weight: 800; line-height: 1; font-variant-numeric: tabular-nums; }
.astat .l { font-size: .7rem; color: var(--mute); font-weight: 700; text-transform: uppercase; letter-spacing: .06em; margin-top: 4px; }
.astat.t .si { background: var(--pri-soft); color: var(--pri); } .astat.t .n { color: var(--ink); }
.astat.ok .si { background: var(--okbg); color: var(--ok); } .astat.ok .n { color: var(--ok); }
.astat.warn .si { background: var(--warnbg); color: var(--warn); } .astat.warn .n { color: var(--warn); }
.astat.err .si { background: var(--badbg); color: var(--bad); } .astat.err .n { color: var(--bad); }
.aprog { display: flex; align-items: center; gap: 12px; margin: 16px 0 14px; }
.aprog .track { flex: 1; height: 8px; border-radius: 99px; background: var(--c-eceff6, #eceff6); overflow: hidden; }
.aprog .track i { display: block; height: 100%; width: 0; border-radius: inherit; background: var(--grad); transition: width .6s ease; }
.aprog .pct { font-size: .85rem; font-weight: 800; color: var(--ink2); min-width: 44px; text-align: right; font-variant-numeric: tabular-nums; }
.ahead { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.ahead h2 { margin: 0; }
.apill { font-size: .74rem; font-weight: 700; padding: 4px 10px; border-radius: 999px; color: var(--warn); background: var(--warnbg); border: 1px solid var(--warnline); white-space: nowrap; }
.apill.zero { color: var(--mute); background: var(--soft); border-color: var(--line); }
.astat[data-f] { cursor: pointer; transition: border-color .15s, background .15s, box-shadow .15s; }
.astat[data-f]:hover { border-color: var(--c-c7d2fe, #c7d2fe); }
.astat[data-f].on { background: var(--card, #fff); border-color: var(--pri); box-shadow: 0 0 0 1px var(--pri); }
.arow.ahead { padding-top: 0; padding-bottom: 4px; border: 0 !important; background: none !important; box-shadow: none !important;
              font-size: .68rem; font-weight: 800; color: var(--mute); text-transform: uppercase; letter-spacing: .06em; }
  .qsearch { display: flex; align-items: center; gap: 8px; margin: 10px 0 12px; max-width: 520px; }
.qs-box { flex: 1; display: flex; align-items: center; gap: 8px; padding: 0 6px 0 12px; height: 40px; border-radius: 12px;
          background: var(--card, #fff); border: 1px solid var(--line-strong, var(--line2, #d3d8e6)); transition: .15s; min-width: 0; }
.qs-box:focus-within { border-color: var(--accent, var(--pri, #4f46e5)); box-shadow: 0 0 0 3px rgba(79, 70, 229, .12); }
.qs-box svg { width: 16px; height: 16px; flex: none; color: var(--muted, var(--mute, #64748b)); }
.qs-box input { flex: 1; min-width: 0; border: 0 !important; outline: 0; background: transparent !important; box-shadow: none !important;
                padding: 0 !important; margin: 0; height: 100%; font: 600 .88rem var(--font); color: var(--text, var(--ink, #0f172a)); }
.qs-box input::-webkit-search-cancel-button { display: none; }
.qs-x { border: 0; background: var(--soft, #f8f9fd); color: var(--muted, var(--mute, #64748b)); width: 26px; height: 26px; border-radius: 8px;
        font-size: 1.1rem; line-height: 1; cursor: pointer; padding: 0; margin: 0; box-shadow: none; }
.qs-x:hover { color: var(--text, var(--ink, #0f172a)); transform: none; }
.qs-btn { height: 40px; padding: 0 18px !important; margin: 0 !important; border: 0; border-radius: 12px; cursor: pointer; font: 700 .86rem var(--font);
          color: #fff; background: var(--grad); box-shadow: 0 4px 12px rgba(79, 70, 229, .25); }
.qs-btn:disabled { background: var(--soft, #eef0f6) !important; color: var(--faint, #94a3b8) !important; box-shadow: none !important;
                   cursor: not-allowed; transform: none !important; border: 1px solid var(--line, #e5e8f1); }
.qs-note { font-size: .8rem; color: var(--muted, var(--mute, #64748b)); margin: -4px 0 10px; }
.qs-note b { color: var(--text, var(--ink, #0f172a)); }
@media (max-width: 640px) { .qsearch { max-width: none; } .qs-box input { font-size: 16px; } }
.arow .fl, .arow .chk { min-width: 0; }
.live { display: flex; align-items: center; gap: 7px; margin-top: 5px; font-size: .76rem; font-weight: 700; color: var(--info);
        line-height: 1.35; }
.live i { width: 8px; height: 8px; border-radius: 50%; background: var(--info); flex: none; animation: live-pulse 1s ease-in-out infinite; }
@keyframes live-pulse { 50% { opacity: .3; transform: scale(.7); } }
.arow .nm2 { font-size: .84rem; color: var(--ink2); font-weight: 600; }
.arow .nm2 b { font-family: var(--mono); color: var(--ink); letter-spacing: .04em; }
.arow .muted { color: var(--mute); font-size: .8rem; }
.arow .when { display: inline-flex; align-items: center; gap: 8px; padding: 6px 10px; border-radius: 10px;
              background: var(--soft); border: 1px solid var(--line); }
.arow .when svg { width: 16px; height: 16px; color: var(--ok); flex: none; }
.arow .when.due svg { color: var(--warn); }
.arow .when small { display: block; font-size: .62rem; font-weight: 800; color: var(--mute); text-transform: uppercase; letter-spacing: .06em; }
.arow .when b { display: block; font-size: .8rem; color: var(--ink); white-space: nowrap; }
.arow.stopped { border-left-color: #94a3b8; }
/* Manual results: Retry next to the status (Web Checkin maadhiri) */
.rbtn { display: inline-flex; align-items: center; gap: 5px; margin-left: 6px; padding: 3px 10px; border-radius: 999px; box-shadow: none;
        border: 1px solid var(--c-c7d2fe, #c6def3); background: var(--c-eef0ff, #e9f2fb); color: var(--b1d, #2f5596); font: 700 .72rem inherit;
        font-family: inherit; cursor: pointer; vertical-align: middle; transition: .15s ease; }
.rbtn:hover { background: var(--pri, #3b6fb6); color: #fff; border-color: var(--pri, #3b6fb6); }
.rbtn:disabled { opacity: .6; cursor: default; }
.rbtn svg { width: 12px; height: 12px; }
.why { margin-top: 4px; font-size: .76rem; font-weight: 600; color: var(--bad, #be123c); }
.arow .aretry { display: inline-flex; align-items: center; gap: 5px; padding: 4px 10px; border-radius: 8px; font: 700 .74rem var(--font, inherit);
                border: 1px solid var(--line2, #cbd5e1); background: var(--card, #fff); color: var(--ink2, #334155); cursor: pointer; box-shadow: none; }
.arow .aretry:hover { border-color: var(--pri, #3b6fb6); color: var(--pri, #3b6fb6); background: var(--pri-soft, #eef4ff); }
.arow .aretry:disabled { opacity: .6; cursor: default; }
.arow .aretry svg { width: 12px; height: 12px; }
.arow { display: grid; grid-template-columns: 32px 92px minmax(130px, .9fr) minmax(0, 1fr) minmax(0, 1fr) minmax(160px, 1fr); gap: 0 14px; align-items: center;
        padding: 12px 16px; margin-bottom: 8px; border-radius: 12px; background: var(--card, #fff); border: 1px solid var(--line);
        border-left: 4px solid var(--line2); transition: background .2s, box-shadow .2s; }
.arow:hover { background: var(--c-fafbff, #fafbff); box-shadow: 0 4px 14px rgba(15,23,42,.06); }
.arow.success { border-left-color: #10b981; } .arow.pending { border-left-color: #f59e0b; } .arow.failed { border-left-color: #f43f5e; }
.arow .idx { color: var(--c-94a3b8, #94a3b8); font-weight: 700; padding-top: 1px; }
.arow .pnr { font-family: var(--mono); font-weight: 700; letter-spacing: .06em; color: var(--ink); padding-top: 1px; }
.arow .who { min-width: 0; }
.arow .nm { font-weight: 700; color: var(--ink); overflow-wrap: anywhere; }
.arow .trip { font-size: .78rem; color: var(--mute); font-weight: 600; margin-top: 2px; overflow-wrap: anywhere; }
.arow .trip b { font-family: var(--mono); color: var(--ink2); letter-spacing: .04em; }
.arow .stc { min-width: 0; display: flex; flex-direction: column; align-items: flex-start; gap: 5px; }
.arow .note { font-size: .78rem; color: var(--mute); font-weight: 500; line-height: 1.45; overflow-wrap: anywhere; }
.arow.failed .note { color: var(--bad); }
.st.a-success { background: var(--okbg); color: var(--ok); border-color: var(--okline); }
.st.a-pending { background: var(--warnbg); color: var(--warn); border-color: var(--warnline); }
.st.a-failed { background: var(--badbg); color: var(--bad); border-color: var(--badline); }
.arow .legs { margin-top: 2px; }
.aempty { text-align: center; padding: 36px 16px; color: var(--mute); font-weight: 600; }
.aempty .ic { width: 52px; height: 52px; margin: 0 auto 10px; border-radius: 15px; display: grid; place-items: center; background: var(--pri-soft); color: var(--pri); }
.aempty .ic svg { width: 26px; height: 26px; }
@media (max-width: 900px) {
  .astats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 760px) {
  #manualView { gap: 10px; }
  .modebar { padding: 12px 14px; }
  .modebar .seg { flex: 1 1 100%; }
  .seg button { flex: 1; min-height: 40px; }
  .astats { gap: 8px; }
  .astat { padding: 10px; gap: 10px; }
  .astat .si { width: 34px; height: 34px; border-radius: 10px; }
  .astat .si svg { width: 18px; height: 18px; }
  .astat .n { font-size: 1.35rem; }
  .astat .l { font-size: .64rem; letter-spacing: .04em; }
  .aprog { margin: 12px 0; }
  .arow { grid-template-columns: auto minmax(0, 1fr); gap: 6px 10px; padding: 10px 12px; }
  .arow.ahead { display: none; }
  .arow .who, .arow .fl, .arow .chk, .arow .stc { grid-column: 1 / -1; }
  .arow .stc { padding-top: 8px; border-top: 1px dashed var(--line); }
}
</style></head><body>
<header>
 <div class="brand">
  <h1>Flown / Un-Flown Checker</h1>
 </div>
 <form class="qsearch" id="hSearch" autocomplete="off" role="search"><span class="qs-box"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><input type="search" placeholder="Search by PNR or name" aria-label="Search by PNR or name"><button type="button" class="qs-x" title="Clear" aria-label="Clear" hidden>&times;</button></span><button type="submit" class="qs-btn" disabled>Search</button></form>
 <div class="seg hsw" id="modeSw" role="tablist">
  <button type="button" data-mode="manual">Manual</button>
  <button type="button" data-mode="auto">Automatic</button>
 </div>
</header>
<main>

 <section class="card" id="autoView" hidden>
  <div class="astats">
   <div class="astat t on" data-f="all" role="button" tabindex="0"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18"/></svg></div><div><div class="n" id="aTotal">0</div><div class="l">Total</div></div></div>
   <div class="astat ok" data-f="success" role="button" tabindex="0"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="m5 12 5 5L20 7"/></svg></div><div><div class="n" id="aFlown">0</div><div class="l">Flown</div></div></div>
   <div class="astat warn" data-f="pending" role="button" tabindex="0"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></div><div><div class="n" id="aPend">0</div><div class="l">Pending</div></div></div>
   <div class="astat err" data-f="failed" role="button" tabindex="0"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg></div><div><div class="n" id="aFail">0</div><div class="l">Un-Flown / Failed</div></div></div>
  </div>
  <div class="aprog"><div class="track"><i id="aBar"></i></div><span class="pct" id="aPct">0%</span></div>
  <div class="ahead"><h2>Automatic Queue</h2><span class="apill zero" id="aPill">0 pending</span></div>
  <div class="qs-note" id="asNote" hidden></div>
  <div class="msg err" id="aErr"></div>
  <div id="aList"></div>
 </section>

 <div id="manualView" hidden>
 <aside class="side">
  <div class="seg utabs" id="upTabs">
   <button type="button" data-up="bulk" class="on"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13l4 4M13 13l-4 4"/></svg>Bulk Upload</button>
   <button type="button" data-up="single"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>Single Upload</button>
  </div>
  <form class="card" id="single" hidden>
   <h2 class="ut"><span class="ui"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg></span>Single PNR Check</h2>
   <label>PNR</label><input type="text" name="pnr" maxlength="6" required style="text-transform:uppercase" placeholder="e.g. ABC123">
   <label>Last Name</label><input type="text" name="last_name" required placeholder="e.g. Kumar">
   <label>Sector <span style="text-transform:none;font-weight:600">(optional)</span></label><input type="text" name="sector" maxlength="12" style="text-transform:uppercase" placeholder="e.g. AMD-MAA">
   <button type="submit">Check</button>
   <div class="msg" id="singleMsg"></div>
  </form>
  <form class="card" id="bulk">
   <h2 class="ut"><span class="ui"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg></span>Upload Excel</h2>
   <label class="drop" id="drop">
    <input type="file" name="file" accept=".xlsx,.xlsm" id="fileIn">
    <span class="dic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13l4 4M13 13l-4 4"/></svg></span>
    <b id="dropName">Drop your Excel file here</b>
    <small id="dropSub">or click to browse · .xlsx</small>
   </label>
   <button type="submit" id="bulkBtn" disabled><svg viewBox="0 0 24 24" fill="currentColor" width="12" height="12"><path d="M7 5v14l12-7z"/></svg> Upload &amp; Check All</button>
   <a class="dl" href="/sample"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>Download sample Excel</a>
   <div class="msg" id="bulkMsg"></div>
  </form>
 </aside>
 <div class="mainc">

 <section class="card">
  <div class="bar">
   <h2 style="margin:0">Results</h2>
   <div class="actions">
    <button class="sec" id="stopBtn">Stop</button>
    <button class="sec" id="retryBtn" hidden title="Check again the rows that were stopped / not checked / failed"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-2px;margin-right:6px"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>Retry</button>
    <div class="sdd" id="stDd"><button type="button" class="sdd-btn" id="stBtn" aria-haspopup="listbox" aria-expanded="false" title="Show one status"><span class="dot"></span><span id="stTxt">Any status</span><i id="stN">0</i><svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
    <div class="sdd-menu" id="stMenu" role="listbox" aria-label="Status" hidden></div></div><select id="jobSel" style="width:auto;min-width:220px;height:38px"></select><a class="btn dlicon" id="dlBtn" title="Choose a file to download" aria-label="Choose a file to download"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11m0 0 4.5-4.5M12 15l-4.5-4.5"/><path d="M5 19h14"/></svg></a><button class="sec xbtn" id="clearBtn" type="button" title="Clear finished files (Done / Stopped) from this list — results stay in Records" aria-label="Clear finished files"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
   </div>
  </div>
  <div class="ftool">   <!-- Records page maadhiri: All files (left), Status dropdown, count -->
   <span class="stats" id="stats"></span>
  </div>
  <div class="qs-note" id="fsNote" hidden></div>
  <div class="info" id="jobInfo"></div>
  <div class="table-wrap"><table>
   <thead><tr><th>#</th><th>Excel Row</th><th>PNR</th><th>Sector</th><th>Name (Excel)</th><th>Passenger (on site)</th><th>Flown Status</th><th>PNR Status</th><th>Error / Note</th></tr></thead>
   <tbody id="rows"><tr><td colspan="8" class="hint">No checks yet.</td></tr></tbody>
  </table></div>
  <pre id="log"></pre>
 </section>

 <section class="card issues" id="issuesCard" hidden>
  <h2 id="issuesTitle">Rows with missing or invalid data (not checked)</h2>
  <div class="hint" style="margin-top:0">Fix these rows in your Excel and upload again.</div>
  <div class="table-wrap"><table>
   <thead><tr><th>Excel Row</th><th>PNR</th><th>Last Name</th><th>Problem</th></tr></thead>
   <tbody id="issueRows"></tbody>
  </table></div>
 </section>
 </div>
 </div>
</main>
<script>
let current = null, timer = null;
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const key = s => s.startsWith("CONFIRMED") ? "CONFIRMED" : s.startsWith("NOT") ? "NOT" : s;
const blank = v => v ? esc(v) : '<span class="prob">(missing)</span>';

// Messages = popup at the TOP of the screen, goes away by itself (success 3 s, problem 6 s). kind: ok | err | warn
function popup(text, kind) {
  kind = kind === "err" || kind === "warn" ? kind : "ok";
  if (!document.getElementById("topPopCss")) {
    const st = document.createElement("style"); st.id = "topPopCss";
    st.textContent = `
      #okPopup { position: fixed; left: 50%; top: 22px; bottom: auto; z-index: 2147482000; display: flex; align-items: center; gap: 10px;
                 max-width: min(560px, calc(100vw - 24px)); padding: 12px 20px 12px 14px; border-radius: 14px; background: #0f5132; color: #fff;
                 font: 700 .92rem var(--font, system-ui, sans-serif); line-height: 1.4; box-shadow: 0 14px 34px rgba(15, 23, 42, .28);
                 transform: translate(-50%, -30px); opacity: 0; pointer-events: none; transition: transform .25s ease, opacity .25s ease; }
      #okPopup.show { transform: translate(-50%, 0); opacity: 1; }
      #okPopup svg { flex: none; width: 18px; height: 18px; padding: 4px; border-radius: 50%; background: #22c55e; box-sizing: content-box; }
      #okPopup.err { background: #9f1239; } #okPopup.err svg { background: #f43f5e; }
      #okPopup.warn { background: #92400e; } #okPopup.warn svg { background: #f59e0b; }`;
    document.head.appendChild(st);
  }
  let el = document.getElementById("okPopup");
  if (!el) { el = document.createElement("div"); el.id = "okPopup"; el.setAttribute("role", "status"); el.setAttribute("aria-live", "polite"); document.body.appendChild(el); }
  const ICON = { ok: '<path d="m5 12 5 5L20 7"/>', err: '<path d="M18 6 6 18M6 6l12 12"/>', warn: '<path d="M12 7v6M12 17h.01"/>' };
  el.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">' + ICON[kind] + '</svg><span></span>';
  el.lastChild.textContent = text;
  el.className = kind; void el.offsetWidth; el.classList.add("show");
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), kind === "ok" ? 3000 : 6000);
}
async function post(url, body, msgEl){   // upload box-la message illa -> mela popup
  if (msgEl) { msgEl.className = "msg"; msgEl.textContent = ""; }
  let r, j;
  try { r = await fetch(url, {method:"POST", body}); j = await r.json(); }
  catch(e){ popup("Server not reachable.", "err"); return; }
  if (!r.ok){ popup(j.error || "Upload failed", "err"); return; }
  if (j.count !== undefined && j.issues)
    popup(`Uploaded — ${j.issues} row(s) have missing or invalid data, see the list below.`, "warn");
  else popup("Uploaded successfully");
  await loadJobs(); select(j.id);
}
$("#single").onsubmit = e => { e.preventDefault(); post("/check", new FormData(e.target), $("#singleMsg")); };
$("#bulk").onsubmit = e => { e.preventDefault(); if (!$("#fileIn").files.length) return; post("/upload", new FormData(e.target), $("#bulkMsg")); };
document.querySelectorAll("#upTabs button").forEach(b => b.onclick = () => {
  document.querySelectorAll("#upTabs button").forEach(x => x.classList.toggle("on", x === b));
  $("#bulk").hidden = b.dataset.up !== "bulk"; $("#single").hidden = b.dataset.up !== "single";
});
function showFile() {
  const f = $("#fileIn").files[0];
  $("#drop").classList.toggle("has", !!f);
  $("#dropName").textContent = f ? f.name : "Drop your Excel file here";
  $("#dropSub").textContent = f ? "Click to change file" : "or click to browse · .xlsx";
  $("#bulkBtn").disabled = !f;
}
$("#fileIn").onchange = showFile;
["dragenter", "dragover"].forEach(ev => $("#drop").addEventListener(ev, e => { e.preventDefault(); $("#drop").classList.add("over"); }));
["dragleave", "drop"].forEach(ev => $("#drop").addEventListener(ev, e => { e.preventDefault(); $("#drop").classList.remove("over"); }));
$("#drop").addEventListener("drop", e => { if (e.dataTransfer.files.length) { $("#fileIn").files = e.dataTransfer.files; showFile(); } });
// Stop -> "Stop this?" popup: Continue to Run = nothing changes, Confirm Stop = stop. -> Promise<true | false>
function askStop(text, title, opt) {   // opt: {ok, cancel, icon: "x"} - Clear finished popup-um idhe
  if (!document.getElementById("askStopCss")) {
    const st = document.createElement("style"); st.id = "askStopCss";
    st.textContent = `
      #askStop { position: fixed; inset: 0; z-index: 2147483000; display: flex; align-items: center; justify-content: center; padding: 16px;
                 background: rgba(15, 23, 42, .45); backdrop-filter: blur(3px); opacity: 0; transition: opacity .15s ease; }
      #askStop.show { opacity: 1; }
      #askStop .as-box { width: min(420px, 100%); background: var(--card, #fff); color: var(--text, #0f172a); border-radius: 18px; padding: 26px 24px 20px;
                         text-align: center; box-shadow: 0 24px 60px rgba(15, 23, 42, .3); font-family: var(--font, system-ui, sans-serif);
                         transform: translateY(10px) scale(.98); transition: transform .15s ease; }
      #askStop.show .as-box { transform: none; }
      #askStop .as-ic { width: 56px; height: 56px; margin: 0 auto 14px; border-radius: 50%; display: grid; place-items: center; color: #dc2626; background: #fef2f2; }
      #askStop .as-ic svg { width: 24px; height: 24px; }
      #askStop h3 { margin: 0 0 6px; font-size: 1.15rem; font-weight: 800; }
      #askStop p { margin: 0 0 20px; color: var(--muted, #64748b); font-size: .9rem; line-height: 1.5; word-break: break-word; }
      #askStop .as-btns { display: flex; gap: 10px; }
      #askStop button { flex: 1; padding: 11px 14px; border-radius: 11px; font: 700 .92rem var(--font, system-ui, sans-serif); cursor: pointer; }
      #askStop .as-go { border: 1px solid var(--line-strong, #cbd5e1); background: var(--card, #fff); color: var(--text, #0f172a); }
      #askStop .as-go:hover { border-color: var(--accent, #3b6fb6); color: var(--accent, #3b6fb6); }
      #askStop .as-stop { border: 0; background: #dc2626; color: #fff; }
      #askStop .as-stop:hover { background: #b91c1c; }`;
    document.head.appendChild(st);
  }
  const old = document.getElementById("askStop"); if (old) old.remove();
  return new Promise((resolve) => {
    const box = document.createElement("div"); box.id = "askStop"; box.setAttribute("role", "alertdialog"); box.setAttribute("aria-modal", "true");
    opt = opt || {};
    box.innerHTML = `<div class="as-box"><div class="as-ic">${opt.icon === "x" ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg>' : '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>'}</div>
      <h3></h3><p></p><div class="as-btns"><button type="button" class="as-go">${opt.cancel || "Continue to Run"}</button><button type="button" class="as-stop">${opt.ok || "Confirm Stop"}</button></div></div>`;
    box.querySelector("h3").textContent = title || "Stop this?";
    box.querySelector("p").textContent = text || "";
    const done = (yes) => { document.removeEventListener("keydown", key, true); box.classList.remove("show"); setTimeout(() => box.remove(), 150); resolve(yes); };
    const key = (e) => { if (e.key === "Escape") { e.preventDefault(); done(false); } };
    box.querySelector(".as-go").onclick = () => done(false);
    box.querySelector(".as-stop").onclick = () => done(true);
    box.addEventListener("click", (e) => { if (e.target === box) done(false); });   // outside = Continue to Run
    document.addEventListener("keydown", key, true);
    document.body.appendChild(box);
    requestAnimationFrame(() => box.classList.add("show"));
    box.querySelector(".as-go").focus();
  });
}
$("#stopBtn").onclick = async () => {
  if (!current) return;
  if (!(await askStop("The Flown check that is running now will stop. Rows not checked yet stay unchecked.", "Stop the Flown check?"))) return;   // Continue to Run = nothing
  $("#stopBtn").disabled = true;
  try {
    const r = await fetch(`/job/${current}/stop`, {method:"POST"});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Could not stop");
    popup("Flown check stopped");
  } catch (e) { popup(e.message || "Server not reachable.", "err"); }
  finally { $("#stopBtn").disabled = false; poll(); }
};
// Retry: Stop panna (illa fail aana) rows-ai mattum thirumba check pannum
$("#retryBtn").onclick = async () => {
  if (!current || current === "auto") return;
  const b = $("#retryBtn"); b.disabled = true;
  try {
    const r = await fetch(`/job/${current}/retry`, {method: "POST"});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Could not retry");
    popup(j.message || "Retry started");
    select(current); loadJobs();
  } catch (e) { popup(e.message, "err"); }
  finally { b.disabled = false; }
};
$("#jobSel").onchange = e => select(e.target.value);

// Clear finished: Done / Stopped files list-la irundhu poidum (Web Checkin page maadhiri)
$("#clearBtn").onclick = async () => {
  if (!(await askStop("Finished files (Done / Stopped) will be removed from this list. Their results stay in Records.", "Do you want to clear?", {ok: "Confirm", cancel: "Cancel", icon: "x"}))) return;   // Cancel = onnum maaradhu
  const b = $("#clearBtn"); b.disabled = true;
  try {
    const r = await fetch("/jobs/clear", {method: "POST"});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Could not clear");
    popup(j.message || "Cleared", j.count ? "ok" : "warn");
    if (j.count) {
      clearInterval(timer); current = null;
      const jobs = await (await fetch("/jobs")).json();
      if (jobs.length) loadJobs(); else location.reload();   // list kaali -> page fresh
    }
  } catch (e) { popup(e.message || "Server not reachable.", "err"); }
  finally { loadJobs(); }   // X enable / disable list-ai paarthu
};
async function loadJobs(){
  // Automatic checks: Automatic tab-la thaan (Manual dropdown-la illa)
  const jobs = (await (await fetch("/jobs")).json()).filter(j => j.id !== "auto");
  if (current === "auto") current = null;
  $("#clearBtn").disabled = !jobs.some(j => j.state === "DONE" || j.state === "STOPPED");   // clear panna onnum illana X off
  $("#jobSel").innerHTML = `<option value="all">All files</option>` + jobs.map(j => j.id === "auto"
      ? `<option value="auto">Automatic checks (after departure) · ${j.count} passenger${j.count === 1 ? "" : "s"}</option>`
      : `<option value="${j.id}">${j.created} · ${esc(j.source)} · ${j.count} rows · ${j.state}</option>`).join("");
  if (current) $("#jobSel").value = current;
  else select("all");   // default: All files
}
async function loadMaster(){
  try {
    const m = await (await fetch("/master/summary")).json();
    const f = m.counts["FLOWN"] || 0, u = m.counts["UN-FLOWN"] || 0;
    if ($("#masterInfo")) $("#masterInfo").textContent = `Master: ${m.pnrs} PNRs · ${m.passengers} passengers · Flown ${f} · Un-Flown ${u}`;
  } catch(e){}
}
// ---- Status dropdown (Records page maadhiri): Any status / Flown / Not Checked / Un-Flown ... with count
let fStatus = "";
const ST_C = {"FLOWN": "#10b981", "UN-FLOWN": "#f59e0b", "PARTIAL": "#f59e0b", "NOT CHECKED": "#94a3b8", "NOT FOUND": "#94a3b8",
              "ERROR": "#f43f5e", "FAILED": "#f43f5e", "PENDING": "#3b82f6", "CHECKING": "#3b82f6"};
const stLabel = s => String(s || "").toLowerCase().replace(/(^|[\s-])[a-z]/g, m => m.toUpperCase());
function paintStatus(rows){
  const c = {}; rows.forEach(r => c[r.status] = (c[r.status] || 0) + 1);
  if (fStatus && !c[fStatus]) fStatus = "";
  const b = $("#stBtn");
  b.classList.toggle("on", !!fStatus);
  b.style.setProperty("--c", ST_C[fStatus] || "#94a3b8");
  $("#stTxt").textContent = fStatus ? stLabel(fStatus) : "Any status";
  $("#stN").textContent = fStatus ? c[fStatus] : rows.length;
  if (!$("#stMenu").hidden) return;   // open-aa irukkumbodhu rebuild venaam
  $("#stMenu").innerHTML = `<button type="button" data-v=""${fStatus ? "" : ' class="on"'}>Any status <i>${rows.length}</i></button>`
    + Object.entries(c).map(([k, v]) => `<button type="button" data-v="${esc(k)}"${k === fStatus ? ' class="on"' : ""} style="--c:${ST_C[k] || "#94a3b8"}"><span class="dot"></span>${esc(stLabel(k))} <i>${v}</i></button>`).join("");
}
function stClose(){ $("#stMenu").hidden = true; $("#stBtn").setAttribute("aria-expanded", "false"); }
$("#stBtn").onclick = () => { const m = $("#stMenu"); m.hidden = !m.hidden; $("#stBtn").setAttribute("aria-expanded", String(!m.hidden)); };
$("#stMenu").addEventListener("click", e => { const b = e.target.closest("[data-v]"); if (!b) return; fStatus = b.dataset.v; stClose(); poll(); });
document.addEventListener("click", e => { if (!$("#stMenu").hidden && !e.composedPath().includes($("#stDd"))) stClose(); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("#stMenu").hidden) { stClose(); $("#stBtn").focus(); } });
// Download: oru file choose panna mattum (All files-la off)
function setDl(id){ const d = $("#dlBtn"), on = !!id && id !== "all";
  if (on) d.href = `/job/${id}/download`; else d.removeAttribute("href");
  d.classList.toggle("off", !on); d.setAttribute("aria-disabled", on ? "false" : "true");
  d.title = on ? "Download Excel of this file" : "Choose a file to download"; d.setAttribute("aria-label", d.title); }
$("#dlBtn").addEventListener("click", e => { if ($("#dlBtn").classList.contains("off")) e.preventDefault(); });
function select(id){ current = id; fStatus = ""; stClose(); $("#jobSel").value = id; setDl(id); clearInterval(timer); poll();
  timer = setInterval(poll, id === "auto" ? 15000 : id === "all" ? 3000 : 2000); }

// ---- Search bar: type -> Search (button empty-aa irundhaa disabled); X / empty -> ellaam
function makeSearch(id, onApply) {
  const f = document.getElementById(id);
  if (!f) return;
  const inp = f.querySelector("input"), btn = f.querySelector(".qs-btn"), x = f.querySelector(".qs-x");
  let applied = "";
  const sync = () => { const v = inp.value.trim(); btn.disabled = !v; x.hidden = !inp.value; };
  inp.addEventListener("input", () => { sync(); if (!inp.value.trim() && applied) { applied = ""; onApply(""); } });
  f.addEventListener("submit", (e) => { e.preventDefault(); const v = inp.value.trim(); if (!v) return; applied = v; onApply(v); });
  x.addEventListener("click", () => { inp.value = ""; sync(); applied = ""; onApply(""); inp.focus(); });
  sync();
}
function searchMatch(q, ...fields) {
  if (!q) return true;
  const t = q.toUpperCase().replace(/\s+/g, " ").trim();
  return fields.some((v) => String(v || "").toUpperCase().includes(t));
}
let fSearch = "", aSearch = "";
makeSearch("hSearch", (v) => { fSearch = aSearch = v; poll(); if (aData) renderAuto(aData); });   // header search: Manual + Automatic
// Stop aana / fail aana row -> status pakkathula reason + Retry (file odumbodhu illa)
const RETRY_IC = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>';
const canRetry = (j, r) => { const s = r.job_state || j.state;   // All files: andha row-oda file state
  return s !== "AUTO" && s !== "RUNNING" && s !== "QUEUED" && ["NOT CHECKED", "ERROR", "FAILED"].includes(r.status); };
$("#rows").addEventListener("click", async e => {
  const b = e.target.closest("[data-retry]"); if (!b || !current) return;
  b.disabled = true;
  try {
    const r = await fetch(`/job/${b.dataset.job || current}/retry`, {method: "POST", headers: {"Content-Type": "application/json"},
                                                    body: JSON.stringify({rows: [Number(b.dataset.retry)]})});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Could not retry");
    popup(j.message || "Retry started");
    select(current); loadJobs();
  } catch (err) { popup(err.message || "Server not reachable.", "err"); b.disabled = false; }
});
async function poll(){
  if (!current) return;
  const j = await (await fetch(`/job/${current}`)).json();
  $("#jobInfo").textContent = "";
  paintStatus(j.rows);
  const view = j.rows.filter(r => (!fStatus || r.status === fStatus) && searchMatch(fSearch, r.pnr, r.last_name, r.first_name, r.pax_name, r.sector));
  $("#fsNote").hidden = !fSearch;
  $("#fsNote").innerHTML = fSearch ? `Showing <b>${view.length}</b> of ${j.rows.length} for “${esc(fSearch)}”` : "";
  $("#rows").innerHTML = ((fSearch || fStatus) && j.rows.length && !view.length) ? `<tr><td colspan="9" class="hint">No check matches ${fSearch ? `“${esc(fSearch)}”` : "this status"}.</td></tr>`
    : view.length ? view.map(r => `<tr><td>${r.no}</td><td>${r.excel_row || "-"}</td><td><b>${esc(r.pnr)}</b></td><td style="white-space:nowrap">${r.sector ? esc(r.sector) : '<span class="hint">All</span>'}</td>
    <td>${esc([r.first_name, r.last_name].filter(Boolean).join(" "))}</td>
    <td>${r.pax_name ? esc(r.pax_name) : '<span class="hint">-</span>'}</td>
    <td>${(r.legs || []).length
      ? `<div class="legs">${r.legs.map(l => `<div class="leg"><b>${esc(l.sector)}</b><span class="st s-${key(l.status)}">${esc(l.label)}</span></div>`).join("")}</div>`
      : `<span class="st s-${key(r.status)}">${esc(r.status)}</span>`}${canRetry(j, r) ? `<button type="button" class="rbtn" data-retry="${r.orig_no || r.no}"${r.job_id ? ` data-job="${esc(r.job_id)}"` : ""} title="Check this PNR again">${RETRY_IC}Retry</button>` : ""}${r.status === "CHECKING" && r.step ? `<div class="live"><i></i>${esc(r.step)}</div>` : ""}${canRetry(j, r) && r.error ? `<div class="why">${esc(r.error)}</div>` : ""}</td>
    <td>${r.pnr_status ? `<span class="st s-${key(r.pnr_status)}">${esc(r.pnr_status)}</span>` : ""}</td>
    <td style="color:var(--bad)">${canRetry(j, r) ? "" : esc(r.error)}</td></tr>`).join("")
    : `<tr><td colspan="9" class="hint">${j.state === "AUTO" ? "No automatic checks yet. They appear here after a boarding pass is downloaded." : "No valid rows to check."}</td></tr>`;
  $("#stats").innerHTML = (j.state === "RUNNING" || j.state === "QUEUED" ? `<span class="pill s-CHECKING">${j.state === "RUNNING" ? "Checking…" : "Waiting…"}</span>` : "")
    + (j.issues.length ? `<span class="pill s-FAILED">Missing/Invalid: ${j.issues.length}</span>` : "");
  $("#issuesCard").hidden = !j.issues.length;
  $("#issuesTitle").textContent = `Rows with missing or invalid data (not checked): ${j.issues.length}`;
  $("#issueRows").innerHTML = j.issues.map(i => `<tr><td>${i.excel_row}</td><td>${blank(i.pnr)}</td><td>${blank(i.last_name)}</td>
    <td class="prob">${esc(i.problem)}</td></tr>`).join("");
  $("#log").textContent = j.log.join("\n"); $("#log").scrollTop = 1e9;
  loadMaster();
  // Stop: odumbodhu mattum; Retry: stop aana / mudinja file-la check aagaadha rows irundhaa
  const live = j.state === "RUNNING" || j.state === "QUEUED";
  const again = j.rows.filter(r => ["PENDING", "NOT CHECKED", "ERROR", "FAILED"].includes(r.status)).length;
  $("#stopBtn").hidden = !live;
  $("#retryBtn").hidden = live || j.state === "AUTO" || j.state === "ALL" || !again;   // All files: row-wise Retry
  $("#retryBtn").lastChild.textContent = again ? `Retry all (${again})` : "Retry all";
  if (j.state === "DONE" || j.state === "STOPPED"){ clearInterval(timer); loadJobs(); }
}
loadMaster();

/* ===== Manual | Automatic ===== */
let locked = {{ 'true' if locked else 'false' }}, mode = "manual", manualStarted = false, autoTimer = null;
const LOCK_TIP = "Manual is off — Automatic upload is active";
try { if (localStorage.getItem("flownMode") === "auto") mode = "auto"; } catch(e){}
document.querySelectorAll("#modeSw button").forEach(b => b.onclick = () => {
  if (b.dataset.mode === "manual" && locked) return;
  mode = b.dataset.mode;
  try { localStorage.setItem("flownMode", mode); } catch(e){}
  showMode();
});
function showMode(){
  const m = locked ? "auto" : mode;
  const man = $('#modeSw [data-mode="manual"]');
  man.classList.toggle("off", locked); man.setAttribute("aria-disabled", locked);
  man.title = locked ? LOCK_TIP : "";
  man.innerHTML = locked ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>Manual` : "Manual";
  document.querySelectorAll("#modeSw button").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
  $("#manualView").hidden = m !== "manual";
  $("#single").parentElement.hidden = locked;          // Single PNR / Bulk Excel forms
  $("#autoView").hidden = m !== "auto";
  if (m === "manual" && !manualStarted){ manualStarted = true; loadJobs(); }
  if (m === "auto" && !autoTimer){ loadAuto(); autoTimer = setInterval(loadAuto, 4000); }
}
let aFilter = "all", aData = null;
document.querySelectorAll(".astats .astat[data-f]").forEach(card => {
  const pick = () => {
    aFilter = (aFilter === card.dataset.f && card.dataset.f !== "all") ? "all" : card.dataset.f;
    document.querySelectorAll(".astats .astat[data-f]").forEach(c => c.classList.toggle("on", c.dataset.f === aFilter));
    if (aData) renderAuto(aData);
  };
  card.onclick = pick;
  card.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
});
const CAL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>';
async function loadAuto(){
  let j;
  try { const r = await fetch("/auto/status"); j = await r.json(); }
  catch(e){ $("#aErr").textContent = "Server not reachable."; return; }
  $("#aErr").textContent = j.error || "";
  if (j.error && !j.rows.length && $("#aList").innerHTML) return;   // keep last list on a DB blip
  if (!!j.locked !== locked && !j.error){ locked = !!j.locked; showMode(); }
  renderAuto(j);
}
// Automatic list: Stopped / Failed row-la Retry -> adutha automatic round-la (1 min-kulla) thirumba check
$("#aList").addEventListener("click", async e => {
  const b = e.target.closest(".aretry"); if (!b) return;
  b.disabled = true;
  try {
    const r = await fetch("/auto/retry", {method: "POST", headers: {"Content-Type": "application/json"},
                                          body: JSON.stringify({pnr: b.dataset.pnr, last_name: b.dataset.last})});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Could not retry");
    popup(j.message || "Retry started");
    loadAuto();
  } catch (err) { popup(err.message || "Server not reachable.", "err"); b.disabled = false; }
});
function renderAuto(j){
  aData = j;
  const c = j.counts || {}, tot = c.total || 0, done = (c.success || 0) + (c.failed || 0);
  $("#aTotal").textContent = tot; $("#aFlown").textContent = c.success || 0;
  $("#aPend").textContent = c.pending || 0; $("#aFail").textContent = c.failed || 0;
  const pct = tot ? Math.round(done * 100 / tot) : 0;
  $("#aBar").style.width = pct + "%"; $("#aPct").textContent = pct + "%";
  $("#aPill").textContent = `${c.pending || 0} pending`; $("#aPill").classList.toggle("zero", !c.pending);
  const all = j.rows || [];
  const rows = (aFilter === "all" ? all : all.filter(r => aFilter === "failed" ? !["success", "pending"].includes(r.state) : r.state === aFilter))
    .filter(r => searchMatch(aSearch, r.pnr, r.last_name, r.first_name, r.passenger, r.phone, r.sector, r.flight));
  $("#asNote").hidden = !aSearch;
  $("#asNote").innerHTML = aSearch ? `Showing <b>${rows.length}</b> of ${all.length} for “${esc(aSearch)}”` : "";
  if (aSearch && all.length && !rows.length) { $("#aList").innerHTML = `<div class="aempty">No passenger matches “${esc(aSearch)}”</div>`; return; }
  if (!all.length) {
    $("#aList").innerHTML = `<div class="aempty"><div class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 22h20"/><path d="M6.4 17.4 3 14l2-1 4 1.5L15.5 8 6 4l2.5-1.5 11 3 2.4-2.1a1.5 1.5 0 0 1 2.1 2.1L20 9l-1 9-2 1-2.5-6.5-5 4.5"/></svg></div>No automatic checks yet</div>`;
    return;
  }
  if (!rows.length) { $("#aList").innerHTML = `<div class="aempty">No ${aFilter === "success" ? "flown" : aFilter} passengers</div>`; return; }
  $("#aList").innerHTML = `<div class="arow ahead"><span>#</span><span>PNR</span><span>Last Name</span><span>Flight</span><span>Flown Check</span><span>Status</span></div>` +
    rows.map((r, i) => {
      const flight = [r.sector ? `<b>${esc(r.sector)}</b>` : "", esc(r.flight)].filter(Boolean).join(" · ");
      const chk = r.check_time
        ? `<div class="when ${r.check_label === "Check at" ? "due" : ""}">${CAL}<div><small>${esc(r.check_label)}</small><b>${esc(r.check_time)}</b></div></div>`
        : `<span class="muted">${r.state === "pending" ? "After the boarding pass downloads" : "—"}</span>`;
      return `<div class="arow ${esc(r.state)}">
        <span class="idx">${i + 1}</span>
        <span class="pnr">${esc(r.pnr)}</span>
        <div class="who"><div class="nm">${esc(r.last_name) || "—"}</div>${(r.passenger || r.phone) ? `<div class="trip">${[esc(r.passenger), r.phone ? "+91 " + esc(String(r.phone).replace(/^\+?91/, "")) : ""].filter(Boolean).join(" · ")}</div>` : ""}</div>
        <div class="fl">${flight ? `<div class="nm2">${flight}</div>` : `<span class="muted">—</span>`}${r.departs ? `<div class="trip">Departs ${esc(r.departs)}</div>` : ""}</div>
        <div class="chk">${chk}</div>
        <div class="stc"><span class="st a-${r.state === "stopped" ? "failed" : esc(r.state)}">${esc(r.label)}</span>${r.live ? `<div class="live"><i></i>${esc(r.live)}</div>` : r.note ? `<div class="note">${esc(r.note)}</div>` : ""}
        ${(r.state === "stopped" || r.label === "Failed") ? `<button type="button" class="aretry" data-pnr="${esc(r.pnr)}" data-last="${esc(r.last_name)}" title="Check this passenger again"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>Retry</button>` : ""}
        ${(r.legs || []).length ? `<div class="legs">${r.legs.map(l => `<div class="leg"><b>${esc(l.sector)}</b><span class="st s-${key(l.status)}">${esc(l.label)}</span></div>`).join("")}</div>` : ""}</div>
      </div>`;
    }).join("");
}
showMode();
</script></body></html>"""


# --------------------------------------------------------------------------
# Automatic Time Setup (portal Settings): Flown check after departure
#   Boarding Pass app download pannumbodhu flown_automatic_checks-la passenger + departure
#   (PDF-la irundhu) save aagum. Departure + N minutes aanadhum inga check aagi
#   master_results.json-laiyum (source "Automatic (after departure)") Records-laiyum varum.
# --------------------------------------------------------------------------
import sys as _sys

AUTO_LIVE: dict = {}   # (PNR, LAST NAME) -> IndiGo-la ippo enna step (automatic Flown check odumbodhu)
_sys.path.insert(0, os.path.dirname(BASE_DIR))
try:
    import automation
except Exception as _e:  # noqa: BLE001
    automation = None
    print(f"Automatic Time Setup not available ({_e})")

AUTO_FLOWN_TICK_SECONDS = 60

_REC_STATUS = {"FLOWN": "FLOWN", "UNFLOWN": "UN-FLOWN", "UN-FLOWN": "UN-FLOWN", "MIXED": "PARTIAL", "FAILED": "ERROR"}


def _recover_from_records():
    """Records-la irukka Flown files (fl<job id>), "All files" list-la illana -> thirumba kondu vaa (hidden, Done).
    Pazhaya Clear (X) delete panna files-um dropdown-la day-wise varum."""
    if automation is None:
        return
    try:
        files = automation.run("SELECT FileId, FileName, CompanyId, BatchId, UploadedAt FROM settings_records_files "
                               "WHERE Kind='flown' AND BatchId LIKE 'fl%' ORDER BY UploadedAt", (), fetch=True) or []
        added = 0
        for f in files:
            jid = str(f["BatchId"])[2:]
            if not jid or jid in JOBS:
                continue
            pax = automation.run(
                "SELECT p.RowNo, p.PNR, p.FirstName, p.LastName, p.Sector, s.FlownStatus, s.FlownRemark, s.FlownAt "
                "FROM settings_records_passengers p LEFT JOIN settings_records_status s ON s.PNR=p.PNR "
                "AND s.FirstName=p.FirstName AND s.LastName=p.LastName WHERE p.FileId=? ORDER BY p.RowNo",
                (f["FileId"],), fetch=True) or []
            rows = []
            for i, p in enumerate(pax, start=1):
                st, remark = str(p.get("FlownStatus") or "").upper(), str(p.get("FlownRemark") or "")
                status = _REC_STATUS.get(st) or (remark.split(":", 1)[1].strip().upper()
                                                 if remark.lower().startswith("indigo shows:") else "NOT CHECKED")
                rows.append({"no": i, "excel_row": p.get("RowNo") or i, "pnr": p["PNR"], "last_name": p["LastName"],
                             "first_name": p.get("FirstName") or "", "full_name": "", "sector": p.get("Sector") or "",
                             "status": status or "NOT CHECKED", "pnr_status": status, "pax_name": "", "checked_with": "",
                             "legs": [], "passengers": [], "pax_count": "", "details": "", "error": remark,
                             "checked_at": str(p["FlownAt"]) if p.get("FlownAt") else ""})
            name = str(f["FileName"] or "")
            single = name.startswith("Single Check")
            JOBS[jid] = {"start_at": None, "id": jid, "kind": "single" if single else "bulk",
                         "company": (f.get("CompanyId") or _company.ORG), "parallel": 1,
                         "source": "Single check" if single else name, "info": "", "created": str(f["UploadedAt"]),
                         "state": "DONE", "log": [], "issues": [], "rows": rows, "hidden": True, "busy": False}
            JOB_ORDER.append(jid)
            added += 1
        if added:   # created time order-la (pazhaiyadhu mudhalla)
            JOB_ORDER[:] = sorted((i for i in JOB_ORDER if i in JOBS), key=lambda i: str(JOBS[i].get("created") or ""))
            _save_jobs()
            print(f"[jobs] {added} file(s) brought back from Records")
    except Exception as e:  # noqa: BLE001
        print(f"[jobs] Records recovery skipped ({e})")


def _passenger_status(res, last_name, passenger):
    """Site kudutha passengers-la indha passenger-oda status (illana booking status)."""
    want = (passenger or "").upper().split() or [last_name.upper()]
    for p in res.get("passengers") or []:
        name = (p.get("name") or "").upper()
        if all(w in name for w in want) or last_name.upper() in name.split():
            return p.get("status") or res["status"], p.get("name")
    return res["status"], ""


def _auto_flown_tick():
    from datetime import timedelta
    s = automation.settings()
    # Automatic upload (Forced = 1) -> Settings-la Flown off-aa irundhaalum odum; Set Time irundhaa row-la irukkum
    global_on = 1 if automation.on(s, "flown") else 0
    max_default = automation.num(s, "flown.max_checks", 1)
    due = automation.run(
        """SELECT * FROM flown_automatic_checks
           WHERE Status = 'Pending' AND Attempts < IFNULL(MaxChecks, ?) AND (? = 1 OR Forced = 1)
             AND IFNULL(NextCheckAt, DATE_ADD(DepartureAt, INTERVAL IFNULL(AfterDepMin, ?) MINUTE)) <= NOW()
           ORDER BY DepartureAt LIMIT 30""", (max_default, global_on, automation.num(s, "flown.after_dep_min")), fetch=True)
    if not due or not RUN_LOCK.acquire(blocking=False):
        return  # onnum illa / manual job odudhu -> adutha round
    driver = None
    try:
        groups = {}
        for row in due:
            groups.setdefault(row["PNR"], []).append(row)
        driver = create_driver()
        for pnr, rows in groups.items():
            last = rows[0]["LastName"]
            try:
                AUTO_LIVE[(pnr.upper(), last.upper())] = "Starting Chrome"
                res = check_booking(driver, pnr, last, manual_wait=0,
                                    log=lambda m, k=(pnr.upper(), last.upper()): (print(m), AUTO_LIVE.__setitem__(
                                        k, re.sub(r"^\[[^\]]*\]\s*", "", str(m)).strip())))
                AUTO_LIVE.pop((pnr.upper(), last.upper()), None)
            except Exception as e:  # noqa: BLE001
                res = {"status": "ERROR", "passengers": [], "pax_count": None, "details": [],
                       "error": str(e).splitlines()[0][:200] if str(e) else repr(e)}
            failed = res["status"] in ("FAILED", "ERROR")
            per_row = {}
            if not failed:  # boarding pass sector-kku (connecting-na ellaa legs-um)
                for row in rows:
                    sec = sector_status(res, row["LastName"], row.get("FirstName") or "", row.get("Sector") or "")
                    if sec:
                        per_row[row["Id"]] = sec
                        for p in res.get("passengers") or []:
                            if set(sec[2].split()) <= set((p.get("name") or "").upper().split()) \
                                    and sec[0] in ("FLOWN", "UN-FLOWN"):
                                p["status"] = sec[0]
            if failed:  # Records: retry varaikkum Pending, kadaisi try-na Failed (+ reason)
                automation.track_flown(pnr, res["status"], [], res.get("error") or res["status"],
                                       final=rows[0]["Attempts"] + 1 >= (rows[0].get("MaxChecks") or max_default))
            if not failed:
                append_master({
                    "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "pnr": pnr, "last_name": last,
                    "status": res["status"], "passengers": res.get("passengers", []),
                    "pax_count": res.get("pax_count") or "", "details": " | ".join(res.get("details") or []),
                    "legs": res.get("legs") or [],
                    "error": res.get("error", "") or res.get("note", ""), "source": "Automatic (after departure)",
                })
            for row in rows:
                ref = f"{pnr} / {row['LastName']}"
                trip = f"{row['Sector'] or ''} {row['Flight'] or ''}".strip()
                mode = "auto-set" if any(row.get(k) for k in ("AfterDepMin", "RetryMin", "MaxChecks")) else "auto-default"
                attempts = row["Attempts"] + 1
                max_checks = row.get("MaxChecks") or max_default
                if failed:
                    err = res.get("error") or res["status"]
                    if attempts >= max_checks:
                        automation.run("UPDATE flown_automatic_checks SET Status='Failed', Attempts=?, CheckedAt=NOW(), "
                                       "Result=?, ResultDetail=? WHERE Id=?", (attempts, res["status"], err[:1000], row["Id"]))
                        automation.log("flown", ref, "Check Failed", f"{trip}: {err} (stopped after {attempts} tries)", mode=mode)
                    else:
                        nxt = datetime.now() + timedelta(minutes=row.get("RetryMin") or automation.num(s, "flown.retry_min", 5))
                        automation.run("UPDATE flown_automatic_checks SET Attempts=?, NextCheckAt=?, CheckedAt=NOW(), "
                                       "Result=?, ResultDetail=? WHERE Id=?",
                                       (attempts, nxt, res["status"], err[:1000], row["Id"]))
                        automation.log("flown", ref, "Check Failed", mode=mode, detail=
                                       f"{trip}: {err} — trying again at {nxt:%d %b, %I:%M %p} ({attempts}/{max_checks})")
                    continue
                status, name = _passenger_status(res, row["LastName"], row["PassengerName"])
                detail = " | ".join(res.get("details") or [])
                if row["Id"] in per_row:
                    status, detail, name = per_row[row["Id"]][0], per_row[row["Id"]][1], per_row[row["Id"]][2] or name
                automation.run("UPDATE flown_automatic_checks SET Status='Done', Attempts=?, CheckedAt=NOW(), "
                               "Result=?, ResultDetail=? WHERE Id=?",
                               (attempts, status[:40], detail[:1000], row["Id"]))
                automation.log("flown", ref, f"Checked: {status}", mode=mode, detail=
                               f"{name or row['PassengerName'] or row['LastName']} — {trip}, departed "
                               f"{row['DepartureAt']:%d %b %Y, %I:%M %p}")
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:  # noqa: BLE001
                pass
        RUN_LOCK.release()


def _auto_flown_loop():
    time.sleep(15)
    while True:
        try:
            _auto_flown_tick()
        except Exception as e:  # noqa: BLE001 - DB down etc.; next round
            print(f"[auto:flown] {e}")
        time.sleep(AUTO_FLOWN_TICK_SECONDS)


if __name__ == "__main__":
    # BP project-la ellaa app-um onna odum: Boarding Pass 5000, WhatsApp 5050, Flown 5100
    PORT = int(os.environ.get("FLOWN_PORT", "5100"))
    _load_jobs()   # munnaadi upload panna files (restart aanaalum Results list-la irukkum)
    _recover_from_records()   # Records-la irundhu missing files (pazhaya Clear) dropdown-kku
    threading.Thread(target=_save_loop, daemon=True, name="jobs-save").start()
    if automation is not None:
        threading.Thread(target=_auto_flown_loop, daemon=True, name="auto-flown").start()
    print(f"Open: http://127.0.0.1:{PORT}")
    app.run(host="127.0.0.1", port=PORT, debug=False, threaded=True)
