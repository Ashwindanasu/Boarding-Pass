"""
IndiGo Automation - Web Page version (Excel batch)
--------------------------------------------------
Rendu pages: /web-checkin (Web Checkin) and /boarding-pass (Boarding Pass Download).
"/" open panna rendula onna select panra home page varum.

Browser-la light mode page open aagum. Excel (.xlsx) upload panna, adhula irukkura
ovvoru PNR + Last Name-kum app.py-la irukkura Selenium flow onnu onna run aagum:
booking open -> Boarding Pass -> Download -> Print (Save as PDF, automatic) ->
PDF "My Drive/Boarding Pass" folder-la <First>_<Last>.pdf-ah save aagum.

Excel format: "PNR" and "Last Name" nu header irukkura columns (header illana
column A = PNR, column B = Last Name).

Requirements:
    pip install -r requirements.txt

Run:
    python web.py
Apram browser-la open pannunga:  http://127.0.0.1:5000
"""

import envfile  # noqa: F401  (.env settings - first)
import io
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor

import openpyxl
from flask import Flask, abort, jsonify, request, send_file
from selenium.common.exceptions import StaleElementReferenceException

import app as bp
from tabs import AdTabWatcher, BatchShared, SingleTab, TabDriver
from app import BoardingPassBlocked, human_pause, open_boarding_pass, check_web_checkin
from app import (click_bottom_next, click_checkin_next_steps, fill_passenger_contact,
                 select_passengers_and_click_checkin, tick_consent_boxes, accept_dangerous_goods)

# Automatic Time Setup (indha folder-la irukkura automation.py; DB illana / file illana automation off)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import automation
except Exception as _e:  # noqa: BLE001
    automation = None
    print(f"Automatic Time Setup not available ({_e})")

web = Flask(__name__)
try:
    import theme
    theme.install(web)   # Settings -> 7. Theme (Light / Dark)
    import public_access
    public_access.protect(web)   # Internet Access: login needed from outside this PC
except Exception as _e:  # noqa: BLE001
    print(f"Theme not available ({_e})")
web.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB Excel max

# row_id -> {"id", "kind", "pnr", "last_name", "status", "message", "files", "batch", "added"}
# kind: "bp" (Boarding Pass Download) | "checkin" (Web Checkin)
# status: queued | running | manual | downloading | done | not_available | error
ROWS: dict = {}
ROWS_LOCK = threading.Lock()
WORK = queue.Queue()
# Queue results restart aanaalum irukkum (WhatsApp / Flown maadhiri) -> "Clear finished" kudutha mattum poagum
ROWS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "queue_rows.json")
_LIVE_STATUSES = ("running", "manual", "downloading")


def load_rows() -> int:
    """Start-la: munnaadi irundha rows. Odittu irundhadhu -> 'Stopped' (Retry pannalaam); queue-la irundhadhu -> thirumba queue."""
    try:
        with open(ROWS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return 0
    requeue = []
    with ROWS_LOCK:
        for r in saved if isinstance(saved, list) else []:
            if not isinstance(r, dict) or not r.get("id"):
                continue
            if r.get("status") in _LIVE_STATUSES:
                r.update(status="stopped", label="Stopped", stopped=True, more_left=0,
                         message="Stopped — TeSePr was restarted while this was running. Press Retry.")
            elif r.get("status") == "queued" and not r.get("leader"):
                requeue.append(r["id"])
            r["auto_running"] = False
            ROWS[r["id"]] = r
    for row_id in requeue:
        WORK.put(row_id)
    return len(saved) if isinstance(saved, list) else 0


def _save_rows_loop() -> None:
    """Every 2 sec: maarina rows-ai file-la save (atomic write)."""
    last = None
    os.makedirs(os.path.dirname(ROWS_FILE), exist_ok=True)
    while True:
        time.sleep(2)
        try:
            with ROWS_LOCK:
                data = json.dumps(sorted(ROWS.values(), key=lambda r: r.get("added", 0)), default=str, ensure_ascii=False)
            if data != last:
                tmp = ROWS_FILE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(data)
                os.replace(tmp, ROWS_FILE)
                last = data
        except Exception as e:
            print(f"  queue not saved ({e})")
_RECORD_TRACKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="records-status")

import excel_errors  # Excel upload error -> correct reason

PNR_RE = re.compile(r"^[A-Z0-9]{6}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PNR_HEADERS = {"pnr", "pnrno", "pnrnumber", "pnrcode", "bookingreference", "bookingref", "bookingid"}
# PNR: Airline PNR / PNR / SPNR ... columns-la ovvoru row-layum 6 letter/number value (Airline PNR mudhalla)
AIRLINE_PNR_HEADERS = {"airlinepnr", "airlinepnrno", "airlinepnrnumber", "airlinepnrcode", "airlinebookingreference",
                       "airlinebookingref", "airlinereference", "airlineref"}
# Plain PNR columns (Airline PNR illaattaa / adhu kaali-na). SPNR maadhiri matha "pnr" columns kadaisi-la.
PLAIN_PNR_HEADERS = {"pnr", "pnrno", "pnrnumber", "pnrcode", "bookingref", "bookingreference"}
LAST_HEADERS = {"lastname", "surname", "familyname", "lname", "passengerlastname"}
FIRST_HEADERS = {"firstname", "fname", "givenname", "forename", "passengerfirstname", "first"}
PHONE_HEADERS = {"phone", "phonenumber", "phoneno", "phonenum", "ph", "phno", "mobile", "mobileno",
                 "mobilenumber", "mobilenum", "mob", "mobno", "contactnumber", "contactno", "contact",
                 "cell", "cellno", "cellnumber", "whatsapp", "whatsappno", "whatsappnumber", "number",
                 "passengerphone", "passengermobile"}
SECTOR_HEADERS = {"sector", "route", "fromto", "journey", "segment", "sectors", "sectorfromto", "flightsector"}
EMAIL_HEADERS = {"email", "emailid", "emailaddress", "mail", "mailid", "mailaddress", "passengeremail"}
# Web Checkin: Nationality (optional column; kaali-na India)
NATIONALITY_HEADERS = {"nationality", "passengernationality", "citizenship", "country", "nation"}
DEFAULT_NATIONALITY = "India"
# Airline column ("6E 2013", "AI 2786,AI 2623") / Supplier ("6E") -> 6E (IndiGo) rows mattum dhaan work aagum
AIRLINE_HEADERS = {"airline", "airlines", "carrier", "airlinecode", "flight", "flightno", "flightnumber", "flights"}
SUPPLIER_HEADERS = {"supplier", "suppliercode", "carriercode"}
PHONE_PICKS = ("corporate", "passenger", "both")
_FLIGHT_RE = re.compile(r"\b([A-Z0-9]{2})\s*-?\s*\d{1,4}[A-Z]?\b")


# ---------------------------------------------------------------- Excel ----

def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _sector_text(value: str) -> str:
    """'blr to hyd' / 'BLRHYD' -> 'BLR-HYD'; 'BLR' -> 'BLR'; theriyaadha text -> ''."""
    text = str(value or "")
    codes = re.findall(r"[A-Z]{3}", text.upper())
    if "->" in text and len(codes) >= 3 and codes[0] != codes[-1]:
        return f"{codes[0]}-{codes[-1]}"   # 'HSR->NMI->COK' (connecting flight) -> 'HSR-COK'
    frm, to = bp.parse_sector(value)
    return f"{frm}-{to}" if to else frm


HEADER_WORDS = ("pnr", "name", "phone", "mobile", "sector", "email", "mail", "passenger", "booking", "contact")


def parse_excel(data: bytes, problems: list | None = None, kind: str = "bp", phone_pick: str = "",
                only_6e: bool = False, stats: dict | None = None) -> list:
    """Excel-la irundhu [(pnr, last_name, phone, email, sector, first_name, nationality, alt_phone), ...] (first sheet).

    Sector / Phone / Email columns optional (Web Checkin-la use aagum).
    Header illana: A = PNR, B = Last Name, C = Sector, D = Phone, E = Email.
    Corporate Mobile Number + Passenger Mobile Number columns: phone_pick = corporate / passenger / both
      (both -> IndiGo form-la Passenger number; WhatsApp rendu numbers-kkum = alt_phone). Kaali-na innoru number.
    only_6e: Airline / Supplier column-la 6E (IndiGo) illaadha rows skip.
    stats (dict): Verify popup-kku counts - total, e6, others {airline: count}, has_airline, has_corp, has_pax, corp, pax,
        intl (6E rows with an international sector).
    """
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        if not any(any(v not in (None, "") for v in r) for r in rows):
            raise ValueError(excel_errors.empty_sheet_error(wb))
    finally:
        wb.close()

    pnr_col, last_col, sector_col, phone_col, email_col, first_col, start = 0, 1, 2, 3, 4, None, 0
    nat_col = corp_col = pax_col = air_col = sup_col = None
    pnr_cols = [0]   # Airline PNR / PNR / SPNR ... - ovvoru row-layum 6 character value dhaan PNR
    for i, row in enumerate(rows[:10]):
        names = [_norm(c) for c in row]
        find = lambda headers: next((j for j, n in enumerate(names) if n in headers), None)
        loose = lambda *words: next((j for j, n in enumerate(names) if any(w in n for w in words)), None)
        cols = []
        for g in ([j for j, n in enumerate(names) if n in AIRLINE_PNR_HEADERS or ("airline" in n and "pnr" in n)],
                  [j for j, n in enumerate(names) if n in PLAIN_PNR_HEADERS],
                  [j for j, n in enumerate(names) if "pnr" in n]):
            cols += [j for j in g if j not in cols]
        p = cols[0] if cols else None
        l = find(LAST_HEADERS)
        if p is not None and l is not None:
            is_num = lambda n: any(w in n for w in ("mobile", "phone", "contact", "number"))
            corp_col = next((j for j, n in enumerate(names) if "corporate" in n and is_num(n)), None)
            pax_col = next((j for j, n in enumerate(names) if n.startswith("passenger") and is_num(n)), None)
            air_col, sup_col = find(AIRLINE_HEADERS), find(SUPPLIER_HEADERS)
            ph = find(PHONE_HEADERS)
            ph = ph if ph is not None else loose("phone", "mobile", "contact")
            if corp_col is not None and pax_col is not None:
                ph = None   # rendu number columns -> phone_pick-padi (keezha)
            elif corp_col is not None or pax_col is not None:
                ph, corp_col, pax_col = (pax_col if pax_col is not None else corp_col), None, None
            em = find(EMAIL_HEADERS)
            em = em if em is not None else loose("email", "mail")
            pnr_col, last_col, phone_col, email_col = p, l, ph, em
            pnr_cols = cols
            sector_col = find(SECTOR_HEADERS)
            first_col = find(FIRST_HEADERS)
            nat_col = find(NATIONALITY_HEADERS)
            nat_col = nat_col if nat_col is not None else loose("nationality")
            start = i + 1
            if first_col is None:
                raise ValueError(f"Column 'First Name' not found in row {i + 1}. First Name is required - add a "
                                 "'First Name' column (or use 'Download sample Excel') and upload again.")
            break
    else:
        # Header row irukku aana PNR / Last Name column peyar illa -> correct-aa sollanum (A/B-nu guess pannaadhu)
        for i, row in enumerate(rows[:10]):
            texts = [str(c).strip() for c in row if isinstance(c, str) and c.strip()]
            names = [_norm(t) for t in texts]
            if texts and any(w in n for n in names for w in HEADER_WORDS):
                need = [label for label, heads in (("Airline PNR", AIRLINE_PNR_HEADERS), ("First Name", FIRST_HEADERS),
                                                   ("Last Name", LAST_HEADERS))
                        if not any(n in heads or (label == "Airline PNR" and "pnr" in n) for n in names)]
                raise ValueError(f"{'Columns' if len(need) > 1 else 'Column'} {' and '.join(repr(n) for n in need)} not found in row {i + 1}. "
                                 f"Columns found: {', '.join(texts[:8])}. Rename {'them' if len(need) > 1 else 'it'} to "
                                 f"{' / '.join(repr(n) for n in need)} (or use 'Download sample Excel') and upload again.")

    def cell(row, col):
        if col is None or len(row) <= col or row[col] is None:
            return ""
        value = row[col]
        if isinstance(value, float) and value.is_integer():  # Excel number 9876543210.0
            value = int(value)
        return " ".join(str(value).split())

    def airline_of(row) -> str:
        """'6E' / 'AI' / 'AI+6E' ...; Airline & Supplier column illana '' (= ellaa rows-um use aagum)."""
        if air_col is None and sup_col is None:
            return ""
        text, sup = cell(row, air_col).upper(), cell(row, sup_col).upper().replace(" ", "")
        if "INDIGO" in text or sup in ("6E", "INDIGO"):
            return "6E" if not text or "INDIGO" in text or all(c == "6E" for c in _FLIGHT_RE.findall(text)) else "6E+"
        codes = list(dict.fromkeys(_FLIGHT_RE.findall(text)))
        return "+".join(codes) if codes else (sup or "Not given")

    two_phones = corp_col is not None and pax_col is not None
    pick = phone_pick if phone_pick in PHONE_PICKS else "passenger"
    if stats is not None:
        stats.update(total=0, e6=0, others={}, has_airline=air_col is not None or sup_col is not None,
                     has_corp=two_phones, has_pax=two_phones, corp=0, pax=0, intl=0)
    out = []
    for n, row in enumerate(rows[start:], start=start + 1):   # n = Excel row number
        cands = [cell(row, c).upper().replace(" ", "") for c in pnr_cols]   # Airline PNR -> PNR -> SPNR
        pnr = next((v for v in cands if PNR_RE.match(v)), next((v for v in cands if v), ""))
        last = cell(row, last_col)
        if not (pnr or last):
            continue
        air = airline_of(row)
        is_6e = air in ("", "6E")
        if stats is not None:
            stats["total"] += 1
            if is_6e:
                stats["e6"] += 1
            else:
                stats["others"][air] = stats["others"].get(air, 0) + 1
        if only_6e and not is_6e:
            continue   # 6E (IndiGo) illa -> indha row work aagaadhu
        alt = ""
        if two_phones:   # Corporate / Passenger Mobile Number: choose pannadhu (kaali-na innoru number)
            raw_c, raw_p = cell(row, corp_col), cell(row, pax_col)
            c, p = bp.clean_phone(raw_c), bp.clean_phone(raw_p)
            c, p = (c if len(c) == 10 else ""), (p if len(p) == 10 else "")
            if stats is not None and is_6e:
                stats["corp"] += bool(c)
                stats["pax"] += bool(p)
            main, other, raw_phone = (c, p, raw_c) if pick == "corporate" else (p, c, raw_p)
            raw_phone = raw_phone if main else (raw_p if pick == "corporate" else raw_c)
            phone = main or other
            if pick == "both" and c and c != phone:
                alt = c   # WhatsApp: Corporate number-kkum boarding pass
        else:
            raw_phone = cell(row, phone_col)
            phone = bp.clean_phone(raw_phone)
        raw_email, raw_sector = cell(row, email_col), cell(row, sector_col)
        if stats is not None and is_6e and international_codes(raw_sector):
            stats["intl"] += 1   # Web Checkin: International sector (check-in aagaadhu)
        email = raw_email
        sector = _sector_text(raw_sector)
        if (pnr or last) and problems is not None and is_6e:   # matha airline: "Different Airline" row-aa varum
            why = []
            if not pnr:
                why.append("PNR is empty")
            elif not PNR_RE.match(pnr):
                why.append(f"PNR '{pnr}' is not valid — it must be exactly 6 letters/numbers")
            if not cell(row, first_col):
                why.append("First Name is empty")
            if not last:
                why.append("Last Name is empty")
            if raw_sector and not sector:
                why.append(f"Sector '{raw_sector}' is not understood — use airport codes like BLR-HYD "
                           "(this row will use any sector)")
            if kind == "checkin":
                if not raw_phone:
                    why.append("Phone Number is empty")
                elif len(phone) != 10:
                    why.append(f"Phone '{raw_phone}' is not a 10-digit mobile number")
                if not raw_email:
                    why.append("Email ID is empty")
                elif not EMAIL_RE.match(raw_email):
                    why.append(f"Email '{raw_email}' is not a valid email ID")
            if why:
                problems.append({"row": n, "pnr": pnr, "name": last, "problem": "; ".join(why)})
        if pnr or last:
            out.append((pnr, last, phone if len(phone) == 10 else "",
                        email if EMAIL_RE.match(email) else "", sector, cell(row, first_col),
                        cell(row, nat_col) if kind == "checkin" else "", alt,
                        international_codes(raw_sector),   # Web Checkin: International sector
                        "" if is_6e else air))   # 6E illaadha airline -> "Different Airline" (run aagaadhu)
    return out


def sample_excel(kind: str = "checkin") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Passengers"
    if kind == "checkin":
        # First Name required; Nationality optional (kaali-na India)
        ws.append(["Airline PNR", "First Name", "Last Name", "Sector", "Phone Number", "Email ID", "Nationality"])
        ws.append(["ABC123", "Ravi", "Sharma", "BLR-HYD", "9876543210", "ravi@example.com", "India"])
        ws.append(["XYZ789", "Arun", "Kumar", "MAA-DEL", "9123456780", "kumar@example.com", "India"])
        ws.column_dimensions["G"].width = 16
    else:  # Boarding Pass Download: PNR + First Name + Last Name (required)
        ws.append(["Airline PNR", "First Name", "Last Name", "Sector"])
        ws.append(["ABC123", "Ravi", "Sharma", "BLR-HYD"])
        ws.append(["ABC123", "Divya", "Sharma", "BLR-HYD"])
        ws.append(["XYZ789", "Arun", "Kumar", "MAA-DEL"])
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 22
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 18
    ws.column_dimensions["E"].width = 18
    ws.column_dimensions["F"].width = 28
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# Web Checkin-la upload aana Excel / Single Upload rows inga save aagum
UPLOADED_EXCEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Uploaded excel")
_SAVE_EXCEL_LOCK = threading.Lock()


# Result Excels (oru upload mudinja apram): Success / Incomplete
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
SUCCESS_CHECKIN_DIR = os.path.join(_PROJECT_DIR, "Success Checkin")
INCOMPLETE_CHECKIN_DIR = os.path.join(_PROJECT_DIR, "Incomplete Checkin")
ALREADY_CHECKIN_LABEL = "Already Checked In Successfully"  # IndiGo "Auto Check-in Scheduled"
SUCCESS_CHECKIN_LABELS = {"Agree and Continue Clicked", "Already Checked In",
                          ALREADY_CHECKIN_LABEL}  # check-in full-aa mudinjadhu
SUCCESS_BP_DIR = os.path.join(_PROJECT_DIR, "Success Download BP")
# Project-la irukkura folder "Incompete Download BP" (spelling appadiye); illana "Incomplete Download BP"
INCOMPLETE_BP_DIR = next((os.path.join(_PROJECT_DIR, n) for n in ("Incompete Download BP", "Incomplete Download BP")
                          if os.path.isdir(os.path.join(_PROJECT_DIR, n))),
                         os.path.join(_PROJECT_DIR, "Incomplete Download BP"))
FINISHED = {"done", "not_available", "closed", "error", "stopped"}
ACTIVE_CHROME: dict = {}   # row id -> BatchShared (Stop closes that Chrome)
REPORTED_BATCHES: set = set()
BATCH_SOURCE: dict = {}  # upload batch -> Incomplete folder-la irundhu thirumba upload aana Excel path

_EXCEL_HEAD = ["PNR", "Last Name", "Sector", "Phone Number", "Email ID"]
# Column width (header name-wise)
_EXCEL_WIDTH = {"PNR": 12, "Last Name": 20, "Passenger Name": 30, "Sector": 12, "Phone Number": 16,
                "Email ID": 30, "First Name": 18, "Status": 24, "Remarks": 70, "File Name": 40}


def _write_excel(folder: str, header: list, rows: list, with_count: bool = False,
                 sheet: str = "Web Checkin") -> str:
    """Standard format Excel-aa folder-la save pannum. Saved file name return pannum.
    File name: DD-MM-YYYY_HH-MM-SS_AM/PM[_<rows count>].xlsx
    (Windows file name-la ':' allowed illa, adhanaala '-')."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for row in rows:
        ws.append(row)
    for i, title in enumerate(header):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i + 1)].width = _EXCEL_WIDTH.get(title, 18)
    for c in ws[1]:
        c.font = openpyxl.styles.Font(bold=True)
    if "Remarks" in header:  # neenda remarks cell-kkulla wrap aagi theriyum
        col = header.index("Remarks") + 1
        for (cell,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            cell.alignment = openpyxl.styles.Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"

    with _SAVE_EXCEL_LOCK:  # ore second-la rendu file vandhaa (2), (3) ...
        os.makedirs(folder, exist_ok=True)
        stem = time.strftime("%d-%m-%Y_%I-%M-%S_%p")
        count = f"_{len(rows)}" if with_count else ""
        name, n = f"{stem}{count}.xlsx", 2
        while os.path.exists(os.path.join(folder, name)):
            name, n = f"{stem}{count} ({n}).xlsx", n + 1
        wb.save(os.path.join(folder, name))
    return name


def save_uploaded_excel(pairs: list) -> str:
    """Web Checkin upload rows-ah standard format Excel-aa 'Uploaded excel' folder-la save pannum."""
    rows = []
    for pnr, last, *contact in pairs:
        phone, email, sector, _first, nat = (list(contact) + ["", "", "", "", ""])[:5]
        rows.append([pnr, last.upper(), sector, phone, email, nat or DEFAULT_NATIONALITY])
    return _write_excel(UPLOADED_EXCEL_DIR, _EXCEL_HEAD + ["Nationality"], rows)


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep",
                                       "oct", "nov", "dec"), start=1)}


def _parse_when(text: str, default_year: int):
    """'20 Nov 2026 10:30' / 'Thu, 19 Nov' + time -> datetime (illana None)."""
    import datetime as dt
    m = re.search(r"(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]{3})[a-z]*,?\s*(\d{4})?", text or "")
    t = re.search(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?", text or "", re.I)
    if not m or m.group(2).lower() not in _MONTHS:
        return None
    hour, minute = (int(t.group(1)), int(t.group(2))) if t else (0, 0)
    if t and t.group(3):
        hour = hour % 12 + (12 if t.group(3).lower() == "pm" else 0)
    try:
        return dt.datetime(int(m.group(3) or default_year), _MONTHS[m.group(2).lower()], int(m.group(1)), hour, minute)
    except ValueError:
        return None


def _time_left(when) -> str:
    """datetime -> 'in 1 day 3 hours 20 min' (kadandhuduchu-na '')."""
    import datetime as dt
    if not when:
        return ""
    secs = int((when - dt.datetime.now()).total_seconds())
    if secs <= 0:
        return ""
    d, h, mi = secs // 86400, secs % 86400 // 3600, secs % 3600 // 60
    parts = [f"{d} day{'s' * (d != 1)}" if d else "", f"{h} hour{'s' * (h != 1)}" if h else "",
             f"{mi} min" if mi and not d else ""]
    return "in " + " ".join(p for p in parts if p)


def _journey_text(j: dict) -> str:
    """'MAA → AMD (6E 848, Thu, 19 Nov, departs 11:15)'"""
    bits = [j.get("flight"), j.get("date"), f"departs {j['dep_time']}" if j.get("dep_time") else ""]
    bits = ", ".join(b for b in bits if b)
    return f"{j.get('from', '')} → {j.get('to', '')}" + (f" ({bits})" if bits else "")


def _opens_when(j: dict):
    """Journey 'Opens 17 Nov 2026 11:15 hrs' / 'Opens 48 hours before departure' -> datetime (illana None)."""
    import datetime as dt
    label = j.get("label") or ""
    year = dt.datetime.now().year
    when = _parse_when(label, year)
    hours = re.search(r"(\d+)\s*(?:hours?|hrs?)\s+before", label, re.I)
    if not when and hours:  # "Opens 48 hours before departure" -> departure - 48h
        dep = _parse_when(f"{j.get('date', '')} {j.get('dep_time', '')}", year)
        when = dep - dt.timedelta(hours=int(hours.group(1))) if dep else None
    return when


def _opens_detail(j: dict) -> str:
    """'Opens 17 Nov 2026 11:15 hrs' label-la irundhu evlo neram irukku-nu."""
    when = _opens_when(j)
    label = j.get("label") or ""
    left = _time_left(when)
    opens = f"Web check-in opens on {when:%d %b %Y at %I:%M %p}" if when else label or "Web check-in opens later"
    return opens + (f" ({left} from now)" if left else "")


def checkin_remark(r: dict) -> str:
    """Incomplete Checkin Excel 'Remarks': enna problem, adhukku enna pannanum - clear-aa."""
    pnr, last = r.get("pnr", ""), r.get("last_name", "")
    label, status, msg = r.get("label") or "", r.get("status"), (r.get("message") or "").strip()
    journeys = r.get("journeys") or []
    if r.get("sector") and journeys:
        idx = bp.match_journey(journeys, r["sector"])
        if idx is not None:
            journeys = [journeys[idx]]

    if not PNR_RE.match(pnr):
        return (f"Wrong PNR '{pnr}': a PNR has exactly 6 letters/numbers (e.g. ABC123). "
                "Correct the PNR in the Excel and upload again.")
    if not last:
        return "Last Name is missing. Fill the passenger's Last Name (surname as on the ticket) and upload again."
    if label == WRONG_BOOKING_LABEL:
        return (f"IndiGo could not find a booking for PNR {pnr} with Last Name {last}. Check that the PNR and "
                "the Last Name (surname as on the ticket) are correct, fix them in the Excel and upload again."
                + (f' IndiGo message: "{msg}"' if msg else ""))
    if status == "closed" or label == "Checkin Closed":
        closed = [j for j in journeys if j.get("state") == "closed"] or journeys
        where = "; ".join(_journey_text(j) for j in closed) or "this booking"
        return (f"Web check-in is closed for {where}. Check-in is only possible at the airport counter now.")
    if status == "not_available":
        later = [j for j in journeys if j.get("state") == "opens"] or journeys
        if later:
            return " | ".join(f"Web check-in not open yet for {_journey_text(j)}. {_opens_detail(j)}." for j in later) \
                + " Upload this Excel again after it opens."
        return f"Web check-in not open yet. {label or msg}. Upload this Excel again after it opens."
    if label == "Sector Not Found":
        return f"{msg}. Correct the Sector in the Excel (e.g. MAA-AMD) and upload again."
    if label == "Phone / Email Missing":
        return ("Check-in stopped on the Passenger Details page: Phone Number / Email ID is missing in the Excel. "
                "Add a 10-digit Phone Number and Email ID and upload again.")
    if label == "Web Checkin Button Not Found":
        return ("No Web Check-in option after Modify. The booking may be already checked in, flown, cancelled or "
                "not eligible for web check-in. Check this PNR on the IndiGo website.")
    if label in ("Check Manually", "Web Checkin Available") or status == "done":
        return f"Check-in did not finish ({label}). {msg}".strip()
    if "could not be opened" in msg or "session" in msg.lower():
        return ("IndiGo booking page did not open (IndiGo site error / session expired). "
                "Nothing is wrong with the PNR — upload again after some time.")
    step = f"Check-in stopped at: {label}. " if label and label not in ("Failed",) else ""
    text = (msg or "Failed").rstrip(" .") + "."
    return (step + text + (" Upload again later." if "attempts" in msg else "")).strip()


def _report_batch(batch: str) -> None:
    """Oru upload-oda (Excel / Single) ella rows-um mudinja apram success / fail-ah pirichu Excel:
      Web Checkin:   'Success Checkin'     / 'Incomplete Checkin'
      Boarding Pass: 'Success Download BP' / 'Incompete Download BP'
    File name: DD-MM-YYYY_HH-MM-SS_AM/PM_<count>.xlsx"""
    with ROWS_LOCK:
        rows = sorted((dict(r) for r in ROWS.values() if r.get("batch") == batch), key=lambda r: r["added"])
        if not rows or batch in REPORTED_BATCHES or any(r["status"] not in FINISHED or r.get("sched") for r in rows):
            return  # innum odudhu (illa already save aagiduchu)
        REPORTED_BATCHES.add(batch)

    if rows[0].get("kind") == "checkin":
        def success(r):
            return r["status"] == "done" and r.get("label") in SUCCESS_CHECKIN_LABELS

        def line(r):
            status = r.get("label") or {"done": "Success", "not_available": "Opens Later",
                                        "closed": "Checkin Closed"}.get(r["status"], "Failed")
            remark = r.get("message", "") if success(r) else checkin_remark(r)
            return [r["pnr"], r["last_name"], r.get("sector", ""), r.get("phone", ""), r.get("email", ""),
                    status, remark]
        head = _EXCEL_HEAD + ["Status", "Remarks"]
        ok = [line(r) for r in rows if success(r)]
        bad = [line(r) for r in rows if not success(r)]
        outputs = ((SUCCESS_CHECKIN_DIR, head, ok), (INCOMPLETE_CHECKIN_DIR, head, bad))
        sheet = "Web Checkin"
    else:  # Boarding Pass Download
        def success(r):
            return r["status"] == "done" and bool(r.get("files"))

        def status_of(r):
            if r["status"] == "done":
                return (r.get("label") or "Success") if r.get("files") else "No File Saved"
            return {"not_available": "Not Available Boarding Pass"}.get(r["status"], "Failed")

        def file_lines(r):
            """Success: ovvoru boarding pass PDF-kkum oru row, adhoda correct File Name-oda.
            File Name format: <Full Name>_<PNR>_<Sector From>.pdf"""
            out = []
            for path in r.get("files") or []:
                fname = os.path.basename(path)
                stem = os.path.splitext(fname)[0]
                passenger = stem.split(f"_{r['pnr']}")[0] if f"_{r['pnr']}" in stem else ""
                for ph in [r.get("phone", "")] + ([r["alt_phone"]] if r.get("alt_phone") else []):
                    out.append([r["pnr"], r.get("first_name", ""), r["last_name"], passenger, fname,
                                _file_sector(path, r.get("legs")) or r.get("sector", ""),
                                ph, r.get("email", ""), status_of(r), r.get("message", "")])
            return out

        # File Name Passenger Name pakkathula (Excel open pannadhum screen-la theriyum)
        ok_head = ["PNR", "First Name", "Last Name", "Passenger Name", "File Name", "Sector", "Phone Number",
                   "Email ID", "Status", "Remarks"]
        bad_head = ["PNR", "First Name"] + _EXCEL_HEAD[1:] + ["Status", "Remarks"]
        ok = [line for r in rows if success(r) for line in file_lines(r)]
        bad = [[r["pnr"], r.get("first_name", ""), r["last_name"], r.get("sector", ""), r.get("phone", ""), r.get("email", ""),
                status_of(r), r.get("message", "")] for r in rows if not success(r)]
        # Partly Saved: generate aagaadha legs (eg: BLR-MAA) Incomplete-laiyum -> apram thirumba upload
        bad += [[r["pnr"], r.get("first_name", ""), r["last_name"], l["sector"], r.get("phone", ""), r.get("email", ""),
                 "Not Available Boarding Pass", f"{l['sector']}: {l.get('message') or 'Boarding Pass Not Available'} (other legs saved)"]
                for r in rows if success(r) for l in r.get("legs") or [] if l["status"] == "not_available"]
        outputs = ((SUCCESS_BP_DIR, ok_head, ok), (INCOMPLETE_BP_DIR, bad_head, bad))
        sheet = "Boarding Pass"
        # Flown: departure kazhichu automatic-aa Flown / Un-Flown check (Settings -> Automatic Time Setup)
        # Manual upload -> download mattum (Flown / WhatsApp automatic illa)
        if (rows[0].get("run") or {}).get("mode") != "manual":
            threading.Thread(target=_schedule_flown, args=([r for r in rows if success(r)],), daemon=True).start()

    all_saved = True
    for folder, head, data in outputs:
        if data:
            try:
                name = _write_excel(folder, head, data, with_count=True, sheet=sheet)
                print(f"  Saved {os.path.basename(folder)}\\{name}")
                run = rows[0].get("run")
                if folder == SUCCESS_BP_DIR and run and automation is not None:
                    automation.save_file_run(name, {**run, "company": rows[0].get("company") or _company.ORG,
                                                    "file_id": rows[0].get("file_id")})  # WhatsApp: mode, time + company
                if folder == SUCCESS_BP_DIR and rows[0].get("held_file") and automation is not None:
                    automation.held_add_excel(rows[0]["held_file"], name)   # "Save for later" file: WhatsApp Run idhai anuppum
            except Exception:
                traceback.print_exc()
                all_saved = False

    # Incomplete Excel thirumba upload pannadhu-na: success rows Success-la, meedhi incomplete rows
    # pudhu Incomplete Excel-la save aagiduchu -> pazhaya Incomplete Excel delete.
    # (Ella rows-um report-la irundhaa mattum; "Clear finished" panni rows poyirundhaa delete pannaadhu.)
    source, expected = BATCH_SOURCE.pop(batch, ("", 0))
    if source and all_saved and len(rows) == expected:
        try:
            os.remove(source)
            print(f"  Old incomplete Excel deleted: {os.path.basename(source)}")
        except FileNotFoundError:
            pass
        except OSError as e:  # Excel-la open-la irundhaa delete aagaadhu
            print(f"  Old incomplete Excel delete aagala ({e}). Excel-ai close panni manual-aa delete pannunga.")


def _save_checkin_excel(pairs: list, result: dict) -> dict:
    """Excel save fail aanaalum check-in queue nikkaadhu; message mattum kaattum."""
    try:
        result["saved_excel"] = save_uploaded_excel(pairs)
    except Exception as e:
        traceback.print_exc()
        result["saved_excel_error"] = _error_text(e)
    return result


# --------------------------------------------------------------- Worker ----

def _set(row_id: str, **fields) -> None:
    with ROWS_LOCK:
        if row_id in ROWS:
            if ROWS[row_id].get("stopped") and fields.get("status") != "queued":
                # Stop pannadhukku apram Chrome close aagi varra errors -> "Stopped"-ai maathaadhu
                fields = {k: v for k, v in fields.items() if k not in ("status", "label", "message")}
            ROWS[row_id].update(fields)


def remember_downloads(pnr: str, paths) -> None:
    """Pudhusa save aana boarding pass PDFs -> DB-la note (oru dhadava download aanaa thirumba illa)."""
    if automation is None:
        return
    for p in paths or ():
        name = os.path.basename(p)
        m = re.search(rf"_{re.escape(pnr.upper())}_([A-Z]{{3}})", name.upper())
        automation.bp_remember(pnr, _file_passenger(p, pnr), m.group(1) if m else "", name)


def remember_folder() -> None:
    """Start aagumbodhu: Boarding Pass folder-la already irukkura PDFs ellaam DB list-la (ore dhadava, INSERT IGNORE)."""
    if automation is None:
        return
    try:
        names = os.listdir(bp.SAVE_DIR)
    except OSError:
        return
    pat = re.compile(r"_([A-Z0-9]{6})_([A-Z]{3})(?:_\d+)?\.pdf$", re.I)
    for name in names:
        m = pat.search(name)
        if m:
            remember_downloads(m.group(1), [os.path.join(bp.SAVE_DIR, name)])


def already_downloaded(pnr: str, sector: str = "", include_missing: bool = False) -> list:
    """SAVE_DIR-la indha PNR-oda boarding pass PDF already irukkaa (oru dhadava download aanadhu
    thirumba download aaga koodaadhu). File name: <Full Name>_<PNR>_<Sector From>[_2].pdf.
    Sector kuduthaa (eg: BLR-HYD) andha From (BLR) files mattum."""
    try:
        names = os.listdir(bp.SAVE_DIR)
    except OSError:
        return []
    frm = bp.parse_sector(sector)[0] if sector else ""
    pat = re.compile(rf"(?:^|_){re.escape(pnr.upper())}(?:_([A-Z]+))?(?:_\d+)?\.pdf$", re.I)
    out, seen = [], set()
    # sorted: 'X_O6K18L_DXB.pdf' munnaadi, apram 'X_O6K18L_DXB_2.pdf' ... -> copies (_2, _3) skip.
    # (_12345 = 5-digit mobile suffix = vera passenger, adhu copy illa)
    for name in sorted(names, key=lambda n: (re.sub(r"_\d{1,4}\.pdf$", ".pdf", n, flags=re.I).lower(), len(n), n)):
        m = pat.search(name)
        if m and (not frm or (m.group(1) or "").upper() == frm):
            base = re.sub(r"_\d{1,4}\.pdf$", ".pdf", name, flags=re.I).lower()
            if base in seen:
                continue
            seen.add(base)
            out.append(os.path.join(bp.SAVE_DIR, name))
    if include_missing and automation is not None:
        # Folder-la illaadha (move / delete aana) boarding passes-um: DB list-la irundhaa download aanadhu dhaan
        have = {re.sub(r"_\d{1,4}\.pdf$", ".pdf", os.path.basename(p), flags=re.I).lower() for p in out}
        for name in automation.bp_downloaded(pnr, frm):
            if re.sub(r"_\d{1,4}\.pdf$", ".pdf", name, flags=re.I).lower() not in have:
                out.append(os.path.join(bp.SAVE_DIR, name))
    return out


_already_downloaded_folder = already_downloaded


def already_downloaded(pnr: str, sector: str = "", include_missing: bool = False) -> list:
    """Same as above, but first .env GOOGLE_DRIVE / SERVER-ah check pannum (bp_storage.py):
    GOOGLE_DRIVE=True -> Google Drive folder-la irukkaa nu paakkum (illana download aagum).
    SERVER on -> already irukkura PDF server-la illana server-ku upload aagum."""
    bp.refresh_save_dir()
    out = _already_downloaded_folder(pnr, sector, include_missing)
    for p in out:
        bp.bp_storage.ensure_on_server(p)
    return out


def _incomplete_source(data: bytes, kind: str) -> str:
    """Upload aana Excel, Incomplete folder-la irukkura oru file-ae-vaa (adhe content)?
    Aamaa-na andha file path (run mudinja apram adhu delete aagi, meedhi incomplete rows mattum
    pudhu Excel-aa varum). Illana ''."""
    folder = INCOMPLETE_CHECKIN_DIR if kind == "checkin" else INCOMPLETE_BP_DIR
    try:
        names = os.listdir(folder)
    except OSError:
        return ""
    for name in names:
        path = os.path.join(folder, name)
        try:
            if (name.lower().endswith((".xlsx", ".xlsm")) and os.path.getsize(path) == len(data)
                    and open(path, "rb").read() == data):
                return path
        except OSError:
            continue
    return ""


# ---- Verify & Checkin / Verify & Download: Manual illa Automatic (Default Time / Set Time) ----
# Automatic + Set Time-la indha upload-kku mattum use aagura times (Settings maadhiriye limits)
_F = {  # key: (group, label, low, high, unit)
    "checkin.after_open_min": ("Web Checkin", "Start check-in after it opens", 0, 24 * 60, "min"),
    "checkin.retry_min": ("Web Checkin", "If still not open, try again every", 5, 24 * 60, "min"),
    "bp.after_checkin_min": ("Boarding Pass", "Download after check-in is done", 0, 24 * 60, "min"),
    "bp.interval_min": ("Boarding Pass", "If not available, try again every", 5, 24 * 60, "min"),
    "bp.max_checks": ("Boarding Pass", "Stop after", 1, 500, "tries"),
    "waas.delay_min": ("WhatsApp", "Send after download", 0, 7 * 24 * 60, "min"),
    "flown.after_dep_min": ("Flown", "Check after departure", 0, 7 * 24 * 60, "min"),
    "flown.retry_min": ("Flown", "If the check fails, try again after", 5, 24 * 60, "min"),
    "flown.max_checks": ("Flown", "Stop after", 1, 50, "tries"),
}
# Ovvoru page-la irundhu Automatic-aa odura steps (Web Checkin -> Boarding Pass -> WhatsApp -> Flown)
RUN_FIELDS = {
    "checkin": {k: v for k, v in _F.items()},
    "bp": {k: v for k, v in _F.items() if not k.startswith("checkin.") and k != "bp.after_checkin_min"},
}


def _company_times(co: str) -> dict | None:
    """Settings -> Clients -> Set Time of this company (None = not set)."""
    try:
        import clients
        return clients.company_times(co)
    except Exception as e:  # noqa: BLE001
        print(f"[web] Set Time of {co} not read ({e})")
        return None


def _login_request() -> bool:
    """Page-la login panni vandha request (token irukku). Illana PC-kulla irundhu (Settings backend / background)."""
    return bool(request.headers.get("X-Ash-Token") or request.args.get("ash_t"))


def parse_run(src, kind: str):
    """_parse_run_times + Automatic-la 'start_at' (popup-la choose panna date & time, epoch seconds).
    start_at future-la irundhaa andha neram varaikkum process start aagaadhu."""
    run, err = _parse_run_times(src, kind)
    if err or not run or run.get("mode") not in ("auto", "manual"):
        return run, err
    manual = run.get("mode") == "manual"   # "<Page> Only": popup-la Set time (Today / Tomorrow + Time) kuduthaa start_at mattum
    if not manual and str(src.get("start_set") or "") != "1":   # popup illaadha call (Records Retry ...): Settings-la save panna start
        timing = str(src.get("timing") or "default").lower()
        co = _co()
        run = dict(run, **_saved_starts(kind, co, timing in ("company", "custom") and bool(_company_times(co))))
    # start_at = process start; bp_start_at = Web Checkin Automatic-la boarding pass download start (check-in apram)
    for key, name in (("start_at", "start"), ("bp_start_at", "Boarding Pass start")):
        raw = str(src.get(key) or "").strip()
        if not raw or (key == "bp_start_at" and (kind != "checkin" or manual)):
            continue
        try:
            at = float(raw)
        except ValueError:
            return None, f"The {name} date & time is not valid."
        now = time.time()
        if at <= now + 30:   # current date & time (illa mudinjadhu) = upload pannina udane
            run.pop(key, None)
            continue
        if at > now + 60 * 86400:
            return None, f"The {name} date & time must be within the next 60 days."
        if at > now + 30:
            run = dict(run, **{key: at})
    if manual and run.get("start_at") and automation is None:   # scheduled start-ai _auto_tick dhaan start pannum
        return None, "Set time is not available (database not connected). Run it immediately instead."
    if run.get("bp_start_at") and run.get("start_at") and run["bp_start_at"] <= run["start_at"]:
        return None, "The Boarding Pass start must be later than the Web Checkin start."
    # Step Run toggles (TESEPR ID, All Process -> Set Time): ON aana step All files-la Run kudutha dhaan odum
    want = {g.strip().lower() for g in str(src.get("gates") or "").split(",") if g.strip()}
    if want and not manual:
        if _co() != _company.ORG:
            return None, "The step Run toggles are only for the TeSePr ID."
        if not run.get("times"):
            return None, "Choose Set Time to use the step Run toggles."
        steps = GATE_STEPS[kind]
        run = dict(run, gates=[g for g in steps if g in want])
        if not run["gates"]:
            run.pop("gates")
    return run, None


GATE_STEPS = {"checkin": ("checkin", "bp", "waas", "flown"), "bp": ("bp", "waas", "flown")}


def _company_gates(run, kind: str):
    """Client ID, All Process -> company Set Time: Settings > Clients > Set Time-la "Manually Run" ON aana steps."""
    if not run or run.get("mode") != "auto" or not run.get("times") or run.get("gates") or _co() == _company.ORG:
        return run
    cg = (_company_times(_co()) or {}).get("gates") or []
    gates = [g for g in GATE_STEPS.get(kind, ()) if g in cg]
    return dict(run, gates=gates) if gates else run


def _parse_run_times(src, kind: str):
    """Form / JSON-la irundhu {'mode': 'manual'} illa {'mode': 'auto', 'times': None | {...}}.
    Thappu value-na (None, error text).
    Set Time = Settings -> Clients-la andha company-kku set panna times mattum (page-la maatha mudiyaadhu).
    PC-kulla irundhu varra call (Settings backend Records retry / edit, token illa) times anuppina adhu use aagum."""
    mode = str(src.get("mode") or "").lower()
    if mode not in ("manual", "auto"):
        return None, None                      # pazhaya client -> Settings-padi (munnaadi maadhiriye)
    if mode == "manual":
        return {"mode": "manual"}, None
    timing = str(src.get("timing") or "default").lower()
    if timing == "company":   # All Process: company-oda ore time (Settings > Clients > Time Setup) - Set Time illana Default Time
        co = _co()
        saved = _company_times(co)
        if not saved:
            return {"mode": "auto", "times": None}, None
        s = automation.settings() if automation else {}
        return {"mode": "auto", "times": {k: int(saved[k]) if k in saved else (automation.num(s, k, low) if automation else low)
                                          for k, (_g, _l, low, _h, _u) in RUN_FIELDS[kind].items()}}, None
    if timing != "custom":
        return {"mode": "auto", "times": None}, None
    given = any(str(src.get(k, "")).strip() for k in RUN_FIELDS[kind])
    # TeSePr-oda sondha ID (ORG): pazhaya maadhiri popup-la type panna times. Client ID: company Set Time mattum.
    if (_login_request() and _co() != _company.ORG) or not given:
        co = _co()
        saved = _company_times(co)
        if not saved:
            return None, (f"Set Time is not set for {co} yet. Ask the TeSePr Admin "
                          "(Settings > Clients > Set Time), or choose Default Time.")
        s = automation.settings() if automation else {}
        return {"mode": "auto", "times": {k: int(saved[k]) if k in saved else (automation.num(s, k, low) if automation else low)
                                          for k, (_g, _l, low, _h, _u) in RUN_FIELDS[kind].items()}}, None
    times = {}
    for key, (group, label, low, high, unit) in RUN_FIELDS[kind].items():
        try:
            value = round(float(src.get(key, "")))
        except (TypeError, ValueError):
            return None, f"{group} - {label}: enter a number."
        if not low <= value <= high:
            return None, f"{group} - {label}: must be between {low} and {high} {'minutes' if unit == 'min' else 'tries'}."
        times[key] = value
    return {"mode": "auto", "times": times}, None


def _saved_starts(kind: str, co: str, use_company: bool) -> dict:
    """Settings-la save panna Start on / Download on (future-la irundhaa mattum) -> {'start_at': epoch, 'bp_start_at': epoch}.
    use_company: client-oda Set Time; illana Automatic Time Setup (Default Time)."""
    if automation is None:
        return {}
    src = (_company_times(co) or {}) if use_company else automation.settings()
    ck, bp_at = (automation.start_epoch(src.get(k)) for k in automation.START_KEYS)
    out = {"start_at": ck, "bp_start_at": bp_at} if kind == "checkin" else {"start_at": bp_at}
    now = time.time()
    return {k: v for k, v in out.items() if v and v > now + 30}


def _run_num(r: dict, s: dict, key: str, low: int = 0) -> int:
    """Row-kku Set Time irundhaa adhu, illana Settings value."""
    times = (r.get("run") or {}).get("times") or {}
    return max(low, int(times[key])) if key in times else automation.num(s, key, low)


import company as _company   # Company ID of the login (each company sees only its own bookings)


def _co() -> str:
    return _company.current()


def _mine(r: dict, co: str) -> bool:
    return (r.get("company") or _company.ORG) == co


def _add_rows(pairs: list, kind: str = "bp", source: str = "", run: dict | None = None,
              wait_min: int | None = None, file_id=None, need_first: bool = False, company: str | None = None) -> dict:
    """wait_min: Web Checkin mudinja apram (Automatic) Boarding Pass - udane queue pannaama N minutes kazhichu."""
    batch = uuid.uuid4().hex[:8]
    added = invalid = skipped = same_pnr = international = different = 0
    leaders: dict = {}  # Web Checkin: PNR -> indha upload-la adhoda 1st row id
    if source:  # Incomplete Excel thirumba upload -> run mudinjadhum pazhaya file delete
        BATCH_SOURCE[batch] = (source, len(pairs))
    # Boarding Pass: ore PNR-kku pala rows -> ovvoru row-um oru passenger (First + Last Name match)
    pnr_count: dict = {}
    for pnr, last, *_ in pairs:
        pnr_count[pnr] = pnr_count.get(pnr, 0) + 1
    with ROWS_LOCK:
        for row_no, (pnr, last, *contact) in enumerate(pairs, start=1):
            contact = list(contact)
            phone, email, sector, first, nat, alt = (contact + [""] * 6)[:6]  # phone/email/nat: Web Checkin
            intl = contact[6] if len(contact) > 6 else None   # Excel: raw sector-la irundhu kandupidichadhu
            other_air = contact[7] if len(contact) > 7 else ""   # 6E illaadha airline (Excel Airline column)
            if intl is None:   # Single Upload / Retry: sector-la irundhu
                intl = international_codes(sector)
            row_id = uuid.uuid4().hex
            row = {"id": row_id, "kind": kind, "pnr": pnr, "last_name": last.upper(), "status": "queued",
                   "message": "", "files": [], "batch": batch, "added": time.time() + row_no * 1e-6,
                   "phone": phone, "email": email, "sector": sector, "row_no": row_no,
                   "first_name": (first or "").upper(),
                   "per_pax": kind == "bp", "run": run,  # Boarding Pass: Excel row-la irukkura passenger mattum
                   "company": (company or _company.ORG).upper()}
            if file_id:  # Automatic check-in -> Boarding Pass: same Excel file (All files list)
                row["file_id"] = file_id
            if alt and alt != phone:  # Both: WhatsApp-la Corporate number-kkum boarding pass
                row["alt_phone"] = alt
            if kind == "checkin":  # Passenger Details-la Nationality (Excel / Single Upload; kaali-na India)
                row["nationality"] = " ".join(str(nat or "").split())
            if other_air:   # 6E (IndiGo) mattum work aagum - matha airline row kaattum, run aagaadhu
                row.update(status="error", label=AIR_LABEL, other_air=other_air, message=f"{AIR_LABEL} ({other_air})")
                different += 1
            elif not PNR_RE.match(pnr) or not last:
                row.update(status="error", label="Wrong PNR" if last else "Last Name Missing",
                           message="Invalid PNR (6 letters/numbers)" if last else "Last Name missing")
                invalid += 1
            elif need_first and not row["first_name"]:   # uploads: First Name is required
                row.update(status="error", label="First Name Missing", message="First Name missing")
                invalid += 1
            elif kind == "checkin" and intl:
                # Web Checkin: International sector -> IndiGo-la check-in panna try pannaadhu
                row.update(status="error", label=INTL_LABEL, intl=True, message=INTL_LABEL)
                international += 1
            elif kind == "bp":
                existing = already_downloaded(pnr, sector)   # folder-la ippo irukkura files mattum (delete panna thirumba download)
                if row["per_pax"]:  # indha passenger-oda file mattum (best match row-kku mattum)
                    others = [((o_contact + ["", "", "", ""])[3].upper(), o_last.upper())
                              for i, (o_pnr, o_last, *o_contact) in enumerate(pairs, start=1)
                              if o_pnr == pnr and i != row_no]
                    existing = own_passenger_files(existing, row["first_name"], row["last_name"], pnr, others,
                                                   phone=row["phone"])
                if existing:  # oru dhadava download aagiduchu -> thirumba download panna koodaadhu
                    row.update(status="done", label="Success", already=True, files=_existing_paths(existing),
                               message=f"Already downloaded earlier ({len(existing)} file"
                                       f"{'s' if len(existing) > 1 else ''}) — not downloaded again")
                    skipped += 1
            ROWS[row_id] = row
            if row["status"] == "queued" and kind == "bp" and row["per_pax"] and pnr in leaders:
                # Same PNR: 1st row login panni ellaa boarding passes-um download; indha row-kku
                # First + Last Name match aagura file (illana Not Available Boarding Pass)
                lead = ROWS[leaders[pnr]]
                lead.setdefault("followers", []).append(row_id)
                row.update(leader=lead["id"], label="Same PNR — waiting",
                           message=f"Same PNR as row {lead['row_no']}: downloaded together, "
                                   "matched by First / Last Name")
                same_pnr += 1
            elif row["status"] == "queued" and kind == "checkin" and pnr in leaders:
                # Same PNR (group booking): 1st row-oda Last Name / Phone / Email-la ore check-in
                # ("Select all" ella passengers-aiyum tick pannum). Indha row adhoda result-ai edukkum.
                lead = ROWS[leaders[pnr]]
                lead.setdefault("followers", []).append(row_id)
                row.update(leader=lead["id"], label="Same PNR — waiting",
                           message=f"Same PNR as row {lead['row_no']} ({lead['last_name']}): checked in together "
                                   "using that row's Last Name, Phone and Email")
                same_pnr += 1
            elif row["status"] == "queued":
                if kind == "checkin" or row["per_pax"]:
                    leaders[pnr] = row_id
                if wait_min is not None:
                    at = time.time() + wait_min * 60
                    row.update(status="not_available", label="Waiting after check-in", auto_at=at, message="",
                               auto="Boarding pass download at "
                                    + time.strftime("%d %b, %I:%M %p", time.localtime(at)))
                elif (run or {}).get("start_at", 0) > time.time():
                    at = run["start_at"]   # Automatic "Start at": andha date & time varaikkum wait
                    row.update(status="not_available", label="Scheduled", auto_at=at, sched=True, message="",
                               auto="Starts at " + time.strftime("%d %b %Y, %I:%M %p", time.localtime(at)))
                else:
                    WORK.put(row_id)
                added += 1
    no_contact = sum(1 for r in ROWS.values() if r["batch"] == batch and r["status"] == "queued"
                     and not r.get("leader") and not (r.get("phone") and r.get("email")))
    return {"batch": batch, "queued": added, "invalid": invalid, "no_contact": no_contact,
            "already": skipped, "same_pnr": same_pnr, "international": international,
            "different_airline": different}


def _existing_paths(paths: list) -> list:
    """Save aana file pinnaadi rename aagirundhaa (same per -> _<last5>) pudhu names-ai edukkum."""
    out = []
    for p in paths:
        if os.path.exists(p):
            out.append(p)
            continue
        stem, folder = os.path.splitext(os.path.basename(p))[0], os.path.dirname(p)
        try:
            out += [os.path.join(folder, f) for f in sorted(os.listdir(folder))
                    if re.fullmatch(re.escape(stem) + r"_\d{5}\.pdf", f)]
        except OSError:
            pass
    return list(dict.fromkeys(out))


def _file_passenger(path: str, pnr: str) -> str:
    """'Girishchand Sanjiva_O6K18L_DXB.pdf' -> 'Girishchand Sanjiva'."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return stem.split(f"_{pnr}")[0] if f"_{pnr}" in stem else ""


def name_matches(pax_name: str, first: str, last: str) -> bool:
    """Boarding pass per (eg: 'Shankararaman N') Excel First / Last Name-oda match aagudhaa.
    Space vidhyaasam paakkaadhu: 'SHANKARA RAMAN' + 'N' == 'SHANKARARAMAN N'."""
    pax = bp._name_tokens(pax_name)
    want_last, want_first = bp._name_tokens(last), bp._name_tokens(first)
    if not want_last or not pax:
        return False
    if all(w in pax for w in want_last) and all(w in pax for w in want_first):
        return True  # word-by-word match
    compact = "".join(pax)
    c_first, c_last = "".join(want_first), "".join(want_last)
    # Last Name: per-la oru word-aa (chinna initial 'N' maadhiri-na word-aave irukkanum), illana letters-aa
    last_ok = (c_last in pax) if len(c_last) <= 2 else (c_last in compact)
    first_ok = not c_first or c_first in compact
    # rendum serndhu (eg: first + last == per muzhusum, order maarinaalum)
    whole = compact in (c_first + c_last, c_last + c_first)
    return (last_ok and first_ok) or (bool(c_first) and whole)


def name_score(pax_name: str, first: str, last: str) -> int:
    """Evlo nalla match: 3 = per muzhusum same (order maarinaalum), 2 = ovvoru word-um match,
    1 = letters mattum match (eg: 'KARTHICK' 'KARTHICKNARAYANAN'-kkulla), 0 = match illa."""
    if not name_matches(pax_name, first, last):
        return 0
    pax = bp._name_tokens(pax_name)
    want_first, want_last = bp._name_tokens(first), bp._name_tokens(last)
    compact, c_first, c_last = "".join(pax), "".join(want_first), "".join(want_last)
    if sorted(pax) == sorted(want_first + want_last) or compact in (c_first + c_last, c_last + c_first):
        return 3
    if all(w in pax for w in want_last + want_first):
        return 2
    return 1


def passenger_files(files: list, first: str, last: str, pnr: str, others: list = (), phone: str = "") -> list:
    """Files-la indha passenger (First + Last Name) per-oda files mattum.

    others = adhe PNR-oda matha Excel rows [(first, last), ...]. Oru file pala rows-kku match
    aanaa, best match row-kku mattum kudukkum (eg: 'Karthicknarayanan Umakandhan' PDF ->
    KARTHICKNARAYANAN UMAKANDHAN row; KARTHICK KARTHICK row-kku illa)."""
    last5 = "".join(ch for ch in (phone or "") if ch.isdigit())[-5:]
    out = []
    for f in files:
        pax = _file_passenger(f, pnr)
        score = name_score(pax, first, last)
        if score and all(name_score(pax, o_first, o_last) <= score for o_first, o_last in others):
            # Same per-la rendu passengers-na file name-la mobile last 5 digits -> indha row phone-oda match
            m = re.search(r"_(\d{5})\.pdf$", os.path.basename(f))
            if m and last5 and m.group(1) != last5:
                continue
            out.append(f)
    return out


FUZZY_NAME_MIN = 0.85  # per spelling evlo close-aa irukkanum (1.0 = same)


def fuzzy_name_ratio(pax_name: str, first: str, last: str) -> float:
    """Spaces / order vidhyaasam illaama per letters evlo close (0..1).
    'Bandathmakuruvarakumara Sarma' vs 'BANDLAMHAKURU VARAKUMARA SARMA' -> ~0.93."""
    import difflib
    pax = "".join(bp._name_tokens(pax_name))
    f, l = "".join(bp._name_tokens(first)), "".join(bp._name_tokens(last))
    if not pax or not (f or l):
        return 0.0
    return max(difflib.SequenceMatcher(None, pax, cand).ratio() for cand in {f + l, l + f})


def closest_passenger_files(files: list, first: str, last: str, pnr: str) -> list:
    """Exact match illaadhappo: FUZZY_NAME_MIN-kku mela close-aana oru passenger-oda files (ella sectors)."""
    best, best_ratio = "", 0.0
    for f in files:
        pax = _file_passenger(f, pnr)
        ratio = fuzzy_name_ratio(pax, first, last) if pax else 0.0
        if ratio > best_ratio:
            best, best_ratio = pax, ratio
    if best_ratio < FUZZY_NAME_MIN:
        return []
    return [f for f in files if _file_passenger(f, pnr) == best]


def own_passenger_files(files: list, first: str, last: str, pnr: str, others: list = (), phone: str = "") -> list:
    """passenger_files (exact per) + adhu illana spelling konjam vera-aana close match. Matha Excel rows-kku
    exact-aa match aagura files close match-kku edukkaadhu."""
    exact = passenger_files(files, first, last, pnr, others, phone=phone)
    if exact:
        return exact
    free = [f for f in files
            if not any(name_score(_file_passenger(f, pnr), o_first, o_last) for o_first, o_last in others)]
    return closest_passenger_files(free, first, last, pnr)


def card_matches_row(card_name: str, first: str, last: str) -> bool:
    """IndiGo passenger card per (eg 'BANDATHMAKURU VARAKUMARA SARMA') indha Excel row-aa (spelling konjam vera-na-um)."""
    return bool(name_score(card_name, first, last)) or fuzzy_name_ratio(card_name, first, last) >= FUZZY_NAME_MIN


def _missing_passengers_filter(row_id: str, pnr: str, batch: str):
    """Excel thirumba upload: indha PNR-la sila passengers already download aagiyirundhaa, download aagaadha
    rows (indha row + followers) passengers cards mattum click panna filter. Ellaarum pending-na (1st upload)
    None -> munnaadi maadhiri ellaa passengers-um."""
    with ROWS_LOCK:
        lead = ROWS.get(row_id) or {}
        if not lead.get("per_pax"):
            return None
        same = [r for r in ROWS.values() if r.get("batch") == batch and r.get("pnr") == pnr and r.get("kind") == "bp"]
        done = [(r.get("first_name", ""), r.get("last_name", "")) for r in same if r.get("already")]
        pending = [(r.get("first_name", ""), r.get("last_name", "")) for r in same
                   if r["id"] == row_id or r.get("leader") == row_id]
    if not pending:
        return None

    def only(card_name: str) -> bool:
        """Excel-la kudutha passenger(s) card mattum click; matha passengers download aagaadhu."""
        if any(name_score(card_name, f, l) for f, l in done):  # already Drive-la irukkura passenger
            return False
        return any(card_matches_row(card_name, f, l) for f, l in pending)

    only.count = len(pending)
    only.names = ", ".join(f"{f} {l}".strip() for f, l in pending)
    return only


def _same_pnr_others(pnr: str, row_id: str, batch: str) -> list:
    """Indha upload-la adhe PNR-oda matha rows-oda (first, last). ROWS_LOCK hold pannirukkanum."""
    return [(r.get("first_name", ""), r.get("last_name", "")) for r in ROWS.values()
            if r.get("batch") == batch and r.get("pnr") == pnr and r["id"] != row_id]


def _legs_text(legs: list) -> str:
    """'AMD-BLR: 2 boarding passes saved | BLR-MAA: Not Available Boarding Pass'"""
    return " | ".join(f"{l['sector']}: {l['message']}" for l in legs)


def _set_from_legs(row_id: str, legs: list) -> None:
    """Sector legs result -> row status / label / message (endha sector-nu theliva)."""
    saved = [l for l in legs if l["status"] == "saved"]
    na = [l for l in legs if l["status"] == "not_available"]
    files = [f for l in saved for f in l["files"]]
    if saved and not (len(saved) < len(legs)):
        _set(row_id, status="done", label="Success", files=files, message=_legs_text(legs))
    elif saved:  # sila legs mattum (eg: AMD-BLR saved, BLR-MAA innum generate aagala)
        _set(row_id, status="done", label="Partly Saved", files=files, message=_legs_text(legs))
    elif na and len(na) == len(legs):
        _set(row_id, status="not_available", label="Not Available Boarding Pass", files=[],
             message=_legs_text(legs))
    else:  # download error (site problem) -> retry
        _set(row_id, status="error", label=None, files=[], message=_legs_text(legs))


def _file_sector(path: str, legs: list) -> str:
    return next((l["sector"] for l in legs or [] if path in l.get("files", [])), "")


def _distribute_passenger_files(leader_id: str, paths: list, legs: list | None = None, new_paths=()) -> None:
    """Boarding Pass same PNR: download aana files-ai ovvoru row-kkum First / Last Name vechu.
    Match aana row -> Saved (andha file); illana -> Not Available Boarding Pass (blue link illa)."""
    with ROWS_LOCK:
        lead = ROWS.get(leader_id) or {}
        ids = [leader_id] + list(lead.get("followers") or [])
        rows = [ROWS[i] for i in ids if i in ROWS]
    pnr = lead.get("pnr", "")
    matched = {}
    for r in rows:
        others = [(o.get("first_name", ""), o.get("last_name", "")) for o in rows if o["id"] != r["id"]]
        matched[r["id"]] = passenger_files(paths, r.get("first_name", ""), r.get("last_name", ""), pnr, others,
                                           phone=r.get("phone", ""))
    # Exact match illaadha rows: IndiGo per spelling konjam vera (eg: Excel BANDLAMHAKURU, boarding pass
    # BANDATHMAKURU) -> yaarukkum match aagaadha files-la romba close-aana per-oda file
    claimed = {f for fs in matched.values() for f in fs}
    for r in rows:
        if matched[r["id"]]:
            continue
        near = closest_passenger_files([f for f in paths if f not in claimed],
                                       r.get("first_name", ""), r.get("last_name", ""), pnr)
        if near:
            matched[r["id"]] = near
            claimed.update(near)
            print(f"  {pnr}: '{r.get('first_name', '')} {r.get('last_name', '')}' -> spelling vera, close match: "
                  + ", ".join(os.path.basename(f) for f in near))
    # Excel-la illaadha passenger file indha run-la save aagirundhaa (eg: combined PDF split) -> delete
    # Yaarukkum match aagala-na (per spelling / Excel-la per thappu) onnum delete panna koodaadhu
    nobody = not any(matched.values())
    for f in set(new_paths or ()) - claimed - {x for fs in matched.values() for x in fs}:
        if _file_passenger(f, pnr) and not nobody:  # per theriyaadha file-ai thodaadhu
            try:
                os.remove(f)
                print(f"  {pnr}: not in the Excel row -> removed {os.path.basename(f)}")
            except OSError:
                pass
    for r in rows:
        mine = matched[r["id"]]
        who = f"{r.get('first_name', '')} {r.get('last_name', '')}".strip()
        na_legs = [l["sector"] for l in legs or [] if l["status"] == "not_available"]
        na_txt = f" | {', '.join(na_legs)}: Not Available Boarding Pass" if na_legs else ""
        if mine:
            secs = sorted({_file_sector(f, legs) for f in mine} - {""})
            _set(r["id"], status="done", label="Partly Saved" if na_legs else "Success", files=mine, legs=legs or [],
                 message=f"{', '.join(secs) + ': ' if secs else ''}{len(mine)} boarding pass"
                         f"{'es' if len(mine) > 1 else ''} saved for {who}{na_txt}")
        else:
            _set(r["id"], status="not_available", label="Not Available Boarding Pass", files=[], legs=legs or [],
                 message=f"No 'Download Boarding Pass' link for {who} on the IndiGo itinerary"
                         + (f" ({', '.join(l['sector'] for l in legs)})" if legs else ""))


def _group_contacts(row: dict) -> list:
    """Same PNR rows (1st row + matha rows): [(last_name, phone, email), ...]. Passenger Details-la
    passenger per-oda Last Name match aana row-oda Phone / Email andha passenger-kku fill aagum."""
    with ROWS_LOCK:
        rows = [row] + [ROWS[f] for f in row.get("followers") or [] if f in ROWS]
        return [(r.get("last_name", ""), r.get("phone", ""), r.get("email", ""), r.get("nationality", ""))
                for r in rows]


def _sync_followers(leader_id: str) -> None:
    """Same PNR rows: 1st row (leader) mudinjadhum adhoda result-ai matha rows-kkum copy.
    Leader check-in success-na ella rows-um check-in aanadhu maadhiri."""
    with ROWS_LOCK:
        lead = ROWS.get(leader_id)
        if not lead or lead["status"] not in FINISHED:
            return
        for fid in lead.get("followers") or []:
            row = ROWS.get(fid)
            if not row or row["status"] in FINISHED:
                continue
            note = f"Same PNR as row {lead['row_no']} ({lead['last_name']})"
            row.update(status=lead["status"], label=lead.get("label"), journeys=lead.get("journeys") or [],
                       attempt=lead.get("attempt"),
                       message=f"{note} — {lead.get('message') or lead.get('label') or ''}".rstrip(" —"))


WRONG_BOOKING_LABEL = "Wrong PNR / Last Name"
INTL_LABEL = "International Not Available to Checkin"
AIR_LABEL = "Different Airline"   # Excel-la 6E (IndiGo) illaadha airline

# India airports + International check: airports.py (Flown-um idhe use pannum).
# Web Checkin: sector-la India illaadha code irundhaa = International -> check-in pannaadhu
from airports import INDIA_AIRPORTS, international_codes  # noqa: E402,F401
NO_RETRY_LABELS = {WRONG_BOOKING_LABEL, "Check Manually",  # thirumba try pannaalum maaradhu
                   "Sector Not Found"}
MAX_ROW_ATTEMPTS = 3  # Failed aanaa evlo dhadava try pannanum (success-na 1 podhum)


def process(row_id: str, shared) -> None:
    """Row-ah process panni, same PNR rows irundhaa (Web Checkin) adhe result-ai avangalukkum copy."""
    try:
        _process_row(row_id, shared)
    finally:
        _sync_followers(row_id)


def _first_row_last_name(row: dict) -> str:
    """Adhe upload-la adhe PNR-oda Excel mudhal row (row_no chinnadhu) Last Name. Andha row already
    download aagiyirundhaa-um IndiGo login-kku adhu dhaan (PNR + Last Name fill)."""
    with ROWS_LOCK:
        same = [r for r in ROWS.values() if r.get("batch") == row.get("batch") and r.get("pnr") == row.get("pnr")
                and r.get("kind") == row.get("kind") and r.get("last_name")
                and r.get("label") not in ("Wrong PNR", "Last Name Missing")]
    first = min(same, key=lambda r: r.get("row_no", 0), default=row)
    return first.get("last_name") or row["last_name"]


MAX_GROUP_ROUNDS = 40   # 4 per x 40 = 160 passengers varaikkum


def _process_row(row_id: str, shared) -> None:
    """Group check-in: 4 per mudinja apram Chrome close -> pudhu Chrome -> Excel 1st row PNR + Last Name ->
    adutha 4 per. Ovvoru round-um _process_row_attempts (failed-na 3 dhadava)."""
    with ROWS_LOCK:
        row = dict(ROWS.get(row_id) or {})
    if not row or row["status"] != "queued":
        return
    rounds, last_left = 0, None
    while True:
        _process_row_attempts(row_id, shared, row)
        with ROWS_LOCK:
            cur = dict(ROWS.get(row_id) or {})
        left = cur.get("more_left") or 0
        if not left or cur.get("stopped") or cur.get("status") != "running":
            return
        if rounds >= MAX_GROUP_ROUNDS or (last_left is not None and left >= last_left):
            _set(row_id, status="error", label="Group Check-in Stuck", more_left=0,
                 message=f"{cur.get('group_done', 0)} of {cur.get('group_total', 0)} checked in — the remaining "
                         f"{left} passengers did not change after a round. Check the booking manually.")
            return
        rounds, last_left = rounds + 1, left
        _set(row_id, more_left=0, attempt=0, label=f"{cur.get('group_done', 0)} of {cur.get('group_total', 0)} checked in")
        # Chrome close -> pudhu Chrome (adutha 4 per pudhu login-la)
        if getattr(shared, "single", False):
            old = shared.browser
            try:
                with CHROME_START_LOCK:
                    new = bp.create_chrome(shared.download_dir, batch=True)
                shared.replace_browser(new)
                if getattr(shared, "on_new_browser", None):
                    shared.on_new_browser(new)
            except Exception as e:
                _set(row_id, status="error", label=None, message=f"Chrome could not restart for the next passengers: {_error_text(e)}")
                return
            try:
                old.quit()
            except Exception:
                pass
        human_pause(3.0, 5.0)
        with ROWS_LOCK:
            row = dict(ROWS.get(row_id) or {})


def _process_row_attempts(row_id: str, shared, row: dict) -> None:
    """Oru row-ah process pannum. Failed aanaa MAX_ROW_ATTEMPTS varaikkum pudhu Chrome-la
    thirumba try pannum. Success / Not Available / Opens Later / Checkin Closed-na udane
    nikkum (adhu IndiGo-oda unmaiyaana status, failure illa)."""
    run = _process_checkin_once if row.get("kind") == "checkin" else _process_once
    login_last = _first_row_last_name(row)  # IndiGo login: indha PNR-oda Excel 1st row Last Name
    attempt_errors = []
    for attempt in range(1, MAX_ROW_ATTEMPTS + 1):
        _set(row_id, attempt=attempt)
        tab = None
        if attempt > 1 and getattr(shared, "single", False) and not shared.alive():
            # Munnaadi attempt-la Chrome close / crash aagiduchu -> retry pudhu Chrome-la
            print(f"  {row['pnr']}: Chrome session poyiduchu, pudhu Chrome open pannuren...")
            try:
                with CHROME_START_LOCK:
                    shared.replace_browser(bp.create_chrome(shared.download_dir, batch=True))
                if getattr(shared, "on_new_browser", None):
                    shared.on_new_browser(shared.browser)
            except Exception as e:
                _set(row_id, status="error", label=None, message=f"Chrome could not restart: {_error_text(e)}")
                return
        try:
            work_dir = os.path.join(bp.DOWNLOAD_ROOT, row_id)
            os.makedirs(work_dir, exist_ok=True)
            if getattr(shared, "single", False):  # 1 booking: Chrome-oda main tab-laye (ore tab)
                tab = SingleTab(shared, download_dir=work_dir)
            else:
                tab = TabDriver(shared, download_dir=work_dir)  # indha booking-kku pudhu isolated window
            run(row_id, row["pnr"], login_last, tab)
        except StaleElementReferenceException:
            # Page re-render aagi element maariduchu
            traceback.print_exc()
            _set(row_id, status="error", label=None,
                 message="The IndiGo page kept changing while it was being read (stale element).")
        except Exception as e:  # edhirpaaraadha error-um oru failed attempt
            traceback.print_exc()
            _set(row_id, status="error", label=None, message=_error_text(e))
        finally:
            if tab is not None:
                tab.quit()  # indha booking tab mattum close (Chrome illa)

        with ROWS_LOCK:
            current = dict(ROWS.get(row_id) or {})
        if current.get("status") != "error" or current.get("label") in NO_RETRY_LABELS:
            return  # Success (illa adutha 4 per / unmaiyaana status) -> innoru attempt thevai illa

        reason = current.get("message") or current.get("label") or "Failed"
        attempt_errors.append(f"{attempt}: {reason[:120]}")
        if attempt < MAX_ROW_ATTEMPTS:
            print(f"  {row['pnr']}: attempt {attempt}/{MAX_ROW_ATTEMPTS} failed ({reason}). Thirumba try pannuren...")
            _set(row_id, status="running", label="Retrying…", journeys=[], files=[],
                 message=f"Attempt {attempt} failed: {reason} — retrying ({attempt + 1}/{MAX_ROW_ATTEMPTS})…")
            human_pause(5.0, 8.0)  # IndiGo site-ku konjam gap
        else:
            _set(row_id, label=None if current.get("label") in (None, "Retrying…") else current.get("label"),
                 message=f"Failed after {MAX_ROW_ATTEMPTS} attempts. " + " | ".join(attempt_errors))


def _error_text(e: Exception) -> str:
    msg = getattr(e, "msg", None) or str(e)  # Selenium errors-la "Message: ..." prefix vendaam
    return (msg.strip().splitlines() or ["Unexpected error"])[0][:200]


def _live_saver(row_id: str, pnr: str):
    """Download nadakkumbodhe page update: ovvoru boarding pass save aanadhum andha passenger row
    (same PNR-na First / Last Name match aagura row) udane Saved + file kaattum. Ellaam mudinjadhum
    _distribute_passenger_files / _set_from_legs final result podum."""
    saved: list = []

    def on_saved(files: list, leg: str, done: int, total: int) -> None:
        for f in _existing_paths(files):  # same per -> _<last5> rename aagirundhaa pudhu name
            if f not in saved:
                saved.append(f)
        with ROWS_LOCK:
            lead = dict(ROWS.get(row_id) or {})
            group = [lead] + [dict(ROWS[f]) for f in lead.get("followers") or [] if f in ROWS]
        progress = f"{leg}: {done}/{total} saved"
        if not lead.get("per_pax"):
            _set(row_id, files=list(saved), message=f"{progress} — downloading the rest…" if done < total
                 else f"{progress} — finishing…")
            return
        ready = 0
        for r in group:
            others = [(o.get("first_name", ""), o.get("last_name", "")) for o in group if o["id"] != r["id"]]
            mine = passenger_files(saved, r.get("first_name", ""), r.get("last_name", ""), pnr, others,
                                   phone=r.get("phone", ""))
            if not mine:
                continue
            ready += 1
            if r["id"] == row_id:
                _set(row_id, files=mine)  # 1st row innum downloading (matha passengers-kkaga)
            elif r["status"] not in FINISHED or r.get("files") != mine:
                who = f"{r.get('first_name', '')} {r.get('last_name', '')}".strip()
                _set(r["id"], status="done", label="Success", files=mine,
                     message=f"{len(mine)} boarding pass{'es' if len(mine) > 1 else ''} saved for {who}")
        _set(row_id, message=f"Downloading {progress} · {ready}/{len(group)} passengers ready…")

    return on_saved


def _process_once(row_id: str, pnr: str, last: str, tab) -> None:
    """Oru PNR-kku Boarding Pass flow, batch Chrome-oda indha booking tab-la.
    Stale element vandhaa raise pannum (process() retry pannum)."""
    work_dir = os.path.join(bp.DOWNLOAD_ROOT, row_id)
    with ROWS_LOCK:
        sector = (ROWS.get(row_id) or {}).get("sector", "")
    with ROWS_LOCK:
        me = dict(ROWS.get(row_id) or {})
        others = _same_pnr_others(pnr, row_id, me.get("batch", ""))
    existing = already_downloaded(pnr, sector)   # folder-la ippo irukkura files mattum (delete panna thirumba download)
    if me.get("per_pax"):
        # Same PNR group: indha passenger-oda file mattum. Group leader-na matha passengers-kkaga
        # booking open pannanum -> skip illa.
        existing = ([] if me.get("followers") else
                    own_passenger_files(existing, me.get("first_name", ""), me.get("last_name", ""), pnr, others,
                                        phone=me.get("phone", "")))
    if existing:  # indha upload-la munnaadi vandha adhe PNR row download pannidichu
        _set(row_id, status="done", label="Success", already=True, files=_existing_paths(existing),
             message=f"Already downloaded earlier ({len(existing)} file{'s' if len(existing) > 1 else ''})"
                     " — not downloaded again")
        return
    _set(row_id, status="running", message="Opening IndiGo booking…")
    bp.STEP.cb = lambda text: _set(row_id, message=text + "…")   # IndiGo-la ippo enna step

    driver = None
    try:
        result = bp.open_booking(
            tab, pnr, last, wait_for_enter=False, download_dir=work_dir, keep_open=True,
            on_manual_needed=lambda *_: _set(
                row_id, status="manual",
                message="Auto login failed — enter PNR & Last Name in the Chrome window (2 min)"),
        )
        driver = result.pop("driver", None)
        if result.get("wrong_booking"):  # IndiGo: PNR / Last Name thappu (retry pannaadhu)
            _set(row_id, status="error", label=WRONG_BOOKING_LABEL, message=result.get("message", ""))
            return
        available = result.get("boarding_pass_available")

        if available and driver is not None:
            _set(row_id, status="downloading", message="Download → Print → Save as PDF…")
            with ROWS_LOCK:
                sector = (ROWS.get(row_id) or {}).get("sector", "")
            # PNR-la ella passengers-um; sector kuduthaa andha sector boarding pass mattum
            # Neenga kudutha sector keezha irukkura links mattum; connecting-na ovvoru leg tani-aa
            # Same per passengers-kku file name-la mobile last 5 digits: indha PNR Excel rows phones
            with ROWS_LOCK:
                bp.PHONE_HINTS[pnr.upper()] = [(r.get("first_name", ""), r.get("last_name", ""), r.get("phone", ""))
                                               for r in ROWS.values() if r.get("kind") == "bp"
                                               and r.get("pnr") == pnr and r.get("batch") == me.get("batch")]
            only = _missing_passengers_filter(row_id, pnr, me.get("batch", ""))
            if only is not None:
                _set(row_id, status="downloading",
                     message=f"Downloading only {only.names}" + (f" · {sector}" if sector else " · all sectors") + "…")
            try:  # download-ku munnaadi folder-la irundha files -> idhai ENNAIKUM delete panna koodaadhu
                before = set(os.listdir(bp.SAVE_DIR))
            except OSError:
                before = None
            paths, legs = bp.download_by_sector(driver, pnr, work_dir, sector, only=only,
                                                on_saved=_live_saver(row_id, pnr))
            paths = _existing_paths(paths)  # same per rename aana files-ai pudhu name-kku
            remember_downloads(pnr, paths)  # DB-la note -> thirumba download aagaadhu
            for leg in legs:
                leg["files"] = _existing_paths(leg.get("files") or [])
            _set(row_id, legs=legs)
            if me.get("per_pax"):
                # SAVE_DIR-la already irundha indha PNR files-um serthu (munnaadi download aanavanga)
                all_files = sorted(set(paths) | set(already_downloaded(pnr, sector)))
                # Indha run-la pudhusa create aana files mattum (already irundha / folder theriyaadha-na onnum illa)
                fresh = [] if before is None else [p for p in paths if os.path.basename(p) not in before]
                _distribute_passenger_files(row_id, all_files, legs, new_paths=fresh)
            else:
                _set_from_legs(row_id, legs)
        elif available is False:
            _set(row_id, status="not_available", label="Not Available Boarding Pass",
                 message="No 'Download Boarding Pass' link on the IndiGo itinerary — the boarding pass is not "
                         "generated yet (web check-in may be pending)")
        else:
            _set(row_id, status="error", message=result.get("message") or "Booking page could not be opened")
    except bp.BoardingPassNotAvailable as e:  # link illa / sector-kku boarding pass illa -> retry illa
        _set(row_id, status="not_available", label="Not Available Boarding Pass", message=str(e))
    except BoardingPassBlocked as e:
        _set(row_id, status="error", message=str(e))
    except StaleElementReferenceException:
        raise
    except Exception as e:
        traceback.print_exc()  # terminal-la full error (endha line-nu theriya)
        _set(row_id, status="error", message=_error_text(e))
    finally:
        bp.STEP.cb = None
        shutil.rmtree(work_dir, ignore_errors=True)  # tab-ah process() close pannum


def _sector_found(row_id: str, journeys=None, driver=None) -> None:
    """Sector kudukkaama (Any open) upload panna: IndiGo-la irundha sector(s)-ai row-la 'sector_found'-aa vekkum
    (page-la Sector column-la kaatta). Order: journeys -> booking page itinerary -> adhe PNR-oda vera row -> Records."""
    with ROWS_LOCK:
        row = dict(ROWS.get(row_id) or {})
    if not row or row.get("sector"):
        return
    secs = [f"{j.get('from')}-{j.get('to')}" for j in (journeys or []) if j.get("from") and j.get("to")]
    if not secs and driver is not None:
        try:
            secs = [f"{l['from']}-{l['to']}" for l in bp.itinerary_legs(driver)]
        except Exception:  # noqa: BLE001
            secs = []
    if not secs:
        with ROWS_LOCK:
            secs = [x.get("sector") or x.get("sector_found") for x in sorted(ROWS.values(), key=lambda x: -(x.get("added") or 0))
                    if x.get("id") != row_id and x.get("pnr") == row.get("pnr") and (x.get("sector") or x.get("sector_found"))][:1]
    if not secs and automation is not None:
        try:
            got = automation.run("SELECT Sector FROM settings_records_passengers WHERE PNR = ? AND Sector <> '' "
                                 "ORDER BY Id DESC LIMIT 1", (row.get("pnr"),), fetch=True) or []
            secs = [got[0]["Sector"]] if got else []
        except Exception:  # noqa: BLE001
            secs = []
    secs = list(dict.fromkeys(x for x in secs if x))
    if secs:
        _set(row_id, sector_found=", ".join(secs))


def _process_checkin_once(row_id: str, pnr: str, last: str, tab) -> None:
    """Oru PNR-kku Web Check-in status: login -> Get Started -> 4 sec -> Modify -> 3 sec ->
    'Web Check-in' click -> varra page-la Available / Opens <time> / Checkin Closed."""
    work_dir = os.path.join(bp.DOWNLOAD_ROOT, row_id)
    _set(row_id, status="running", message="Opening IndiGo booking…")
    bp.STEP.cb = lambda text: _set(row_id, message=text + "…")   # IndiGo-la ippo enna step

    driver = None
    try:
        result = bp.open_booking(
            tab, pnr, last, wait_for_enter=False, download_dir=work_dir, keep_open=True, purpose="checkin",
            on_manual_needed=lambda *_: _set(
                row_id, status="manual",
                message="Auto login failed — enter PNR & Last Name in the Chrome window (2 min)"),
        )
        driver = result.pop("driver", None)
        if result.get("wrong_booking"):  # IndiGo: PNR / Last Name thappu (retry pannaadhu)
            _set(row_id, status="error", label=WRONG_BOOKING_LABEL, message=result.get("message", ""))
            return

        if result.get("checkin_available") and driver is not None:
            _set(row_id, status="downloading", message="Opening Web Check-in…")
            state, label, message, journeys = check_web_checkin(driver, pnr)
            with ROWS_LOCK:
                sector = (ROWS.get(row_id) or {}).get("sector", "")
            if sector and journeys:
                # User kudutha sector journey status mattum (matha journey open-ah irundhaalum)
                idx = bp.match_journey(journeys, sector)
                if idx is None:
                    found = ", ".join(f"{j.get('from')}-{j.get('to')}" for j in journeys)
                    state, label = "unknown", "Sector Not Found"
                    message = f"Sector {sector} is not in this booking. Sectors: {found}"
                else:
                    j = journeys[idx]
                    state = {"open": "available"}.get(j["state"], j["state"])
                    label = j["label"]
                    message = (f"{j.get('from', '')} → {j.get('to', '')}: {j.get('status') or label}"
                               if state in ("unknown", "checked") else message)
            status = {"available": "done", "opens": "not_available", "closed": "closed",
                      "checked": "done"}.get(state, "error")
            # journeys irundhaa ovvoru flight details-um table-la kaattum; puriyaadha status-na
            # IndiGo page-la irukkura exact text message-aa
            _set(row_id, status=status, label=label, journeys=journeys,
                 message=message if (not journeys or state == "unknown") else "")
            _sector_found(row_id, journeys=journeys)
            if state == "checked":  # IndiGo: already web check-in aagiduchu ("Undo check-in")
                _set(row_id, status="done", label=ALREADY_CHECKIN_LABEL,
                     message=message or "Web check-in is already done for this booking")
                return
            if state == "available":
                # Passenger boxes tick panni 'Check - in' click (adhukku mela pogaadhu)
                _set(row_id, status="downloading", label="Selecting passengers…",
                     message="Ticking passenger boxes and clicking Check-in…")
                group: dict = {}
                ok, msg = select_passengers_and_click_checkin(driver, pnr, journeys, sector,
                                                              limit=bp.GROUP_CHECKIN_SIZE, info=group)
                if ok == bp.AUTO_CHECKIN_SCHEDULED:
                    # IndiGo "Auto Check-in Scheduled" -> already check-in success (Success Checkin Excel)
                    _set(row_id, status="done", label=ALREADY_CHECKIN_LABEL, message=msg)
                    return
                label = "Check-in Clicked" if ok else "Check-in Not Clicked"
                if ok:
                    # Add-ons -> Next, Seat Selection -> Next (adhukku mela pogaadhu)
                    next_ok, next_msg, last_done = click_checkin_next_steps(
                        driver, pnr, on_step=lambda page: _set(
                            row_id, status="downloading", label="Clicking Next…",
                            message=f"Clicking Next on {page}…"))
                    ok = next_ok
                    label = (f"{last_done} Next Clicked" if next_ok
                             else f"Next Not Clicked{f' (after {last_done})' if last_done else ''}")
                    msg = f"{msg}. {next_msg}"
                    with ROWS_LOCK:
                        row = dict(ROWS.get(row_id) or {})
                    if ok and (row.get("phone") or row.get("email")):
                        # Passenger Details (Step 3/4): Mobile No. / Email fill -> Next
                        _set(row_id, status="downloading", label="Filling details…",
                             message="Filling Mobile No. and Email on Passenger Details…")
                        # Excel-la same PNR rows irundhaa: 1st passenger mattum fill + "Copy Mobile
                        # Number and Email for all passengers" tick (matha passengers thani-aa illa)
                        copy_all = bool(row.get("followers")) or bool(group.get("open_total", 0) > 1)
                        # Group: Excel 1st row-oda Phone / Email ellaarukkum ("Copy for all")
                        # contacts: Last Name match aana passenger-kku andha row-oda Nationality
                        fill_ok, fill_msg = fill_passenger_contact(
                            driver, pnr, row.get("phone", ""), row.get("email", ""),
                            contacts=_group_contacts(row), copy_all=copy_all,
                            nationality=row.get("nationality", ""))
                        ok = fill_ok
                        label = "Details Filled" if fill_ok else "Details Not Filled"
                        msg = f"{msg}. {fill_msg}"
                        if fill_ok:
                            # Page end-ku scroll -> rendu consent boxes tick
                            _set(row_id, status="downloading", label="Ticking boxes…",
                                 message="Ticking the consent boxes on Passenger Details…")
                            fill_ok, box_msg = tick_consent_boxes(driver, pnr)
                            msg = f"{msg}. {box_msg}"
                            ok = fill_ok
                            label = "Details Filled" if fill_ok else "Consent Not Ticked"
                        if fill_ok:
                            _set(row_id, status="downloading", label="Clicking Next…",
                                 message="Clicking Next on Passenger Details…")
                            pd_ok, pd_msg = click_bottom_next(
                                driver, pnr, "Passenger Details",
                                on_wait=lambda s, retry=0: _set(
                                    row_id, status="downloading", label="IndiGo saving…",
                                    message=(f"IndiGo said 'Something went wrong' — clicking Next again "
                                             f"(try {retry}/{bp.NEXT_ERROR_RETRIES}) on the same page…" if retry else
                                             f"Next clicked — IndiGo is still saving all passengers' details "
                                             f"({s}s). Waiting, not restarting…")))
                            ok = pd_ok
                            label = "Passenger Details Next Clicked" if pd_ok else "Details Filled, Next Not Done"
                            msg = f"{msg}. {pd_msg}"
                            if pd_ok:
                                # Step 4/4 Dangerous goods: scroll -> box tick -> Agree and Continue
                                _set(row_id, status="downloading", label="Agree and Continue…",
                                     message="Ticking the dangerous goods box and clicking Agree and Continue…")
                                dg_ok, dg_msg = accept_dangerous_goods(driver, pnr)
                                ok = dg_ok
                                label = "Agree and Continue Clicked" if dg_ok else "Agree Not Clicked"
                                msg = f"{msg}. {dg_msg}"
                    elif ok:
                        label = "Phone / Email Missing"
                        msg += ". Stopped on Passenger Details: no Phone Number / Email ID for this booking"
                left = group.get("remaining", 0)
                with ROWS_LOCK:
                    g = dict(ROWS.get(row_id) or {})
                total = g.get("group_total") or group.get("open_total", 0)
                done_n = (g.get("group_done") or 0) + (group.get("selected", 0) if ok else 0)
                if ok and left:
                    # Indha 4 per mudinjuduchu -> Chrome close panni adutha 4 per (process_row thirumba odum)
                    nxt = min(bp.GROUP_CHECKIN_SIZE, left)
                    _set(row_id, status="running", label=f"{done_n} of {total} checked in", more_left=left,
                         group_total=total, group_done=done_n,
                         message=f"{done_n} of {total} passengers checked in — closing Chrome and starting the next {nxt}…")
                    return
                if ok and g.get("group_done"):
                    msg = f"All {done_n} passengers checked in, {bp.GROUP_CHECKIN_SIZE} at a time. {msg}"
                _set(row_id, status="done" if ok else "error", label=label, message=msg,
                     group_done=done_n if ok else g.get("group_done", 0), more_left=0)
        elif result.get("boarding_pass_available"):
            _set(row_id, status="done", label="Already Checked In",
                 message="Boarding pass is already available for this booking")
            _sector_found(row_id, driver=driver)
        elif result.get("checkin_available") is False:
            _set(row_id, status="error", label="Web Checkin Button Not Found",
                 message="No Web Check-in button after Modify (page saved in downloads/debug)")
        else:
            _set(row_id, status="error", message=result.get("message") or "Booking page could not be opened")
    except StaleElementReferenceException:
        raise
    except Exception as e:
        traceback.print_exc()
        _set(row_id, status="error", label="Failed", message=_error_text(e))
    finally:
        bp.STEP.cb = None
        shutil.rmtree(work_dir, ignore_errors=True)  # tab-ah process() close pannum


BATCH_SIZE = 1                # ore neram 1 booking (one by one, ore Chrome tab)
BATCH_START_GAP = (2.0, 4.0)  # ovvoru tab start aagumbodhu gap (20 login ore second-la poga vendaam)


def run_batch(row_ids: list) -> None:
    """Ore Chrome open panni, ovvoru booking-kkum tani tab-la ore neram (parallel) run pannum.
    Ella bookings-um (retries serthu) mudinja apram dhaan Chrome close aagum."""
    row_ids = [r for r in row_ids if (ROWS.get(r) or {}).get("status") == "queued"]
    if not row_ids:
        return
    batch_dir = os.path.join(bp.DOWNLOAD_ROOT, "batch_" + uuid.uuid4().hex[:8])
    print(f"\n=== Batch: {len(row_ids)} bookings, ore Chrome-la ===")
    browser = shared = watcher = None
    try:
        with CHROME_START_LOCK:  # 2 Chrome ore neram start aagaama (driver file patch clash)
            browser = bp.create_chrome(batch_dir, batch=True)
        shared = BatchShared(browser, batch_dir)
        for row_id in row_ids:
            ACTIVE_CHROME[row_id] = shared
        shared.single = len(row_ids) == 1  # one by one: tani window venaam, ore tab podhum
        browsers = [browser]
        shared.on_new_browser = browsers.append  # retry-la pudhu Chrome open aanaa adhaiyum close panna
        # Web Checkin + Boarding Pass: advertisement tabs open aanaa udane background-la close
        # (tab switch illa). Boarding pass PDF / print / download links-ai thodaadhu (tabs.KEEP_URL_RE).
        watcher = AdTabWatcher(shared)
        watcher.start()
        threads = []
        for i, row_id in enumerate(row_ids):
            if i:
                human_pause(*BATCH_START_GAP)
            t = threading.Thread(target=process, args=(row_id, shared), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
    except Exception as e:  # Chrome open aagala -> indha batch rows ellam failed
        traceback.print_exc()
        for row_id in row_ids:
            if (ROWS.get(row_id) or {}).get("status") in ("queued", "running"):
                _set(row_id, status="error", label=None, message=f"Chrome could not start: {_error_text(e)}")
    finally:
        for row_id in row_ids:
            ACTIVE_CHROME.pop(row_id, None)
        if watcher is not None:
            watcher.stop()
            watcher.join(timeout=5)
        if shared is not None:
            shared.close()
        # Retry-la pudhu Chrome open aagirundhaa adhaiyum serthu close
        for b in {id(x): x for x in (browser, getattr(shared, "browser", None)) if x is not None}.values():
            try:
                b.quit()
            except Exception:
                pass
        shutil.rmtree(batch_dir, ignore_errors=True)
        print("=== Batch mudinjuduchu, Chrome close aachu ===\n")
        for row_id in row_ids:  # Chrome start aagaama fail aanaalum same PNR rows-kku result
            _sync_followers(row_id)
        _track_rows(row_ids, wait=True)  # persist final status before reporting the batch complete
        # Upload-oda ella rows-um mudinjaa Success / Incomplete Excel (rendu page-kkum)
        for upload_batch in {(ROWS.get(r) or {}).get("batch") for r in row_ids}:
            if upload_batch:
                _report_batch(upload_batch)


# Default Chrome windows for when the shared settings database is unavailable.
# Settings -> Automatic Time Setup controls the live limits.
LANE_CHROMES = {"bp": 2, "checkin": 1}
MAX_LANE_CHROMES = 15
LANES = {kind: queue.Queue() for kind in LANE_CHROMES}
CHROME_START_LOCK = threading.Lock()  # rendu Chrome ore second-la start aaga vendaam (driver patch clash)
_PNR_LOCKS: dict = {}
_PNR_LOCKS_GUARD = threading.Lock()


def _lane_parallel(kind: str) -> int:
    if automation is None:
        return LANE_CHROMES[kind]
    return max(1, min(MAX_LANE_CHROMES,
                      automation.num(automation.settings(), f"{kind}.parallel", LANE_CHROMES[kind])))


# Settings -> Clients -> Chrome Windows: oru company-oda bookings ore neram max ivlo Chrome (common limit-kkulla)
_CO_RUNNING: dict = {}          # (kind, company) -> ippo odura Chrome count
_CO_RUNNING_LOCK = threading.Lock()


def _company_limit(kind: str, co: str) -> int | None:
    try:
        import clients
        return (clients.company_windows(co) or {}).get(f"{kind}.parallel")
    except Exception:  # noqa: BLE001
        return None


def _co_take(kind: str, co: str) -> bool:
    """Indha company-kku innum oru Chrome edukkalaamaa? Aamaa-na count +1."""
    limit = _company_limit(kind, co)
    with _CO_RUNNING_LOCK:
        n = _CO_RUNNING.get((kind, co), 0)
        if limit and n >= limit:
            return False
        _CO_RUNNING[(kind, co)] = n + 1
        return True


def _co_give(kind: str, co: str) -> None:
    with _CO_RUNNING_LOCK:
        _CO_RUNNING[(kind, co)] = max(0, _CO_RUNNING.get((kind, co), 0) - 1)


def _pnr_lock(pnr: str) -> threading.Lock:
    """Adhe PNR rendu Chrome-la ore neram download aaga koodaadhu (duplicate file)."""
    with _PNR_LOCKS_GUARD:
        return _PNR_LOCKS.setdefault(pnr, threading.Lock())


def _lane_worker(kind: str, worker_index: int) -> None:
    """Indha lane-oda queue-la irundhu oru booking eduthu tani Chrome-la run; mudinjadhum Chrome
    close aagi adutha booking. Settings-la irukkura limit-ai vida adhiga workers idle-aa irukkum."""
    lane = LANES[kind]
    while True:
        if worker_index >= _lane_parallel(kind):
            time.sleep(1)
            continue
        try:
            row_id = lane.get(timeout=1)
        except queue.Empty:
            continue
        co = ((ROWS.get(row_id) or {}).get("company") or _company.ORG).upper()
        if not _co_take(kind, co):          # indha company-oda Chrome limit full -> queue-la thirumba, apram
            lane.put(row_id)
            lane.task_done()
            time.sleep(1)
            continue
        try:
            pnr = (ROWS.get(row_id) or {}).get("pnr", "")
            with _pnr_lock(pnr):
                run_batch([row_id])
        except Exception:
            traceback.print_exc()
        finally:
            _co_give(kind, co)
            lane.task_done()
            WORK.task_done()
        if not lane.empty():
            human_pause(3.0, 6.0)  # booking-ku naduvula konjam gap


def worker() -> None:
    """WORK queue-la irundhu bookings-ai avanga page lane-kku anuppum:
    Settings-la set panna Chrome window limit-ai use pannum."""
    for kind in LANE_CHROMES:
        for i in range(MAX_LANE_CHROMES):
            threading.Thread(target=_lane_worker, args=(kind, i), daemon=True,
                             name=f"{kind}-chrome-{i + 1}").start()
    while True:
        row_id = WORK.get()
        kind = (ROWS.get(row_id) or {}).get("kind", "bp")
        LANES[kind if kind in LANES else "bp"].put(row_id)


# ------------------------------------------------ Automatic Time Setup ----
# Settings -> Automatic Time Setup (portal). Ovvoru 30 second-um:
#   Web Checkin   'Opens Later' rows   -> check-in open aana time + N min-la automatic-aa thirumba queue
#   Boarding Pass 'Not Available' rows -> every N min thirumba queue (max N dhadava)
# Row-la "auto" = UI-la kaattura reason (eppo / yen automatic-aa odum).

AUTO_TICK_SECONDS = 30


def _fmt(when) -> str:
    """datetime -> '20 Nov, 10:35 AM'"""
    return when.strftime("%d %b, %I:%M %p")


def _checkin_opens_at(row: dict):
    """Indha row-oda sector journey (illana 'Opens Later' journeys) check-in eppo open aagum."""
    journeys = row.get("journeys") or []
    if row.get("sector") and journeys:
        idx = bp.match_journey(journeys, row["sector"])
        if idx is not None:
            journeys = [journeys[idx]]
    later = [j for j in journeys if j.get("state") == "opens"] or journeys
    times = [w for w in (_opens_when(j) for j in later) if w]
    if not times and row.get("label"):
        times = [w for w in [_opens_when({"label": row["label"]})] if w]
    return min(times) if times else None


def _auto_tick() -> None:
    import datetime as dt
    s = automation.settings()
    now = dt.datetime.now()
    requeue, logs, changed, start_now = [], [], [], []
    with ROWS_LOCK:
        for r in ROWS.values():
            if r.get("leader"):
                continue  # same PNR rows: 1st row (leader) kooda serndhu odum
            ref = f"{r['pnr']} / {r['last_name']}"
            kind, status = r.get("kind"), r["status"]

            # Automatic "Start at" date & time: andha neram vandhadhum dhaan process start
            if r.get("sched"):
                if status != "not_available" or not r.get("auto_at"):
                    r["sched"] = False   # Stop / Retry pannitaanga
                elif now.timestamp() >= r["auto_at"]:
                    r["sched"] = False
                    r.update(status="queued", label="", message="", attempt=0, auto_at=None,
                             auto=f"Started at the scheduled time {_fmt(now)}")
                    start_now.append(r["id"])
                    logs.append((kind, ref, "Started", r["auto"]))
                continue

            # Automatic-aa odina row mudinjaa -> Records-la result
            if r.get("auto_running") and status in FINISHED:
                r["auto_running"] = False
                if kind == "checkin":
                    ok = status == "done" and r.get("label") in SUCCESS_CHECKIN_LABELS
                    logs.append(("checkin", ref, "Checked In" if ok else "Check-in Not Done",
                                 r.get("label") or r.get("message") or status))
                    r["auto"] = f"Automatic check-in finished at {_fmt(now)}" if ok else ""
                else:
                    ok = status == "done" and bool(r.get("files"))
                    logs.append(("bp", ref, "Downloaded" if ok else "Still Not Available",
                                 f"check {r.get('auto_checks', 0)}: " + (r.get("message") or r.get("label") or status)))
                    r["auto"] = f"Downloaded by automatic check {r.get('auto_checks', 0)} at {_fmt(now)}" if ok else ""

            if status != "not_available" or kind not in ("checkin", "bp"):
                continue
            mode = (r.get("run") or {}).get("mode")
            if mode == "manual":  # Manual-aa start pannadhu -> automatic re-check illa
                if not r.get("auto"):
                    r["auto"] = "Manual run — no automatic re-check. Upload again to check later."
                continue
            if mode != "auto" and not automation.on(s, kind):
                if r.get("auto_at"):
                    r["auto_at"] = None
                    r["auto"] = "Automatic " + ("check-in" if kind == "checkin" else "re-check") + \
                                " is OFF (Settings → Automatic Time Setup)"
                continue

            if kind == "checkin":
                if not r.get("auto_at"):
                    opens = _checkin_opens_at(r)
                    after = dt.timedelta(minutes=_run_num(r, s, "checkin.after_open_min"))
                    retry = dt.timedelta(minutes=_run_num(r, s, "checkin.retry_min", 5))
                    if opens and (opens + after > now or not r.get("auto_runs")):
                        at = max(opens + after, now)
                        reason = f"Web check-in opens {_fmt(opens)} — automatic check-in at {_fmt(at)}"
                    else:  # time theriyala / already try pannom, innum open aagala
                        at = now + retry
                        reason = (f"Check-in not open yet (opening time not shown) — automatic check again at {_fmt(at)}"
                                  if not opens else
                                  f"Still not open after the opening time — automatic check again at {_fmt(at)}")
                    r["auto_at"], r["auto"] = at.timestamp(), reason
                    logs.append(("checkin", ref, "Scheduled", reason))
                    changed.append(r["id"])
                elif now.timestamp() >= r["auto_at"]:
                    requeue.append(r["id"])
            else:
                checks, limit = r.get("auto_checks", 0), _run_num(r, s, "bp.max_checks", 1)
                if checks >= limit:
                    if r.get("auto_at") is not False:
                        r["auto_at"] = False
                        r["auto"] = f"Automatic checks stopped after {checks} tries " +                                     ("(your Set Time limit)" if (r.get("run") or {}).get("times") else "(limit in Settings)")
                        logs.append(("bp", ref, "Stopped", r["auto"]))
                    continue
                if not r.get("auto_at"):
                    at = now + dt.timedelta(minutes=_run_num(r, s, "bp.interval_min", 5))
                    r["auto_at"] = at.timestamp()
                    r["auto"] = f"Not available yet — automatic check {checks + 1}/{limit} at {_fmt(at)}"
                    logs.append(("bp", ref, "Scheduled", r["auto"]))
                    changed.append(r["id"])
                elif now.timestamp() >= r["auto_at"]:
                    requeue.append(r["id"])

        # Due rows -> pudhu batch (mudinjadhum pudhu Success / Incomplete Excel varum) -> queue
        batches = {}
        for row_id in requeue:
            r = ROWS[row_id]
            batch = batches.setdefault(r["kind"], uuid.uuid4().hex[:8])
            ref = f"{r['pnr']} / {r['last_name']}"
            if r["kind"] == "checkin":
                r["auto_runs"] = r.get("auto_runs", 0) + 1
                r["auto"] = f"Automatic check-in started at {_fmt(now)}"
            else:
                r["auto_checks"] = r.get("auto_checks", 0) + 1
                r["auto"] = f"Automatic check {r['auto_checks']} started at {_fmt(now)}"
            logs.append((r["kind"], ref, "Started", r["auto"]))
            r.update(status="queued", label="", message="", attempt=0, batch=batch, auto_at=None, auto_running=True)
            for fid in r.get("followers") or []:
                f = ROWS.get(fid)
                if f:
                    f.update(status="queued", label="Same PNR — waiting", batch=batch, auto=r["auto"],
                             message=f"Same PNR as row {r['row_no']}: runs together")
        # Automatic upload: check-in success -> 'Download after check-in' minutes kazhichu Boarding Pass
        chain = {}
        for r in ROWS.values():
            run = r.get("run") or {}
            if (r.get("kind") == "checkin" and run.get("mode") == "auto" and not r.get("chained")
                    and r["status"] == "done" and r.get("label") in SUCCESS_CHECKIN_LABELS):
                chain.setdefault(r["batch"], []).append(r)
        bp_jobs, gate_wait = [], {}
        for batch, done_rows in chain.items():
            if any(x["status"] not in FINISHED for x in ROWS.values() if x.get("batch") == batch):
                continue  # same upload-la innum odudhu -> adutha tick
            for r in done_rows:
                r["chained"] = True
            leads = list(done_rows)  # ovvoru passenger-kkum avanga boarding pass mattum (same PNR -> 1st row login)
            fid = leads[0].get("file_id") if leads else None
            if leads and "bp" in ((leads[0].get("run") or {}).get("gates") or []) and \
                    gate_wait.setdefault(fid, automation.gate_pending(fid, "bp")):
                for r in leads:   # Boarding Pass toggle ON: Boarding Pass page All files-la Run kudutha dhaan download
                    r["gate_bp"] = True
                    logs.append(("bp", f"{r['pnr']} / {r['last_name']}", "Waiting for Run",
                                 "Check-in done — choose this file in Boarding Pass › All files and press Run"))
                _PAGE_FILES.clear()
                continue
            if leads:
                wait = _run_num(leads[0], s, "bp.after_checkin_min")
                bp_at = (leads[0].get("run") or {}).get("bp_start_at") or 0
                if bp_at > time.time() + wait * 60:   # "Download on" date & time: andha neram varaikkum wait
                    wait = round((bp_at - time.time()) / 60, 2)
                bp_jobs.append(([(r["pnr"], r["last_name"], r.get("phone", ""), r.get("email", ""),
                                  r.get("sector", ""), r.get("first_name", ""), "", r.get("alt_phone", ""))
                                 for r in leads],
                                leads[0]["run"], wait, [f"{r['pnr']} / {r['last_name']}" for r in leads],
                                leads[0].get("file_id"), leads[0].get("company")))
    for pairs, run, wait, refs, file_id, co in bp_jobs:
        res = _add_rows(pairs, "bp", run=run, wait_min=wait, file_id=file_id, company=co)
        with ROWS_LOCK:
            new_ids = [k for k, x in ROWS.items() if x.get("batch") == res["batch"]]
        _track_rows(new_ids)  # Records: already downloaded-na udane Success (illana Pending)
        _report_batch(res["batch"])  # already downloaded-na udane Success Excel
        for ref in refs:
            logs.append(("bp", ref, "Scheduled", f"Check-in done — boarding pass download in {wait} min"))
    for row_id in requeue + start_now:
        WORK.put(row_id)
    if changed:
        _track_rows(changed)  # Records: Pending + eppo automatic-aa odum-nu reason
    with ROWS_LOCK:  # Records-la "Automatic · Default Time / Set Time" badge
        modes = {f"{x['pnr']} / {x['last_name']}": "auto-set" if (x.get("run") or {}).get("times") else "auto-default"
                 for x in ROWS.values()}
    for item in logs:
        automation.log(*item, mode=modes.get(item[1], "auto-default"))


def auto_loop() -> None:
    """Automatic Time Setup background loop (web.py start aagumbodhu)."""
    if automation is None:
        return
    time.sleep(5)
    while True:
        try:
            _auto_tick()
        except Exception:
            traceback.print_exc()
        time.sleep(AUTO_TICK_SECONDS)


def _schedule_flown(rows: list) -> None:
    """Download aana boarding passes -> Flown auto-check queue (departure time PDF-la irundhu)."""
    if automation is None:
        return
    for r in rows:
        for path in r.get("files") or []:
            try:
                automation.schedule_flown(r["pnr"], r["last_name"], _file_passenger(path, r["pnr"]),
                                          _file_sector(path, r.get("legs")) or r.get("sector", ""), path,
                                          first_name=r.get("first_name", ""),
                                          run_opts=dict(r["run"], file_id=r.get("file_id")) if r.get("run") else None)
            except Exception:
                traceback.print_exc()


# ------------------------------------------------------------ Records page ----
# Settings -> Records: ovvoru upload file-kkum ID + passengers + Check-in / Boarding Pass status.

def _register_upload(batch: str, file_name: str, kind: str, run: dict | None = None) -> None:
    """Upload aana file-ai DB-la save (ID automatic) + passengers-oda mudhal status.
    run -> Records-la Manual / Automatic (Default Time / Set Time) + andha neram use aana times."""
    if automation is None:
        return
    mode = automation.mode_code(run)
    times = None
    if mode == "auto-set":
        times = dict(run["times"])
        if run.get("gates"):   # Step Run toggles: RunTimes-la "_gates" / "_ran" (All files-la Run)
            times.update(_gates=list(run["gates"]), _ran={})
    elif mode == "auto-default":  # Settings-la ippo irukkura times (apram maathinaalum record maaraadhu)
        s = automation.settings()
        times = {k: automation.num(s, k, low) for k, (_g, _l, low, _h, _u) in RUN_FIELDS[kind].items()}
    with ROWS_LOCK:
        rows = sorted((r for r in ROWS.values() if r.get("batch") == batch), key=lambda r: r.get("row_no", 0))
        pax = [(r.get("row_no"), r["pnr"], r.get("first_name", ""), r["last_name"], r.get("sector", ""),
                r.get("phone", ""), r.get("email", "")) for r in rows]
        ids = [r["id"] for r in rows]
    co = next((r.get("company") for r in ROWS.values() if r.get("batch") == batch and r.get("company")), None)
    for row_id in ids:   # DB save aagalana / apram missing aanaa _heal_records() idha vechu thirumba create pannum
        _set(row_id, file_name=file_name)
    file_id = automation.register_upload(file_name, kind, batch, pax, mode, times, company=co)
    if file_id:
        for row_id in ids:
            _set(row_id, file_id=file_id)
    _track_rows(ids)


def _heal_records() -> int:
    """Queue-la irukkura file DB Records-la illana (save aagala / missing aachu) thirumba create - adhe File ID-la.
    Records-la Delete panna file (settings_records_deleted) thirumba varaadhu. Created count return."""
    if automation is None:
        return 0
    with ROWS_LOCK:
        groups = {}
        for r in ROWS.values():
            if r.get("kind") not in ("checkin", "bp") or not (r.get("file_id") or r.get("file_name")):
                continue
            key = ("id", r["file_id"]) if r.get("file_id") else ("batch", r.get("batch"))
            groups.setdefault(key, []).append(dict(r))
    if not groups:
        return 0
    ids = sorted({k[1] for k in groups if k[0] == "id"})
    marks = ",".join("?" * len(ids))
    try:
        have = {x["FileId"] for x in automation.run(
            f"SELECT FileId FROM settings_records_files WHERE FileId IN ({marks})", tuple(ids), fetch=True) or []} if ids else set()
        gone = {x["FileId"] for x in automation.run(
            f"SELECT FileId FROM settings_records_deleted WHERE FileId IN ({marks})", tuple(ids), fetch=True) or []} if ids else set()
    except Exception:  # noqa: BLE001  (MySQL off -> apram try)
        return 0
    made = 0
    for (how, key), rows in groups.items():
        if how == "id" and (key in have or key in gone):
            continue
        rows.sort(key=lambda r: (r.get("row_no") or 0, r.get("added") or 0))
        first = rows[0]
        pnrs = sorted({r["pnr"] for r in rows})
        name = first.get("file_name") or (f"Single Upload - {pnrs[0]}" if len(pnrs) == 1 else f"Recovered file {key}")
        pax = [(r.get("row_no"), r["pnr"], r.get("first_name", ""), r["last_name"], r.get("sector", ""),
                r.get("phone", ""), r.get("email", "")) for r in rows]
        added = min((r.get("added") or 0) for r in rows)
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(added)) if added else None
        co = next((r.get("company") for r in rows if r.get("company")), None)
        try:
            new_id = automation.register_upload(name, first["kind"], first.get("batch") or "", pax,
                                                automation.mode_code(first.get("run")), None, company=co,
                                                file_id=key if how == "id" else None, uploaded_at=at)
        except Exception as e:  # noqa: BLE001
            print(f"[records] file not recovered ({e})")
            continue
        if not new_id:
            continue
        made += 1
        for r in rows:
            _set(r["id"], file_id=new_id, file_name=name)
        _track_rows([r["id"] for r in rows])
        print(f"[records] {name}: Records-la missing-aa irundhuchu -> File #{new_id} thirumba create pannachu")
    if made:
        _PAGE_FILES.clear()
    return made


def _heal_records_loop() -> None:
    """Start aagi 20 sec apram, apram ovvoru 2 nimisham: missing Records file-ai thirumba create."""
    time.sleep(20)
    with ROWS_LOCK:   # munnaadi "Any open"-aa mudinja checkin rows: sector kandupidichu kaatta (oru dhadava)
        old = [(r["id"], r.get("journeys")) for r in ROWS.values() if r.get("kind") == "checkin"
               and r.get("status") == "done" and not r.get("sector") and not r.get("sector_found")]
    for row_id, journeys in old:
        try:
            _sector_found(row_id, journeys=journeys)
        except Exception:  # noqa: BLE001
            pass
    while True:
        try:
            _heal_records()
        except Exception as e:  # noqa: BLE001
            print(f"[records] check failed ({e})")
        time.sleep(120)


def _stage_status(r: dict) -> tuple:
    """Row -> (stage, Success / Pending / Failed, remark)."""
    status = r.get("status")
    if r.get("kind") == "checkin":
        if status == "done" and r.get("label") in SUCCESS_CHECKIN_LABELS:
            return "checkin", "Success", r.get("label") or ""
        if status in ("queued", "running", "manual", "downloading"):
            return "checkin", "Pending", "Checking now"
        if status == "stopped":
            return "checkin", "Failed", "Stopped By User"
        if status == "not_available":
            return "checkin", "Pending", r.get("auto") or checkin_remark(r)
        return "checkin", "Failed", checkin_remark(r)
    if status == "done" and (r.get("files") or r.get("already")):
        names = ", ".join(os.path.basename(f) for f in r.get("files") or []) or "file moved from the folder"
        return "bp", "Success", f"{'Already downloaded' if r.get('already') else 'Downloaded'}: {names}"
    if status in ("queued", "running", "manual", "downloading"):
        return "bp", "Pending", "Downloading now"
    if status == "stopped":
        return "bp", "Failed", "Stopped By User"
    if status == "not_available":
        return "bp", "Pending", r.get("auto") or r.get("message") or "Boarding pass not available yet"
    return "bp", "Failed", r.get("message") or r.get("label") or "Download failed"


def _track_rows(row_ids: list, wait: bool = False) -> None:
    """Queue status updates in order; optionally wait until the final state is persisted."""
    if automation is None:
        return
    with ROWS_LOCK:
        ids = list(dict.fromkeys(i for r in row_ids for i in [r] + list((ROWS.get(r) or {}).get("followers") or [])))
        snap = [dict(ROWS[i]) for i in ids if i in ROWS]

    def work():
        for r in snap:
            stage, st, remark = _stage_status(r)
            automation.track(r["pnr"], r.get("first_name", ""), r["last_name"], stage, st, remark)
    future = _RECORD_TRACKER.submit(work)
    if wait:
        future.result()


# --------------------------------------------------------------- Routes ----

def _kind() -> str:
    return "checkin" if request.args.get("kind") == "checkin" else "bp"


# Browser tab icon: page logo maadhiri (gradient box + white plane)
FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><image href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQUAAAAJcEhZcwAADsMAAA7DAcdvqGQAAAieSURBVHhe7ZtrUJNXGscze5m9dXc/1A/baTv7ZWe2+2V33NkZbQUkyq0V1+JlXXXaqlXcztpaZuo4bQcR0Xqja+1qYbYVjDdsVZQiK1VALiEBEsgFDJAQyEUIuUDI/Qr/PSc5KIgBdPtBSH4zZyacc95wnv95nuecvO95OTOxdi1+fOKE5Xml0vWuXu8tGh7yN9Li8YziaSnjY6LjU6t9H1y9bPrdmkW6nzITnoztC/EjicSZbDT6yug/GR3FnICOk47XYvHXtMtdK+Pj+37CTJo9dTXuFw0G7zm/b45YHQG/fwxmk69SwHe8xEybGbHYtdBmC8rZd8wLnM6gRi7zJnE4YFZGgBrvcgU17Lp5hdcz6m5vd6UzU6dC3X6+zfzDkMk10ElmJj+AJgqz2X+d9ZvXWK0BcXKy4efM9DA028/1hDdbgsExKLvd25npbPZJpmTtUcHISKB95cudz4QEoJsGum5GE9TbqdeHBKA7p7myyfk+0Wm9n4eWRbrTY3VRBd06p6f3/4xDP7C6qMJuD2rXLh/+FYd+YHVRBc17xAOe5URbAhwnJkBMgJgAMQFiAsQEiAkQEyAmQEyAmACTBThxrAJ5OWXI3VeGfbmk7C9HTt4NZB+sQPah75B/6g58/gDrPT3+QBDVQg2O8dqQXdCEvYVNyP5ShOwzUuSclcPu8rGej4fJ4QVPOYRtzVq8zu/Ce+JuXO3th93rZT1mJqIAGYmnsX7FdWSsvIoV6eeQ9tfzSFl9CakbK5C6pRoJG6/A6/Wz3pEJBkdxnNeC5L2tSPpIgNRcGdIOyJF6pBNpn6uRclINy4iH9Z49WqsbcXU6PCMexoK2IfxWOojft2nwZ6kKmeI2DLndrOf0RBRAKlGjVaRGQ70CGRnFSF15Fq9vPA++oBuitj5I5FoEZ3ELSa21YPmHAiR+UI2sTxsg7uiHqJ2UDgNECiNEnSZ4fUHWe3b4iEe9Wa3GggYDflGvw1d3B9BiGMJRiRJ/bJTiFUk7PmkVY3RsjF0RmYgCjBMIjGL933lIW3URm94uwejo5C/1kzBQqk0QtmohkulxzzDCWsIoVEYigBDc3XdC7j8bRpx+yLUOCJUjkOkcGHZODhGV2YkX6ox4tkaLLY19rJaMhXjbRqEEi/jNSBTwYXY54Qn44STFHfCFBFEOmyA2PHjmM6MATocHf1tfTAS4gA1bLsI1IV57NSa8n1eF+B23wd0lAPf9RiT88xYKLrbCw8LD5fZj8/7qkBdw99Qil8S+oseMsQizU9tuxKpiJZaXmJB0zYGEUuJBl3pRpTCxHoDMYAsL0DCAYxI9qw2zkwogEIHbJIDR6cSFTinebKvBe4IbyBVV4w2dGOskt1jv/0MAo8mGpK2liNt2E4vfuoLCc004USzAkswyLNstRN4X/FD8UwwmO/Z/SXLAx0Kk5LSSfNCCPJ4McpUl1D6OQGFG0nkDuGc02MK7i2IS47tLu7GopBeLa9yo6Q73bx+044XaQSbAvVCdNxhEQ78JC/kSLBaKsKG+DgESol/IW7CaCLBGdBOb+GUQGbRQDRlD11CeQIBwhi26IMTSrZWI21yKnr7w7LRIdEjcVQvuzkpc++4uAkwACg0debcJB09TAZqRdECC5Py7KLqpJN5A4tofxLpCKbhFfcj6ugce8jddPYr4A4i76cCOynuQ6MLhNVmAsAeckmvwklSHPwllWCJTEDc3hOpPypqRIb6NteJKdJoHQnUTeWwB3J6wB2TtLUfCFrIk5t+GnfT5ML8Wy7KEKLoshc0xfQamIfDO8RZw85qQcqoX8h4LrA4fEgs6sYynR7VsEGqDA69d0CPu0j3Udg2zK8M8SoDdzUr8odOIzaIOMsuDoToKFWC1pAZv1V8P5YOHeXwB3GEB9h27FRIg8+MKWEdc4F2RoJdkfOohd5UmWG2eaVcJfpseycc6kPSZApfr+uD2BrD033IsK9aghK+HYdiDiyIr7CSH3BtyQWnywEn6UCYKcKQ1LIBqyA6VzQUv8ZqJUAHWSO/gH/xy0vY9CDCeAxqbepC47TZe2VoO3mUxzEMO6AeGsf9kA5L2iLAiq4J4ix9GiwMNrf2oF2lCpUGsRZ1Ii9yiVnAPNIc8oF4adtf8MpL8zvYj8T8KCLsssBARZZoRJF3oxst1AZwShI3teIQAkRgXILOx/Mk8wEEEePW1YqSvKcXyVbz7AtAl5avzQsRnViHhnRrE7fgvEnZWg5vFx9JdNWiWhO+y1zX3YsVhDVL2SZFGNkGpee149WAHkj+RI+VfXThY0gEP2wcM273YWaJCUokRyy4OIuFMHxKumrHkhhUbyvowaAvnH+mADS+2OLFAbEeOSBeqi0R+mwDrVUSE2tInE4C6/PHPKnH00yqcOFl9f3kbRyjuwyGS8bdnV+LdA1VkCWyDqtfMWkHCYRCHz7Tj0OkmUppxqEiEw8ViFJQq0EhinSa6iTiIy5e3mvDRtV5sL1Fiz7d9+EZixjDZ9o6jtriQIxnCXqkZ35DEOh3f9ihwXNWGQnkjfMGpW/cZBZjvxASICRATICZATICYADEBYgLEBIh6ARyOwIMf0VHEfQHo2VlWF1XQiV+VYP01J9qOyY5z/9C0Tus7GulO7XxmYMB/Pj6+5occQaPrLz5fdAkQCIxBoXCvC50Vpqem6elp1hYV0PgvKDD9JiQAhZ6fp+foowF6m16j8e2f9P5QNHnBlNkfRyJxLCFro5X1m5dMiv2pgIbCJvqu3XyEPqrQaT25GRlf/4AZPBXaqO7xvu31Bmf3kH2OQGeeGk/fhmWmTgc49CVDmy2ofPiR+FyDjp/GPHX7aWf+UaSlKX9JsyX9AqrgXIKuaC5X0KrXe488MuHNHnDofrmry/0G3TnRlYL+iHhaCx3foMF/mS7rhSfNzz32rE8H3TbS5ZL+gnpaCx3fLOOcweH8DzC1jAx97At9AAAAAElFTkSuQmCC" width="64" height="64"/></svg>"""   # TeSePr icon


@web.get("/favicon.svg")
@web.get("/favicon.ico")
def favicon():
    resp = web.response_class(FAVICON_SVG, mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@web.get("/")
def home():
    return HOME


@web.get("/boarding-pass")
def boarding_pass_page():
    return render_page("bp")


@web.get("/web-checkin")
def web_checkin_page():
    return render_page("checkin")


@web.post("/api/upload")
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Please choose an Excel file."), 400
    bad_type = excel_errors.ext_error(f.filename)
    if bad_type:
        return jsonify(error=bad_type), 400
    data = f.read()
    kind = _kind()
    problems, stats = [], {}
    try:   # 6E (IndiGo) rows mattum; Corporate / Passenger / Both number (Verify popup-la choose pannadhu)
        pairs = parse_excel(data, problems, kind, phone_pick=request.form.get("phone_pick", ""),
                            stats=stats)   # 6E illaadha rows "Different Airline" error-aa (run aagaadhu)
    except ValueError as e:        # empty sheet / column names - already a clear reason
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=excel_errors.open_error(data, e)), 400
    if stats.get("total") and not stats.get("e6"):
        return jsonify(error="No 6E (IndiGo) rows in this Excel — only 6E bookings can be checked in."), 400
    if not pairs:
        return jsonify(error="No passenger rows found under the header. Fill PNR and Last Name from the "
                             "next row (use 'Download sample Excel' to see the format)."), 400
    run, err = parse_run(request.form, kind)
    if err:
        return jsonify(error=err), 400
    run = _company_gates(run, kind)   # client: company Set Time-la Manually Run steps
    if str(request.form.get("hold") or "") == "1":   # All Process toggle ON: ippo odaadhu - All files-la save, apram Run
        return _hold_upload(data, f.filename, kind, pairs, request.form.get("phone_pick", ""), problems, stats)
    if kind in ((run or {}).get("gates") or []):   # indha page step toggle ON: All files-la Run kudutha dhaan odum
        return _gate_upload(data, f.filename, kind, pairs, request.form.get("phone_pick", ""), problems, stats, run)
    source = _incomplete_source(data, kind)
    result = _add_rows(pairs, kind, source, run, need_first=True, company=_co())
    _register_upload(result["batch"], f.filename, kind, run)  # Records: file ID automatic
    if source:
        result["replaces"] = os.path.basename(source)
    if kind == "checkin":  # Web Checkin mattum: Uploaded Excel folder-la copy
        _save_checkin_excel(pairs, result)
    _report_batch(result["batch"])  # ella rows-um invalid-na udane Incomplete Excel
    result["problems"] = problems[:100]
    result["problem_count"] = len(problems)
    result["skipped_other"] = stats.get("total", 0) - stats.get("e6", 0)
    return jsonify(result)


# ---- Hold (All Process toggle ON): Excel save aagum, odaadhu; "All files"-la andha file choose panni Run -> start ----
HELD_DIR = os.path.join(_PROJECT_DIR, "data", "held")
_HELD_LOCK = threading.Lock()


def _held_paths(file_id: int) -> tuple:
    return os.path.join(HELD_DIR, f"{int(file_id)}.xlsx"), os.path.join(HELD_DIR, f"{int(file_id)}.json")


def _hold_upload(data: bytes, name: str, kind: str, pairs: list, phone_pick: str, problems: list, stats: dict):
    """Records-la file + passengers save (RunMode 'held'), Excel disk-la; queue-la podaadhu."""
    if automation is None:
        return jsonify(error="Saving for later needs the database, and it is not connected. Run it now instead."), 400
    # pairs: (pnr, last, phone, email, sector, first, ...) -> (row_no, pnr, first, last, sector, phone, email)
    pax = [(i, p[0], (list(p) + [""] * 6)[5], p[1], (list(p) + [""] * 6)[4], (list(p) + [""] * 6)[2], (list(p) + [""] * 6)[3])
           for i, p in enumerate(pairs, start=1)]
    co = _co()
    file_id = automation.register_upload(name, kind, "held-" + uuid.uuid4().hex[:8], pax, "held", None, company=co)
    if not file_id:
        return jsonify(error="Could not save the file. Please try again."), 500
    os.makedirs(HELD_DIR, exist_ok=True)
    xlsx, meta = _held_paths(file_id)
    with open(xlsx, "wb") as fh:
        fh.write(data)
    with open(meta, "w", encoding="utf-8") as fh:
        json.dump({"kind": kind, "name": name, "company": co, "phone_pick": phone_pick or "", "at": time.time()}, fh)
    _PAGE_FILES.clear()
    try:
        automation.log(kind, name, "Saved for later", f"{len(pairs)} passenger(s) — choose it in All files and press Run")
    except Exception:  # noqa: BLE001
        pass
    return jsonify(held=True, file_id=file_id, queued=0, problems=problems[:100], problem_count=len(problems),
                   skipped_other=stats.get("total", 0) - stats.get("e6", 0),
                   message=f"Saved to All files (File #{file_id}). On each page, choose it in All files and press Run "
                           "to start that page's step.")


def _gate_upload(data: bytes, name: str, kind: str, pairs: list, phone_pick: str, problems: list, stats: dict,
                 run: dict):
    """Step Run toggle ON (mudhal step): Records-la file (Automatic · Set Time) + Excel disk-la; queue-la podaadhu.
    Andha page All files-la Run -> start; adutha steps set panna times-padi (toggle ON steps thirumba Run-kku wait)."""
    if automation is None:
        return jsonify(error="The step Run toggles need the database, and it is not connected."), 400
    pax = [(i, p[0], (list(p) + [""] * 6)[5], p[1], (list(p) + [""] * 6)[4], (list(p) + [""] * 6)[2], (list(p) + [""] * 6)[3])
           for i, p in enumerate(pairs, start=1)]
    co = _co()
    times = dict(run["times"], _gates=list(run["gates"]), _ran={})
    file_id = automation.register_upload(name, kind, "gate-" + uuid.uuid4().hex[:8], pax, "auto-set", times, company=co)
    if not file_id:
        return jsonify(error="Could not save the file. Please try again."), 500
    os.makedirs(HELD_DIR, exist_ok=True)
    xlsx, meta = _held_paths(file_id)
    with open(xlsx, "wb") as fh:
        fh.write(data)
    with open(meta, "w", encoding="utf-8") as fh:
        json.dump({"kind": kind, "name": name, "company": co, "phone_pick": phone_pick or "", "at": time.time(),
                   "run": run}, fh)
    _PAGE_FILES.clear()
    page = automation.STAGE_NAMES[kind]
    try:
        automation.log(kind, name, "Waiting for Run", f"{len(pairs)} passenger(s) — {page} toggle ON: choose it in "
                       "All files and press Run", mode="auto-set")
    except Exception:  # noqa: BLE001
        pass
    return jsonify(held=True, file_id=file_id, queued=0, problems=problems[:100], problem_count=len(problems),
                   skipped_other=stats.get("total", 0) - stats.get("e6", 0),
                   message=f"Saved to All files (File #{file_id}). Choose it in {page} › All files and press Run to "
                           "start. The next steps then follow at the set times.")


def _gate_bp_pairs(file_id: int) -> tuple:
    """Boarding Pass Run (Web Checkin file): check-in aana passengers -> (pairs, run, waiting rows, error)."""
    with ROWS_LOCK:
        mine = [r for r in ROWS.values() if r.get("kind") == "checkin" and str(r.get("file_id") or "") == str(file_id)]
        waiting = [r for r in mine if r.get("gate_bp") and not r.get("leader")]
        running = [r for r in mine if r["status"] not in FINISHED or r.get("auto_at") or r.get("sched")]
        if waiting:
            return ([(r["pnr"], r["last_name"], r.get("phone", ""), r.get("email", ""), r.get("sector", ""),
                      r.get("first_name", ""), "", r.get("alt_phone", "")) for r in waiting],
                    waiting[0].get("run"), waiting, "")
    if running:
        return [], None, [], "Web Checkin is still running for this file. Press Run after it finishes."
    try:   # PC restart / Clear aanaalum: Records-la check-in Success, boarding pass innum illaadhavanga
        pax = automation.run("SELECT PNR, FirstName, LastName, Sector, Phone, Email FROM settings_records_passengers "
                             "WHERE FileId = ? ORDER BY RowNo, Id", (file_id,), fetch=True) or []
        rep = automation.run("SELECT * FROM settings_records_report WHERE `File ID` = ?", (file_id,), fetch=True) or []
    except Exception:  # noqa: BLE001
        return [], None, [], "Database not reachable. Try again shortly."
    ok = {((x.get("PNR") or "").upper(), (x.get("Last Name") or "").upper()) for x in rep
          if x.get("Checkin Status") == "Success" and x.get("Boarding Pass Download Status") != "Success"}
    pairs, seen = [], set()
    for p in pax:
        key = ((p.get("PNR") or "").upper(), (p.get("LastName") or "").upper())
        if key in ok and key not in seen:
            seen.add(key)
            pairs.append((p["PNR"], p["LastName"], p.get("Phone") or "", p.get("Email") or "", p.get("Sector") or "",
                          p.get("FirstName") or "", "", ""))
    if not pairs:
        return [], None, [], "No passenger in this file is checked in yet, so there is no boarding pass to download."
    return pairs, None, [], ""


def _run_gate(file_id: int, kind: str, g: dict):
    """All files Run (Step Run toggle ON): indha page step ippo start; adutha steps set panna times-padi thaanaa."""
    co = _co()
    name = g.get("FileName") or f"File #{file_id}"
    if kind in g["ran"]:
        return jsonify(error=f"{automation.STAGE_NAMES[kind]} was already run for this file ({g['ran'][kind]})."), 409
    err = automation.gate_order_error(g, kind)
    if err:
        return jsonify(error=err), 409
    run = {"mode": "auto", "times": g["times"], "gates": g["gates"]}
    if g.get("Kind") == kind:   # mudhal step: save aana Excel-la irundhu
        xlsx, meta = _held_paths(file_id)
        with _HELD_LOCK:
            try:
                with open(meta, encoding="utf-8") as fh:
                    info = json.load(fh)
                with open(xlsx, "rb") as fh:
                    data = fh.read()
            except (OSError, ValueError):
                return jsonify(error="The saved Excel of this file is missing on this PC."), 404
            try:
                pairs = parse_excel(data, [], kind, phone_pick=info.get("phone_pick", ""), stats={})
            except Exception as e:  # noqa: BLE001
                return jsonify(error=excel_errors.open_error(data, e)), 400
            if not pairs:
                return jsonify(error="No passenger rows found in the saved Excel."), 400
            run = dict(info.get("run") or run, gates=g["gates"])
            run.pop("start_at", None)   # Run = ippove
            if (run.get("bp_start_at") or 0) <= time.time() + 30:
                run.pop("bp_start_at", None)
            got, err = automation.gate_claim(file_id, kind, co)
            if err:
                return jsonify(error=err), 409
            result = _add_rows(pairs, kind, "", run, file_id=file_id, need_first=True, company=co)
        with ROWS_LOCK:
            ids = [r["id"] for r in ROWS.values() if r.get("batch") == result["batch"]]
        for row_id in ids:
            _set(row_id, file_name=name, file_id=file_id)
        _track_rows(ids)
        if kind == "checkin":
            _save_checkin_excel(pairs, result)
        _report_batch(result["batch"])
    else:   # Boarding Pass (Web Checkin file): check-in aanavangalukku
        pairs, row_run, waiting, err = _gate_bp_pairs(file_id)
        if err:
            return jsonify(error=err), 409
        got, err = automation.gate_claim(file_id, kind, co)
        if err:
            return jsonify(error=err), 409
        with ROWS_LOCK:
            for r in waiting:
                r["gate_bp"] = False
        bp_run = dict(row_run or run, gates=g["gates"])
        bp_run.pop("bp_start_at", None)
        result = _add_rows(pairs, "bp", run=bp_run, file_id=file_id, company=co)
        with ROWS_LOCK:
            ids = [r["id"] for r in ROWS.values() if r.get("batch") == result["batch"]]
        for row_id in ids:
            _set(row_id, file_name=name, file_id=file_id)
        _track_rows(ids)
        _report_batch(result["batch"])
    _PAGE_FILES.clear()
    page = automation.STAGE_NAMES[kind]
    automation.log(kind, name, "Run Started", f"{result['queued']} passenger(s) started from All files ({page}); "
                   "the next steps follow at the set times", mode="auto-set")
    return jsonify(queued=result["queued"], file_id=file_id,
                   message=f"Started · {result['queued']} booking{'s' if result['queued'] != 1 else ''} · {page} — "
                           "the next steps follow at the set times")


@web.post("/api/run-held")
def run_held():
    """All files-la 'held' file choose panni Run: andha Excel-ai All Process-aa (company time / Default Time) ippo start."""
    kind = _kind()
    try:
        file_id = int((request.get_json(silent=True) or {}).get("file_id") or 0)
    except (TypeError, ValueError):
        file_id = 0
    if not file_id or automation is None:
        return jsonify(error="Choose a saved file first."), 400
    gate = automation.gate_state(file_id)
    if gate and kind in gate["gates"]:   # Step Run toggle ON file
        return _run_gate(file_id, kind, gate)
    xlsx, meta = _held_paths(file_id)
    co = _co()
    with _HELD_LOCK:   # rendu dhadava click panninaalum oru dhadava mattum
        try:
            with open(meta, encoding="utf-8") as fh:
                info = json.load(fh)
            with open(xlsx, "rb") as fh:
                data = fh.read()
        except (OSError, ValueError):
            return jsonify(error="The saved Excel of this file is missing on this PC."), 404
        problems = []
        try:
            pairs = parse_excel(data, problems, kind, phone_pick=info.get("phone_pick", ""), stats={})
        except Exception as e:  # noqa: BLE001
            return jsonify(error=excel_errors.open_error(data, e)), 400
        if not pairs:
            return jsonify(error="No passenger rows found in the saved Excel."), 400
        run, err = parse_run({"mode": "manual"}, kind)   # indha page step mattum, ippove (adutha steps thaanaa odaadhu)
        if err:
            return jsonify(error=err), 400
        held, err = automation.held_claim(file_id, kind, co)
        if err:
            return jsonify(error=err), 409
        result = _add_rows(pairs, kind, "", run, file_id=file_id, need_first=True, company=co)
    name = info.get("name") or held.get("FileName") or f"File #{file_id}"
    with ROWS_LOCK:
        ids = [r["id"] for r in ROWS.values() if r.get("batch") == result["batch"]]
    for row_id in ids:
        _set(row_id, file_name=name, file_id=file_id, held_file=file_id)   # BP Excel -> WhatsApp Run-kku note
    _track_rows(ids)
    if kind == "checkin":
        _save_checkin_excel(pairs, result)
    _report_batch(result["batch"])
    _PAGE_FILES.clear()
    page = "Web Checkin only" if kind == "checkin" else "Boarding Pass only"
    automation.log(kind, name, "Run Started", f"{result['queued']} passenger(s) started from All files ({page})",
                   mode="manual")
    return jsonify(queued=result["queued"], file_id=file_id,
                   message=f"Started · {result['queued']} booking{'s' if result['queued'] != 1 else ''} · {page}")


@web.post("/api/upload/check")
def upload_check():
    """Verify popup (upload-kku munnaadi): Total Excel count, 6E count, matha airlines,
    Corporate / Passenger Mobile Number columns irukkaa. Edhuvum queue aagaadhu."""
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Please choose an Excel file."), 400
    bad_type = excel_errors.ext_error(f.filename)
    if bad_type:
        return jsonify(error=bad_type), 400
    data = f.read()
    stats = {}
    try:
        parse_excel(data, None, _kind(), stats=stats)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=excel_errors.open_error(data, e)), 400
    if not stats.get("total"):
        return jsonify(error="No passenger rows found under the header. Fill PNR and Last Name from the "
                             "next row (use 'Download sample Excel' to see the format)."), 400
    others = sorted(stats["others"].items(), key=lambda kv: -kv[1])
    return jsonify(total=stats["total"], e6=stats["e6"], others=[{"airline": k, "count": v} for k, v in others],
                   has_airline=stats["has_airline"], two_phones=stats["has_corp"],
                   corp=stats["corp"], pax=stats["pax"], intl=stats["intl"])


_PICK_LOCK = threading.Lock()


def _ask_excel_file(initial_dir: str, title: str) -> str:
    """Indha computer-la Windows 'Open' dialog-ai initial_dir-la open pannum. Select panna path (cancel-na '')."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)  # browser-ku pinnaadi maraiyaama munnaadi varum
    root.update()
    try:
        return filedialog.askopenfilename(
            parent=root, initialdir=initial_dir, title=title,
            filetypes=[("Excel files", "*.xlsx *.xlsm")]) or ""
    finally:
        root.destroy()


# Queue header buttons: endha folder-la irundhu Excel edukkanum
PICK_FOLDERS = {
    "incomplete": (lambda: INCOMPLETE_CHECKIN_DIR, "Select an Incomplete Checkin Excel"),  # Web Checkin page
    "success": (lambda: SUCCESS_CHECKIN_DIR, "Select a Success Checkin Excel"),            # Boarding Pass page
    "incomplete_bp": (lambda: INCOMPLETE_BP_DIR, "Select an Incomplete Download BP Excel"),  # Boarding Pass page
}


@web.post("/api/pick-excel")
def pick_excel():
    """INCOMPLETE CHECKIN / SUCCESS CHECKIN button: andha folder-la Windows Open dialog -> select panna
    file content browser-ku anuppum (page-la Upload Excel box-la vandhu nikkum)."""
    folder_fn, title = PICK_FOLDERS.get(request.args.get("folder", ""), (None, ""))
    if folder_fn is None:
        return jsonify(error="Unknown folder."), 400
    if not _PICK_LOCK.acquire(blocking=False):
        return jsonify(error="The file dialog is already open on this computer."), 409
    try:
        folder = folder_fn()
        os.makedirs(folder, exist_ok=True)
        path = _ask_excel_file(folder, title)
    except Exception as e:
        traceback.print_exc()
        return jsonify(error=f"Could not open the folder: {_error_text(e)}"), 500
    finally:
        _PICK_LOCK.release()
    if not path:
        return "", 204  # cancel
    if not path.lower().endswith((".xlsx", ".xlsm")):
        return jsonify(error="Only .xlsx Excel files are supported."), 400
    resp = send_file(path, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["X-File-Name"] = urllib.parse.quote(os.path.basename(path))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@web.post("/api/single")
def single():
    data = request.get_json(silent=True) or {}
    pnr = str(data.get("pnr", "")).strip().upper()
    first = str(data.get("first_name", "")).strip()
    last = str(data.get("last_name", "")).strip()
    if not PNR_RE.match(pnr) or not first or not last:
        return jsonify(error="Enter a 6-character PNR, First Name and Last Name."), 400
    sector_in = str(data.get("sector", "")).strip()
    sector = _sector_text(sector_in)
    if sector_in and not sector:
        return jsonify(error="Enter the sector as airport codes, e.g. BLR-HYD."), 400
    if _kind() == "checkin" and international_codes(sector_in):   # Single Upload-um International check-in illa
        return jsonify(error=INTL_LABEL), 400
    # Phone Number rendu page-layum mandatory (BP: file name-la mobile last 5 digits varum)
    phone = bp.clean_phone(str(data.get("phone", "")))
    if not re.fullmatch(r"\d{10}", phone):
        return jsonify(error="Enter a 10-digit mobile number."), 400
    run, err = parse_run(data, _kind())
    if err:
        return jsonify(error=err), 400
    if _kind() == "checkin":
        # Passenger Details page-la fill panna: Mobile No. (+91) and Email (rendum mandatory)
        email = str(data.get("email", "")).strip()
        if not EMAIL_RE.match(email):
            return jsonify(error="Enter a valid email ID."), 400
        nat = " ".join(str(data.get("nationality", "")).split())[:60]   # optional; kaali-na India
        if nat and not re.fullmatch(r"[A-Za-z][A-Za-z .,'()&-]*", nat):
            return jsonify(error="Enter the nationality as a country name, e.g. India."), 400
        pairs = [(pnr, last, phone, email, sector, first, nat)]
        result = _add_rows(pairs, "checkin", run=run, company=_co())
        _register_upload(result["batch"], f"Single Upload - {pnr}", "checkin", run)
        return jsonify(_save_checkin_excel(pairs, result))
    result = _add_rows([(pnr, last, phone, "", sector, first)], "bp", run=run, company=_co())
    _register_upload(result["batch"], f"Single Upload - {pnr}", "bp", run)
    _report_batch(result["batch"])  # already downloaded-na udane Success Download BP Excel
    return jsonify(result)


@web.get("/api/run-defaults")
def run_defaults():
    """Automatic -> Default Time-la kaatta: Settings-la save panna times."""
    kind = _kind()
    s = automation.settings() if automation else {}
    co = _co()
    saved = _company_times(co) or {}
    fields = [{"key": k, "group": group, "label": label, "low": low, "high": high, "unit": unit,
               "value": automation.num(s, k, low) if automation else low,
               "set": saved.get(k, automation.num(s, k, low) if automation else low) if saved else None}
              for k, (group, label, low, high, unit) in RUN_FIELDS[kind].items()]
    # Popup "Start on" box-la munnaadiye kaatta (future mattum): client Set Time illana Automatic Time Setup
    gl = s if automation else {}
    src = saved or gl
    fut = lambda t: str(t)[:16] if automation and automation.start_epoch(t) > time.time() + 30 else ""
    start = ({"start_at": fut(src.get("checkin.start_at")), "bp_start_at": fut(src.get("bp.start_at"))} if kind == "checkin"
             else {"start_at": fut(src.get("bp.start_at")), "bp_start_at": ""})
    start_default = {k: str(gl.get(k) or "") for k in ("checkin.start_at", "bp.start_at")}
    return jsonify(fields=fields, available=automation is not None, company=co, has_set=bool(saved),
                   manual_steps=[g for g in GATE_STEPS.get(kind, ()) if g in (saved.get("gates") or [])],   # View Timer: "Manually Run"
                   start=start, start_default=start_default,
                   org=co == _company.ORG,   # TeSePr ID -> pazhaya Manual / Automatic popup
                   hold=True, gates=True)   # "Save for later" toggle + Step Run toggles support (pazhaya backend-la idhu illa -> page upload pannaadhu)


_FILE_INFO: dict = {}          # Records FileId -> (FileName, "YYYY-MM-DDTHH:MM:SS")
_FILE_INFO_AT = [0.0]


_PAGE_FILES: dict = {}   # kind -> (time, list)


def _page_files(kind: str, company: str | None = None) -> list:
    """Page 'All files' picker: database-la irukkura ellaa uploads (queue-la illaadhadhum - Clear panninadhu, pazhaya naal).
    Web Checkin page: Web Checkin files.  Boarding Pass page: Boarding Pass files + Automatic Web Checkin files
    (check-in mudinjadhum boarding pass andha file-kku varum). 30 sec cache."""
    company = (company or _company.ORG).upper()
    at, got = _PAGE_FILES.get((kind, company), (0.0, []))
    if time.time() - at > 30 and automation is not None:
        # "Save for later" (held) files rendu page-laiyum; andha page-la Run kudukkura varaikkum held (amber + Run)
        where = ("(Kind = 'checkin' OR RunMode = 'held')" if kind == "checkin"
                 else "(Kind = 'bp' OR (Kind = 'checkin' AND RunMode LIKE 'auto%%') OR RunMode = 'held')")
        where += " AND CompanyId = '" + "".join(ch for ch in company if ch.isalnum()) + "'"

        def not_ran(x) -> bool:
            try:
                return kind not in ((json.loads(x.get("RunTimes") or "null") or {}).get("ran") or {})
            except (ValueError, AttributeError):
                return True

        def gate_wait(x) -> bool:   # Step Run toggle ON, indha page step innum Run aagala
            try:
                t = json.loads(x.get("RunTimes") or "null") or {}
                return kind in (t.get("_gates") or []) and kind not in (t.get("_ran") or {})
            except (ValueError, AttributeError):
                return False
        try:
            rows = automation.run("SELECT FileId, FileName, Kind, UploadedAt, PaxCount, RunMode, RunTimes "
                                  f"FROM settings_records_files WHERE {where} ORDER BY FileId DESC LIMIT 300",
                                  fetch=True) or []
            got = [{"id": x["FileId"], "name": x.get("FileName") or "", "count": x.get("PaxCount") or 0, "src": x["Kind"],
                    "held": (x.get("RunMode") == "held" and not_ran(x)) or gate_wait(x),   # indha page-la Run press panna dhaan odum
                    "gate": gate_wait(x),
                    "at": x["UploadedAt"].strftime("%Y-%m-%dT%H:%M:%S")
                    if hasattr(x.get("UploadedAt"), "strftime") else ""} for x in rows]
        except Exception:  # noqa: BLE001  (MySQL off -> queue rows-oda files mattum)
            pass
        _PAGE_FILES[(kind, company)] = (time.time(), got)
    return list(got)


@web.get("/api/file_rows")
def file_rows():
    """Queue-la illaadha file (pazhaya upload) select panna: andha file passengers + indha page step-oda final status
    (settings_records_report). Read-only - Retry / Stop illa."""
    kind, file_id = _kind(), request.args.get("file_id", type=int)
    if not file_id or automation is None:
        return jsonify(rows=[])
    col = "Checkin Status" if kind == "checkin" else "Boarding Pass Download Status"
    prefix = "Check-in: " if kind == "checkin" else "Boarding Pass: "
    held = automation.held_state(file_id)
    gate = None if held else automation.gate_state(file_id)
    if gate and gate.get("Kind") == kind and kind in gate["gates"] and kind not in gate["ran"]:
        held = {"state": {"ran": {}}}   # Step Run toggle ON (mudhal step): queue-la illa - "Waiting to Run"
    if held and kind not in held["state"]["ran"]:   # held file, indha page-la innum Run kudukkala - "Waiting to Run"
        try:
            pax = automation.run("SELECT p.RowNo, p.PNR, p.FirstName, p.LastName, p.Sector, p.Phone, p.Email, f.FileName "
                                 "FROM settings_records_passengers p JOIN settings_records_files f ON f.FileId = p.FileId "
                                 "WHERE p.FileId = ? AND f.CompanyId = ? ORDER BY p.RowNo, p.Id", (file_id, _co()), fetch=True) or []
        except Exception:  # noqa: BLE001
            return jsonify(rows=[], error="Database not reachable.")
        return jsonify(held=True, rows=[{"id": f"h{file_id}-{i}", "history": True, "held": True, "kind": kind,
                                         "pnr": x.get("PNR") or "", "first_name": x.get("FirstName") or "",
                                         "last_name": x.get("LastName") or "", "phone": x.get("Phone") or "",
                                         "email": x.get("Email") or "", "sector": x.get("Sector") or "",
                                         "status": "not_available", "label": "Waiting to Run",
                                         "message": "Saved for later. Press Run to start.", "files": [], "legs": [],
                                         "file_id": file_id, "file_name": x.get("FileName") or "", "added": i}
                                        for i, x in enumerate(pax)])
    try:
        pax = automation.run("SELECT RowNo, Sector FROM settings_records_passengers WHERE FileId = ? ORDER BY RowNo, Id",
                             (file_id,), fetch=True) or []
        rep = automation.run("SELECT * FROM settings_records_report WHERE `File ID` = ? AND `Company ID` = ? "
                             "ORDER BY `S.No`", (file_id, _co()), fetch=True) or []
    except Exception:  # noqa: BLE001
        return jsonify(rows=[], error="Database not reachable.")
    out = []
    for i, r in enumerate(rep):
        st = r.get(col) or "Pending"
        reason = next((x[len(prefix):] for x in (r.get("Remark") or "").split(" | ") if x.startswith(prefix)), "")
        status, label = {"Success": ("done", "Checked In" if kind == "checkin" else "Downloaded"),
                         "Failed": ("error", "Failed"), "Not Processed": ("stopped", "Not Processed")}.get(
                             st, ("not_available", "Pending"))
        out.append({"id": f"h{file_id}-{i}", "history": True, "kind": kind, "pnr": r["PNR"] or "",
                    "first_name": r.get("First Name") or "", "last_name": r.get("Last Name") or "",
                    "phone": r.get("Phone Number") or "", "email": r.get("Email") or "",
                    "sector": (pax[i].get("Sector") or "") if i < len(pax) else "",
                    "status": status, "label": label, "message": reason, "files": [], "legs": [],
                    "file_id": file_id, "file_name": r.get("File Name") or "", "added": i})
    return jsonify(rows=out)


def _file_info(ids) -> dict:
    """Queue rows-oda file name + upload time (page-la 'All files' picker-ku). 30 sec cache."""
    if time.time() - _FILE_INFO_AT[0] > 30:
        _FILE_INFO.clear()
        _FILE_INFO_AT[0] = time.time()
    missing = sorted({i for i in ids if i and i not in _FILE_INFO})
    if missing and automation is not None:
        try:
            got = automation.run("SELECT FileId, FileName, UploadedAt FROM settings_records_files WHERE FileId IN ("
                                 + ",".join("?" * len(missing)) + ")", tuple(missing), fetch=True) or []
            for x in got:
                at = x.get("UploadedAt")
                _FILE_INFO[x["FileId"]] = (x.get("FileName") or "",
                                           at.strftime("%Y-%m-%dT%H:%M:%S") if hasattr(at, "strftime") else str(at or ""))
        except Exception:  # noqa: BLE001  (MySQL off -> picker-la file number mattum)
            pass
    return _FILE_INFO


@web.get("/api/busy")
def busy():
    """Portal top bar green dot: indha page-la ippo process nadakkudhaa (waiting / running / downloading)."""
    live = ("queued", "running", "manual", "downloading")
    co = _co()
    with ROWS_LOCK:
        kinds = {r.get("kind", "bp") for r in ROWS.values() if r.get("status") in live and _mine(r, co)}
    return jsonify(checkin="checkin" in kinds, bp="bp" in kinds)


@web.get("/api/status")
def status():
    with ROWS_LOCK:
        kind = _kind()
        co = _co()
        rows = sorted((dict(r) for r in ROWS.values() if r.get("kind", "bp") == kind and _mine(r, co)),
                      key=lambda r: r["added"])
        busy = next((dict(r) for r in ROWS.values() if r.get("kind", "bp") != kind
                     and r["status"] in ("running", "manual", "downloading")), None)
        if kind == "bp":  # Automatic: check-in -> Boarding Pass rows-kku andha Excel file (All files list-la varum)
            src = {(r["pnr"], r["last_name"]): r["file_id"] for r in ROWS.values()
                   if r.get("kind") == "checkin" and r.get("file_id") and _mine(r, co)}
            for r in rows:
                if not r.get("file_id"):
                    r["file_id"] = src.get((r["pnr"], r["last_name"]))
    for r in rows:
        r["legs"] = [{"sector": l.get("sector", ""), "status": l.get("status", ""), "message": l.get("message", ""),
                      "reason": l.get("reason", ""), "files": [os.path.basename(f) for f in l.get("files") or []]}
                     for l in r.get("legs") or []]
        r["files"] = [{"n": i, "name": os.path.basename(p)} for i, p in enumerate(r.get("files") or [])]
    info = _file_info([r.get("file_id") for r in rows])
    for r in rows:
        if r.get("file_id"):
            r["file_name"], r["file_at"] = info.get(r["file_id"]) or (f"File #{r['file_id']}", "")
    # Vera page-oda PNR odittu irundhaa (oru neram oru Chrome mattum) adha kaattum
    other = None
    if busy:
        other = {"pnr": busy["pnr"], "page": "Web Checkin" if busy.get("kind") == "checkin" else "Boarding Pass Download"}
    return jsonify(rows=rows, save_dir=bp.SAVE_DIR, other=other,
                   page_files=_page_files(kind, co))


# Page header logo = andha page-oda tab icon (portal-la TeSePr logo plane, adhu maadhiri irukka koodaadhu)
PAGE_LOGOS = {"checkin": '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>', "bp": '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>'}

RETRYABLE = {"error", "closed", "not_available", "stopped"}


@web.post("/api/stop")
def stop():
    """Stop: {"ids": [...]} illa {"all": true}. Queue-la irukkuradhu odaadhu; odittu irukkuradhu-oda Chrome close."""
    data = request.get_json(silent=True) or {}
    kind = _kind()
    live = ("queued", "running", "manual", "downloading")
    stopped, chromes, refs = [], [], []
    co = _co()
    with ROWS_LOCK:
        if data.get("all"):
            ids = [k for k, r in ROWS.items() if r.get("kind", "bp") == kind and (r["status"] in live or r.get("auto_at"))
                   and _mine(r, co)]
        else:
            ids = [str(i) for i in data.get("ids") or []]
        for row_id in list(ids):   # same PNR group: leader-ai stop panna followers-um
            ids += [f for f in (ROWS.get(row_id) or {}).get("followers") or [] if f not in ids]
        for row_id in ids:
            r = ROWS.get(row_id)
            if not r or r.get("kind", "bp") != kind or not (r["status"] in live or r.get("auto_at")) or not _mine(r, co):
                continue
            if r["status"] in ("running", "manual", "downloading") and ACTIVE_CHROME.get(row_id):
                chromes.append(ACTIVE_CHROME[row_id])
            r.update(status="stopped", label="Stopped", message="Stopped By User", stopped=True,
                     auto_at=None, auto="", sched=False)
            stopped.append(row_id)
            refs.append(f"{r['pnr']} / {r['last_name']}")

    def close_chromes():
        for shared in {id(x): x for x in chromes}.values():
            try:
                shared.browser.quit()
            except Exception:
                pass
    threading.Thread(target=close_chromes, daemon=True).start()
    if stopped:
        _track_rows(stopped)
        if automation:
            for ref in refs:
                automation.log(kind, ref, "Stopped", "Stopped from the page")
    if not stopped:
        return jsonify(error="Nothing to stop — no booking is waiting or running."), 400
    return jsonify(stopped=len(stopped), message=f"Stopped {len(stopped)} booking{'s' if len(stopped) != 1 else ''}")


def _needs_retry(r: dict) -> bool:
    """Failed / mudiyaadha row-aa (Retry button kaattalaam)?"""
    if r.get("intl") or r.get("other_air") or r.get("label") in (INTL_LABEL, AIR_LABEL):   # International / matha airline: retry illa
        return False
    if r["status"] in RETRYABLE:
        return True
    # Web Checkin: 'done' aanaalum check-in full-aa mudiyala (eg: Next Not Clicked)
    return r.get("kind") == "checkin" and r["status"] == "done" and r.get("label") not in SUCCESS_CHECKIN_LABELS


@web.post("/api/retry")
def retry():
    """Failed rows thirumba: {"ids": [...]} (indha page rows) illa {"passengers": [...], "file": ...} (Records page).
    + Manual / Automatic (Default Time / Set Time) - Verify popup maadhiriye."""
    data = request.get_json(silent=True) or {}
    kind = _kind()
    run, err = parse_run(data, kind)
    if err:
        return jsonify(error=err), 400
    if not run:
        return jsonify(error="Choose Manual or Automatic."), 400
    mode = automation.mode_code(run) if automation else None
    word = {"manual": "Manual", "auto-default": "Automatic · Default Time", "auto-set": "Automatic · Set Time"}.get(mode, "")

    if data.get("passengers"):  # Records page-la irundhu (rows ippo memory-la illaama irukkalaam)
        pairs = []
        for p in data["passengers"][:500]:
            pnr = str(p.get("pnr") or "").strip().upper()
            last = str(p.get("last_name") or "").strip()
            if not pnr or not last:
                continue
            pairs.append((pnr, last, bp.clean_phone(str(p.get("phone") or "")), str(p.get("email") or "").strip(),
                          _sector_text(str(p.get("sector") or "")), str(p.get("first_name") or "").strip(),
                          str(p.get("nationality") or "").strip()))
        if not pairs:
            return jsonify(error="No passenger with PNR and Last Name to retry."), 400
        name = f"Retry - {str(data.get('file') or 'Records')[:200]}"
        old = {(str(o.get("pnr") or "").upper(), str(o.get("last_name") or "").upper()) for o in data.get("replace") or []}
        if old:   # Records-la edit panna: pazhaya failed rows-ai page-la irundhu eduthudum
            with ROWS_LOCK:
                co = _co()
                for k in [k for k, r in ROWS.items() if r.get("kind", "bp") == kind and r["status"] in RETRYABLE
                          and (r["pnr"], r["last_name"]) in old and _mine(r, co)]:
                    del ROWS[k]
        result = _add_rows(pairs, kind, run=run, company=_co())
        _register_upload(result["batch"], name, kind, run)
        _report_batch(result["batch"])
        if automation:
            automation.log(kind, name, "Retry Started", f"{len(pairs)} passenger(s) sent again", mode=mode)
        return jsonify(queued=result["queued"], already=result.get("already", 0), file=name,
                       message=f"{result['queued']} passenger(s) sent for retry · {word}")

    ids = [str(i) for i in data.get("ids") or []]
    queued, logs = [], []
    co = _co()
    with ROWS_LOCK:
        leaders = []
        for row_id in ids:
            r = ROWS.get(row_id)
            if not r or r.get("kind", "bp") != kind or not _needs_retry(r) or not _mine(r, co):
                continue
            lead = ROWS.get(r.get("leader")) if r.get("leader") else r   # same PNR -> 1st row-oda serndhu
            if lead and lead["id"] not in leaders:
                leaders.append(lead["id"])
        batch = uuid.uuid4().hex[:8]
        for lead_id in leaders:
            lead = ROWS[lead_id]
            for x in [lead] + [ROWS[f] for f in lead.get("followers") or [] if f in ROWS]:
                x.update(status="queued", label="" if x is lead else "Same PNR — waiting", attempt=0, batch=batch, stopped=False,
                         group_done=0, group_total=0, more_left=0,
                         message="Retry requested" if x is lead else x.get("message", ""), run=run, auto_at=None, sched=False,
                         auto="", auto_checks=0, auto_runs=0, auto_running=False, chained=False, files=[])
            if (run or {}).get("start_at", 0) > time.time():   # Automatic "Start at": andha neram varaikkum wait
                lead.update(status="not_available", label="Scheduled", auto_at=run["start_at"], sched=True, message="",
                            auto="Starts at " + time.strftime("%d %b %Y, %I:%M %p", time.localtime(run["start_at"])))
            else:
                queued.append(lead_id)
            logs.append(f"{lead['pnr']} / {lead['last_name']}")
    for row_id in queued:
        WORK.put(row_id)
    if automation:
        for ref in logs:
            automation.log(kind, ref, "Retry Started", "Sent again from the page", mode=mode)
    if not queued:
        return jsonify(error="Nothing to retry — these rows are not failed (or are still running)."), 400
    return jsonify(queued=len(queued), message=f"{len(queued)} booking(s) sent for retry · {word}")


@web.post("/api/clear")
def clear():
    """Mudinja rows-ah table-la irundhu remove pannum (files delete aagaadhu)."""
    co = _co()
    with ROWS_LOCK:
        kind = _kind()
        for row_id in [k for k, r in ROWS.items() if r.get("kind", "bp") == kind and _mine(r, co)
                       and r["status"] in ("done", "not_available", "closed", "error", "stopped")
                       and not r.get("auto_at")]:   # automatic-aa wait pannuradhu clear aagaadhu
            del ROWS[row_id]
    return jsonify(ok=True)


@web.get("/file/<row_id>/<int:n>")
def file(row_id: str, n: int):
    with ROWS_LOCK:
        files = (ROWS.get(row_id) or {}).get("files") or []
        path = files[n] if 0 <= n < len(files) else None
    if not path or not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype="application/pdf",
                     as_attachment=request.args.get("dl") == "1",
                     download_name=os.path.basename(path))


@web.get("/sample.xlsx")
def sample():
    kind = _kind()
    name = "web_checkin_sample.xlsx" if kind == "checkin" else "boarding_pass_sample.xlsx"
    return send_file(io.BytesIO(sample_excel(kind)), as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ----------------------------------------------------------------- Page ----

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>{{TITLE}}</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;700&display=swap" rel="stylesheet">
<script>try { if (window.top !== window.self) document.documentElement.classList.add("framed"); } catch (e) { document.documentElement.classList.add("framed"); }</script>
<style>
  :root {
    --bg: var(--c-f4f6fb, #f4f6fb);
    --card: #ffffff;
    --soft: var(--c-f8f9fd, #f8f9fd);
    --line: var(--c-e5e8f1, #e5e8f1);
    --line-strong: var(--c-d3d8e6, #d3d8e6);
    --text: var(--c-0f172a, #0f172a);
    --text-2: var(--c-334155, #334155);
    --muted: var(--c-64748b, #64748b);
    --faint: var(--c-94a3b8, #94a3b8);
    --accent: #4f46e5;
    --accent-2: #0ea5e9;
    --accent-soft: var(--c-eef0ff, #eef0ff);
    --ok: var(--c-059669, #059669);   --ok-soft: var(--c-ecfdf5, #ecfdf5);   --ok-line: var(--c-a7f3d0, #a7f3d0);
    --warn: var(--c-d97706, #d97706); --warn-soft: var(--c-fffbeb, #fffbeb); --warn-line: var(--c-fde68a, #fde68a);
    --err: #e11d48;  --err-soft: var(--c-fff1f3, #fff1f3);  --err-line: var(--c-fecdd3, #fecdd3);
    --info: var(--c-2563eb, #2563eb); --info-soft: var(--c-eff6ff, #eff6ff); --info-line: var(--c-bfdbfe, #bfdbfe);
    --grad: linear-gradient(135deg, #4f46e5 0%, #6366f1 45%, #0ea5e9 100%);
    --shadow: 0 1px 2px rgba(15, 23, 42, .04), 0 8px 24px rgba(15, 23, 42, .06);
    --radius: 16px;
    color-scheme: light;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; }
  body {
    font-family: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    color: var(--text);
    overflow: hidden;   /* page scroll illa, queue list mattum scroll */
    background:
      radial-gradient(700px 400px at 0% 0%, rgba(99, 102, 241, .10), transparent 60%),
      radial-gradient(700px 420px at 100% 100%, rgba(14, 165, 233, .10), transparent 60%),
      var(--bg);
  }

  .app { height: 100vh; display: flex; flex-direction: column; gap: 16px; padding: 18px 24px; }

  /* ---------- Header ---------- */
  header {
    display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; flex: none;
    background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); padding: 14px 18px; box-shadow: var(--shadow);
  }
  .brand { display: flex; align-items: center; gap: 12px; min-width: 0; }
  .logo {
    width: 46px; height: 46px; border-radius: 13px; display: grid; place-items: center; background: var(--grad);
    box-shadow: 0 8px 20px rgba(79, 70, 229, .3);
  }
  .logo svg { width: 25px; height: 25px; color: #fff; transform: rotate(45deg); }
  h1 { font-size: 1.35rem; font-weight: 800; letter-spacing: -.02em; margin: 0; color: var(--text); }
  .flow { display: flex; gap: 4px; flex-wrap: wrap; margin-top: 6px; }
  .flow span { white-space: nowrap; }
  .flow span {
    font-size: .66rem; font-weight: 600; color: var(--text-2); padding: 3px 7px; border-radius: 99px;
    background: var(--soft); border: 1px solid var(--line);
  }
  .flow span b { color: var(--accent); margin-right: 4px; }
  .drive {
    display: flex; align-items: center; gap: 10px; padding: 9px 15px; border-radius: 999px; min-width: 0; max-width: 100%;
    background: var(--ok-soft); border: 1px solid var(--ok-line); font-size: .83rem; color: var(--c-047857, #047857);
  }
  .drive b { color: var(--c-064e3b, #064e3b); font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  /* Header: title | tabs (exact center) | Saving to — rendu page-layum tabs ore idathula */
  header { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: 12px; }
  header .tabs { justify-self: center; }
  header .drive { justify-self: end; }
  .drive.hide { display: none !important; }
  .hright { justify-self: end; display: flex; align-items: center; gap: 10px; min-width: 0; flex-wrap: wrap; justify-content: flex-end; }
  header .qsearch { margin: 0; width: 340px; max-width: 100%; }
  header .qs-box, header .qs-btn { height: 38px; }
  /* Boarding Pass: search + "Saving to" ore line-la (header uyaram maaradhu) */
  .hright:has(.drive:not(.hide)) { flex-wrap: nowrap; }
  .hright:has(.drive:not(.hide)) .qsearch { width: 300px; }
  .hright:has(.drive:not(.hide)) .qs-btn { padding: 0 12px !important; }
  .hright .drive { padding: 8px 12px; gap: 8px; }
  .hright .drive > span:not(.dot) { display: none; }
  @media (max-width: 760px) { header .qsearch { width: 100%; flex: 1 1 100%; order: 5; } }
  /* Queue header: [Incomplete Checkin / Success Checkin] [Clear finished] */
  .hacts { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
  .pickbtn {
    display: inline-flex; align-items: center; gap: 7px; padding: 8px 14px; border-radius: 12px; cursor: pointer;
    font-family: inherit; font-size: .8rem; font-weight: 700; transition: .2s ease; white-space: nowrap;
  }
  .pickbtn svg { width: 16px; height: 16px; }
  .pickbtn.inc { color: var(--c-b45309, #b45309); background: var(--warn-soft); border: 1px solid var(--warn-line); }
  .pickbtn.inc:hover { background: var(--c-fef3c7, #fef3c7); border-color: #f59e0b; box-shadow: 0 6px 16px rgba(217, 119, 6, .18); }
  .pickbtn.suc { color: var(--c-047857, #047857); background: var(--ok-soft); border: 1px solid var(--ok-line); }
  .pickbtn.suc:hover { background: var(--c-d1fae5, #d1fae5); border-color: #10b981; box-shadow: 0 6px 16px rgba(16, 185, 129, .18); }
  .pickbtn:hover { transform: translateY(-1px); }
  .pickbtn:disabled { opacity: .6; cursor: wait; transform: none; box-shadow: none; }
  /* Web Checkin mattum: Bulk / Single toggle, Phone + Email */
  body:not([data-kind="checkin"]) .ci-only { display: none !important; }
  .modes { flex: none; background: var(--card); box-shadow: var(--shadow); }
  .modes a { flex: 1; justify-content: center; }
  aside[data-mode="bulk"] #singleCard,
  aside[data-mode="single"] #bulkCard { display: none; }
  .contact { display: grid; gap: 10px; margin-top: 10px; }
  .phone { display: flex; align-items: stretch; }
  .phone span { display: grid; place-items: center; padding: 0 12px; border: 1px solid var(--line-strong); border-right: 0;
    border-radius: 11px 0 0 11px; background: var(--soft); font-weight: 700; color: var(--text-2); font-size: .9rem; }
  .phone input { border-radius: 0 11px 11px 0 !important; }
  .field label .req { color: var(--err); }
  .fhint { font-size: .74rem; font-weight: 600; color: var(--muted); margin-top: 6px; }
  .field label .opt { font-weight: 600; color: var(--muted); text-transform: none; letter-spacing: 0; }
  .fhint.ok { color: var(--ok); }
  .fhint.bad { color: var(--err); }
  #singleForm .natrow-hint { margin-top: -8px; }
  #phoneHint:empty { display: none; }
  #singleForm .natrow .phone input { min-width: 0; padding-left: 10px; padding-right: 8px; }
  #singleForm .natrow .phone span { padding: 0 9px; }
  body:not([data-kind="checkin"]) .natrow { grid-template-columns: 1fr; }
  input[type=tel], input[type=email] {
    width: 100%; padding: 11px 13px; border-radius: 11px; border: 1px solid var(--line-strong);
    background: var(--card, #fff); color: var(--text); font: 700 .94rem inherit; font-family: inherit; outline: none; transition: .2s;
  }
  input[type=tel] { letter-spacing: .05em; }
  input[type=tel]::placeholder, input[type=email]::placeholder { color: var(--c-b6bdcc, #b6bdcc); font-weight: 500; }
  input[type=tel]:focus, input[type=email]:focus { border-color: var(--accent); box-shadow: 0 0 0 4px rgba(79, 70, 229, .12); }  /* idam irukkum, theriyaadhu -> tabs nagaraadhu */
  @media (max-width: 1100px) {
    header { display: flex; }
    .hright { margin-left: auto; }
  }
  .tabs { display: flex; gap: 4px; padding: 4px; border-radius: 14px; background: var(--soft); border: 1px solid var(--line); }
  .tabs a {
    display: inline-flex; align-items: center; gap: 7px; padding: 9px 12px; border-radius: 10px; text-decoration: none;
    font-size: .85rem; font-weight: 700; color: var(--muted); transition: .2s ease; white-space: nowrap;
  }
  .tabs a svg { width: 17px; height: 17px; }
  .tabs a:hover { color: var(--accent); background: var(--card, #fff); }
  .tabs a.on { color: #fff; background: var(--grad); box-shadow: 0 6px 16px rgba(79, 70, 229, .28); }
  /* BP Portal-kulla (iframe) open aana, portal tabs-e navigation -> inga header tabs theva illa */
  .framed header > .tabs { display: none; }     /* portal-kulla: page tabs portal-laye irukku */
  .framed header { grid-template-columns: minmax(0, 1fr) auto; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: #10b981; box-shadow: 0 0 0 3px rgba(16, 185, 129, .2); flex: none; animation: glow 2s ease-in-out infinite; }
  @keyframes glow { 50% { box-shadow: 0 0 0 6px rgba(16, 185, 129, .08); } }

  /* ---------- Layout ---------- */
  .grid { flex: 1; min-height: 0; display: grid; grid-template-columns: 360px minmax(0, 1fr); gap: 16px; }
  aside { display: flex; flex-direction: column; gap: 16px; min-height: 0; overflow-y: auto; }
  .card { background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); padding: 20px; box-shadow: var(--shadow); }
  .card h2 { font-size: 1rem; font-weight: 800; margin: 0 0 4px; display: flex; align-items: center; gap: 9px; color: var(--text); }
  .card h2 .ic { width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; background: var(--grad); }
  .card h2 .ic svg { width: 15px; height: 15px; }
  .card p.sub { color: var(--muted); font-size: .84rem; margin: 0 0 14px; line-height: 1.5; }
  .card p.sub b { color: var(--text-2); }

  /* ---------- Dropzone ---------- */
  .drop {
    display: block; position: relative; border: 2px dashed var(--c-c7cdf9, #c7cdf9); border-radius: 14px;
    padding: 24px 16px; text-align: center; cursor: pointer; transition: .2s ease; background: var(--c-f7f8ff, #f7f8ff);
  }
  .drop:hover, .drop.over { border-color: var(--accent); background: var(--accent-soft); }
  .drop input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
  .drop .ico {
    width: 52px; height: 52px; margin: 0 auto 10px; border-radius: 14px; display: grid; place-items: center;
    background: var(--ok-soft); color: var(--ok); border: 1px solid var(--ok-line);
  }
  .drop .ico svg { width: 26px; height: 26px; }
  .drop strong { display: block; font-size: .95rem; color: var(--text); }
  .drop span { color: var(--muted); font-size: .8rem; }
  .picked { margin-top: 10px; font-size: .84rem; color: var(--accent); font-weight: 600; min-height: 1.2em; word-break: break-all; }

  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 8px; width: 100%;
    padding: 12px 18px; margin-top: 10px; border: 0; border-radius: 12px; cursor: pointer;
    font: 700 .94rem inherit; font-family: inherit; color: #fff; text-decoration: none;
    background: var(--grad); box-shadow: 0 6px 16px rgba(79, 70, 229, .28); transition: .2s ease;
  }
  .btn:hover { transform: translateY(-1px); box-shadow: 0 10px 22px rgba(79, 70, 229, .35); }
  .btn:disabled { background: var(--c-e2e5ef, #e2e5ef); color: var(--c-94a3b8, #94a3b8); cursor: not-allowed; transform: none; box-shadow: none; }
  .btn.ghost { background: var(--card, #fff); color: var(--text-2); border: 1px solid var(--line-strong); box-shadow: none; font-weight: 700; }
  .btn.ghost:hover { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  /* Clear finished = X icon button (ellaa page-um) */
  #clearBtn.xbtn { display: inline-grid; place-items: center; width: 38px; height: 38px; min-width: 0; padding: 0; border-radius: 12px; }
  #clearBtn.xbtn:hover:not(:disabled) { border-color: #e11d48; color: #e11d48; background: #fff1f2; }
  #clearBtn.xbtn:disabled { opacity: .45; cursor: not-allowed; }   /* clear panna onnum illa */
  .link { color: var(--accent); font-size: .82rem; font-weight: 600; text-decoration: none; display: inline-flex; gap: 6px; align-items: center; margin-top: 12px; }
  .link:hover { text-decoration: underline; }

  .field label { display: block; font-size: .72rem; color: var(--muted); margin: 0 0 6px; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; }
  .row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  input[type=text] {
    width: 100%; padding: 11px 13px; border-radius: 11px; border: 1px solid var(--line-strong);
    background: var(--card, #fff); color: var(--text); font: 700 .94rem inherit; font-family: inherit;
    text-transform: uppercase; letter-spacing: .05em; outline: none; transition: .2s;
  }
  input[type=text]::placeholder { color: var(--c-b6bdcc, #b6bdcc); font-weight: 500; }
  input[type=text]:focus { border-color: var(--accent); box-shadow: 0 0 0 4px rgba(79, 70, 229, .12); }

  /* Verify -> Manual / Automatic popup */
  .rm-opt.off { opacity: .5; }
  #rmGo:disabled { opacity: .45; cursor: not-allowed; box-shadow: none; }
  #rmStep1 .rm-opts.two { grid-template-columns: 1fr; }   /* options one below the other */
  .rm-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; }
  .rm-top .rm-file { margin-bottom: 0; min-width: 0; }
  .rm-vt { flex: none; display: inline-flex; align-items: center; gap: 7px; padding: 7px 13px; border-radius: 999px; cursor: pointer;
           border: 1px solid var(--accent); background: var(--accent-soft, #eef4fb); color: var(--accent); font: 700 .8rem var(--font, inherit); }
  .rm-vt svg { width: 15px; height: 15px; }
  .rm-vt.on { background: var(--accent); color: #fff; }
  .rm-vt[hidden] { display: none; }   /* TeSePr ID: View Timer illa */
  .rm-tm { margin-bottom: 14px; padding: 12px; border-radius: 14px; border: 1px solid var(--line); background: var(--soft, #f8fafc); }
  .rm-tm-h { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; font-size: .74rem; font-weight: 800;
             letter-spacing: .05em; text-transform: uppercase; color: var(--muted); }
  .rm-tm-h small { text-transform: none; letter-spacing: 0; color: var(--accent); background: var(--accent-soft, #eef4fb); padding: 2px 9px; border-radius: 999px; font-size: .74rem; }
  .rm-tm-g { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .rm-tm-c { background: var(--card, #fff); border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px 6px; }
  .rm-tm-c h5 { margin: 0 0 4px; padding-bottom: 7px; border-bottom: 1px dashed var(--line); font-size: .84rem; font-weight: 800; display: flex; align-items: center; gap: 7px; }
  .rm-tm-c h5 i { width: 8px; height: 8px; border-radius: 50%; }
  .rm-tm-r { display: flex; justify-content: space-between; gap: 8px; padding: 4px 0; font-size: .78rem; color: var(--text-2, #475569); }
  .rm-tm-r b { flex: none; font-size: .72rem; font-weight: 800; color: var(--text); background: var(--accent-soft, #eef4fb); padding: 2px 8px; border-radius: 999px; }
  @media (max-width: 520px) { .rm-tm-g { grid-template-columns: 1fr; } }
  .rm-back { position: fixed; inset: 0; z-index: 60; display: none; align-items: center; justify-content: center; padding: 16px;
             background: rgba(15, 23, 42, .5); backdrop-filter: blur(4px); }
  .rm-back.show { display: flex; }
  .rm { width: 560px; max-width: 100%; max-height: calc(100vh - 32px); display: flex; flex-direction: column; background: var(--card, #fff);
        border-radius: 22px; box-shadow: 0 30px 80px rgba(15, 23, 42, .35); animation: rm-in .2s ease; overflow: hidden; }
  .rm.wide { width: 980px; }
  @keyframes rm-in { from { opacity: 0; transform: translateY(12px) scale(.98); } }
  .rm-head { display: flex; align-items: center; gap: 14px; padding: 20px 24px; border-bottom: 1px solid var(--line);
             background: linear-gradient(180deg, #f8f9ff, #fff); }
  .rm-head .hi { width: 44px; height: 44px; border-radius: 13px; display: grid; place-items: center; flex: none; color: #fff;
                 background: var(--grad); box-shadow: 0 8px 20px rgba(79, 70, 229, .3); }
  .rm-head .hi svg { width: 22px; height: 22px; }
  .rm-head h3 { margin: 0; font-size: 1.15rem; font-weight: 800; letter-spacing: -.01em; }
  .rm-head p { margin: 2px 0 0; color: var(--muted); font-size: .84rem; }
  .rm-x { margin-left: auto; width: 34px; height: 34px; border-radius: 10px; border: 1px solid var(--line); background: var(--card, #fff);
          color: var(--muted); cursor: pointer; display: grid; place-items: center; flex: none; }
  .rm-x:hover { color: var(--text); border-color: var(--line-strong); }
  .rm-x svg { width: 16px; height: 16px; }
  .rm-body { padding: 20px 24px; overflow-y: auto; }
  .rm-file { display: inline-flex; align-items: center; gap: 8px; max-width: 100%; margin-bottom: 14px; padding: 7px 12px;
             border-radius: 999px; background: var(--soft); border: 1px solid var(--line); font-size: .8rem; font-weight: 700;
             color: var(--text-2); }
  .rm-file span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .rm-file svg { width: 15px; height: 15px; color: var(--accent); flex: none; }
  .rm-opts { display: grid; gap: 12px; }
  .rm-opts.two { grid-template-columns: 1fr 1fr; }
  .rm-opt { position: relative; display: flex; gap: 14px; align-items: center; text-align: left; width: 100%; padding: 16px 44px 16px 16px;
            cursor: pointer; border: 1.5px solid var(--line); border-radius: 16px; background: var(--card, #fff); font: inherit; color: var(--text);
            transition: .15s ease; }
  .rm-opt:hover { border-color: var(--c-a5b4fc, #a5b4fc); box-shadow: 0 6px 18px rgba(15, 23, 42, .06); transform: translateY(-1px); }
  .rm-opt.on { border-color: var(--accent); background: var(--c-fafaff, #fafaff); box-shadow: 0 0 0 4px rgba(79, 70, 229, .12); }
  .rm-opt::after { content: ""; position: absolute; right: 16px; top: 50%; width: 18px; height: 18px; margin-top: -9px;
                   border-radius: 50%; border: 2px solid var(--line-strong); background: var(--card, #fff); transition: .15s ease; }
  .rm-opt.on::after { border-color: var(--accent); background: var(--accent); box-shadow: inset 0 0 0 3px #fff; }
  .rm-opts:not(.two) .rm-opt::after { content: "›"; border: 0; background: none; width: auto; height: auto; margin-top: -14px;
                                      font-size: 1.5rem; font-weight: 700; color: var(--faint, var(--c-94a3b8, #94a3b8)); box-shadow: none; }
  .rm-opt .ri { width: 46px; height: 46px; border-radius: 14px; display: grid; place-items: center; flex: none; }
  .rm-opt .ri svg { width: 22px; height: 22px; }
  .rm-opt.m .ri { background: var(--accent-soft); color: var(--accent); }
  .rm-opt.a .ri { background: var(--ok-soft); color: var(--ok); }
  .rm-opt.d .ri { background: var(--warn-soft); color: var(--warn); }
  .rm-opt b { display: block; font-size: 1rem; font-weight: 800; margin-bottom: 3px; }
  .rm-opt small { color: var(--muted); font-size: .82rem; line-height: 1.45; display: block; }

  /* Times table: oru step = oru row (horizontal) */
  .rt-title { display: flex; align-items: center; gap: 8px; margin: 20px 0 10px; font-size: .78rem; font-weight: 800;
              color: var(--text-2); text-transform: uppercase; letter-spacing: .06em; }
  .rt-title::after { content: ""; flex: 1; height: 1px; background: var(--line); }
  .rt { display: grid; gap: 10px; }
  .rt-row { position: relative; display: grid; grid-template-columns: 190px minmax(0, 1fr); align-items: center;
            border: 1px solid var(--line); border-radius: 16px; background: var(--card, #fff); transition: .15s ease; }
  .rt-row:hover { border-color: var(--c-c7d2fe, #c7d2fe); }
  .rt-row + .rt-row::before { content: ""; position: absolute; left: 36px; top: -11px; width: 2px; height: 10px; background: var(--c-c7d2fe, #c7d2fe); }
  .rt-step { display: flex; align-items: center; gap: 12px; padding: 14px 16px; }
  .rt-step .si { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; flex: none; }
  .rt-step .si svg { width: 20px; height: 20px; }
  .rt-step b { display: block; font-size: .92rem; font-weight: 800; color: var(--text); }
  .rt-step small { display: block; font-size: .7rem; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; }
  .rt-row.g-checkin .si { background: var(--c-eef0ff, #eef0ff); color: #4338ca; }
  .rt-row.g-bp .si { background: var(--c-e0f2fe, #e0f2fe); color: #0369a1; }
  .rt-row.g-waas .si { background: var(--c-dcfce7, #dcfce7); color: var(--c-15803d, #15803d); }
  .rt-row.g-flown .si { background: var(--c-fef3c7, #fef3c7); color: var(--c-b45309, #b45309); }
  .rt-fields { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; padding: 12px 18px 12px 0; }
  .rt-f label { display: block; margin-bottom: 6px; font-size: .74rem; font-weight: 700; color: var(--muted);
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .ig { display: inline-flex; align-items: stretch; height: 40px; border: 1.5px solid var(--line-strong); border-radius: 11px;
        background: var(--card, #fff); overflow: hidden; transition: .15s ease; }
  .ig:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(79, 70, 229, .14); }
  .ig input { width: 64px; border: 0; outline: none; padding: 0 10px; font: 800 .98rem var(--font, inherit); color: var(--text);
              background: transparent; text-align: center; -moz-appearance: textfield; }
  .ig input::-webkit-outer-spin-button, .ig input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }
  .ig select, .ig .unit { border: 0; border-left: 1.5px solid var(--line); outline: none; padding: 0 10px; background: var(--soft);
                          font: 700 .82rem var(--font, inherit); color: var(--text-2); cursor: pointer; }
  .ig .unit { display: flex; align-items: center; cursor: default; }
  /* Default Time: read-only (value mattum theriyum) */
  .rt.ro .ig { border-color: transparent; background: var(--soft); }
  .rt.ro .ig input, .rt.ro .ig select { pointer-events: none; }
  .rt.ro .ig select { -webkit-appearance: none; appearance: none; border-left-color: var(--c-e2e5ef, #e2e5ef); padding-right: 12px; }
  /* Step 1 row right side: Start on (Date + Time). Default Time-la kooda edit pannalaam */
  .rt-start { min-width: 0; }   /* fields-ku adutha column (Web Checkin row-la romba right-la poagaadhu) */
  /* Default Time: Start on / Download on fixed (Settings-la save pannadhu) - maaththa mudiyaadhu */
  .sdt.ro { border-color: transparent; background: var(--soft); box-shadow: none; }
  .sdt.ro.set { background: var(--accent-soft); }
  .sdt.ro .sdt-btn { cursor: default; }
  .sdt.ro .sdt-x { display: none; }
  .sdt.ro:hover, .sdt.ro:focus-within { border-color: transparent; box-shadow: none; }   /* Default Time: hover-la colour maaradhu */
  /* Desktop: 4 columns -> Boarding Pass row-la "Download on" ore line-la; Start on / Download on rendum 4th column-la align */
  @media (min-width: 861px) {
    .rm.wide { width: 1060px; }
    .rt-fields { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
    .rt-row { grid-template-columns: 172px minmax(0, 1fr); }   /* fields-ku konjam idam -> "Current Date & Time" muzhusaa */
    /* Columns content-padi: 3rd (Stop after) narrow -> Download on pakkathula; Start on / Download on box-ku adhiga idam */
    .rt-fields { grid-template-columns: 185px 185px 125px minmax(0, 1fr); }
    .rt-fields > .rt-start:nth-child(3) { grid-column: 3 / -1; }   /* Web Checkin row: 2 fields apram udane */
    .sdt { max-width: 250px; }
    .sdt-btn { font-size: .76rem; padding: 0 8px; gap: 7px; letter-spacing: -.01em; }
    .sdt-btn .ic { width: 24px; height: 24px; }
  }
  .sdt { position: relative; display: flex; align-items: center; height: 40px; max-width: 100%; border: 1.5px solid var(--line-strong);
         border-radius: 11px; background: var(--card, #fff); transition: .15s ease; }
  .sdt:hover, .sdt:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .12); }
  .sdt-btn { flex: 1; min-width: 0; height: 100%; display: flex; align-items: center; gap: 9px; padding: 0 12px; border: 0; background: none;
             cursor: pointer; font: 700 .88rem var(--font, inherit); color: var(--text-2); text-align: left; }
  .sdt-btn .ic { width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; flex: none;
                 background: var(--accent-soft); color: var(--accent); }
  .sdt-btn .ic svg { width: 15px; height: 15px; }
  .sdt-btn span:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sdt.set { border-color: var(--accent); background: var(--accent-soft); }
  .sdt.set .sdt-btn { color: var(--accent); font-weight: 800; }
  .sdt.set .sdt-btn .ic { background: var(--accent); color: #fff; }
  .sdt-x { width: 30px; height: 30px; margin-right: 5px; border: 0; border-radius: 8px; background: none; cursor: pointer; flex: none;
           color: var(--muted); display: grid; place-items: center; }
  .sdt-x:hover { background: var(--c-fff1f3, #fff1f3); color: var(--c-be123c, #be123c); }
  .sdt-x svg { width: 14px; height: 14px; }
  .sdt-x[hidden] { display: none; }
  /* Start on picker: calendar + time (namma style) */
  .sdp { position: fixed; z-index: 120; width: 530px; max-width: calc(100vw - 16px); display: grid; grid-template-columns: minmax(0, 1fr) 204px;
         background: var(--card, #fff); border: 1px solid var(--line); border-radius: 18px; overflow: hidden;
         box-shadow: 0 24px 60px rgba(15, 23, 42, .22), 0 2px 6px rgba(15, 23, 42, .08); font-family: var(--font, inherit); }
  .sdp[hidden] { display: none; }
  .sdp-cal { padding: 14px 14px 10px; }
  .sdp-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
  .sdp-head b { font-size: .95rem; font-weight: 800; color: var(--text); }
  .sdp-nav { width: 32px; height: 32px; border-radius: 9px; border: 1px solid var(--line); background: var(--card, #fff); color: var(--text-2);
             font: 700 1.2rem/1 var(--font, inherit); cursor: pointer; display: grid; place-items: center; padding-bottom: 3px; }
  .sdp-nav:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .sdp-nav:disabled { opacity: .35; cursor: default; }
  .sdp-week, .sdp-days { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); }
  .sdp-week span { text-align: center; font-size: .64rem; font-weight: 800; color: var(--muted); text-transform: uppercase; padding: 4px 0 6px; }
  .sdp-days { row-gap: 3px; }
  .sdp-d { height: 34px; border: 0; background: none; border-radius: 10px; cursor: pointer; font: 700 .82rem var(--font, inherit); color: var(--text); }
  .sdp-d:hover:not(:disabled) { background: var(--soft); box-shadow: inset 0 0 0 1px var(--line-strong); }
  .sdp-d.out { color: var(--c-94a3b8, #94a3b8); }
  .sdp-d:disabled { color: var(--c-cbd5e1, #cbd5e1); cursor: default; }
  .sdp-d.now { box-shadow: inset 0 0 0 2px var(--accent); color: var(--accent); }
  .sdp-d.on { background: var(--accent); color: #fff; box-shadow: 0 4px 10px rgba(var(--b1rgb, 59, 111, 182), .3); }
  .sdp-time { display: flex; flex-direction: column; gap: 12px; padding: 14px 12px; background: var(--soft); border-left: 1px solid var(--line); }
  .sdp-tl { display: flex; align-items: center; gap: 6px; font-size: .68rem; font-weight: 800; color: var(--muted); text-transform: uppercase; letter-spacing: .08em; }
  .sdp-tl svg { width: 13px; height: 13px; }
  /* Time: normal white card - Hour / Minute type pannalaam (▲▼-um), AM / PM */
  .sdp .sdp-face { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 14px 10px; border-radius: 14px;
             background: var(--card, #fff); border: 1px solid var(--line, #e5e8f1); box-shadow: 0 1px 3px rgba(15, 23, 42, .05); }
  .sdp .sdp-clock { display: flex; align-items: center; gap: 6px; }
  .sdp .sdp-col { display: flex; flex-direction: column; align-items: center; gap: 2px; }
  .sdp .sdp-col button { width: 36px; height: 20px; border: 0; border-radius: 6px; background: none; color: var(--muted, #64748b); cursor: pointer;
                    display: grid; place-items: center; padding: 0; }
  .sdp .sdp-col button:hover { background: var(--soft, #f8f9fd); color: var(--accent, #3b6fb6); }
  .sdp .sdp-col button svg { width: 15px; height: 15px; }
  .sdp .sdp-col input { width: 52px; height: 44px; box-sizing: border-box; margin: 0; padding: 0; text-align: center; border-radius: 10px;
                   border: 1.5px solid var(--line-strong, #d3d8e6); background: var(--card, #fff); color: var(--text, #0f172a); outline: none;
                   font: 800 1.3rem var(--font, inherit); font-variant-numeric: tabular-nums; transition: .12s ease; }
  .sdp .sdp-col input:focus { border-color: var(--accent, #3b6fb6); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .14); }
  .sdp .sdp-colon { font-size: 1.3rem; font-weight: 800; color: var(--muted, #64748b); padding-bottom: 2px; }
  .sdp .sdp-ampm { display: inline-flex; padding: 3px; gap: 3px; border-radius: 10px; background: var(--soft, #f8f9fd); border: 1px solid var(--line, #e5e8f1); }
  .sdp .sdp-ampm button { border: 0; background: none; padding: 6px 16px; border-radius: 8px; cursor: pointer; font: 800 .8rem var(--font, inherit);
                     color: var(--text-2, #334155); }
  .sdp .sdp-ampm button.on { background: var(--accent, #3b6fb6); color: #fff; box-shadow: 0 2px 6px rgba(var(--b1rgb, 59, 111, 182), .3); }
  /* Current date & time: soft blue pill (icon circle); select aanaa gradient */
  .sdp .sdp-now { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 46px; box-sizing: border-box; margin: 0; padding: 7px 12px 7px 7px;
             border-radius: 13px; cursor: pointer; text-align: left; border: 1px solid var(--c-c7d2fe, var(--b1s2, #c6def3));
             background: var(--accent-soft, #e9f2fb); color: var(--accent, #3b6fb6); font: 800 .8rem/1.2 var(--font, inherit);
             transition: .15s ease; outline: none; }
  .sdp .sdp-now .ni { width: 32px; height: 32px; border-radius: 10px; display: grid; place-items: center; flex: none; background: var(--card, #fff);
                 color: var(--accent, #3b6fb6); box-shadow: 0 1px 3px rgba(15, 23, 42, .1); }
  .sdp .sdp-now .ni svg { width: 17px; height: 17px; }
  .sdp .sdp-now small { display: block; margin-top: 1px; font-size: .68rem; font-weight: 700; opacity: .75; }
  .sdp .sdp-now:hover { transform: translateY(-1px); box-shadow: 0 6px 14px rgba(var(--b1rgb, 59, 111, 182), .18); }
  .sdp .sdp-now:focus-visible { box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .25); }
  .sdp .sdp-now.on { border-color: transparent; color: #fff; background: var(--grad, linear-gradient(135deg, #4f3c99, #3e87c7 50%, #18bcd4));
                box-shadow: 0 8px 18px rgba(var(--b1rgb, 59, 111, 182), .3); }
  .sdp .sdp-now.on .ni { background: rgba(255, 255, 255, .2); color: #fff; box-shadow: none; }
  /* Time pattern: Hour : Minute + AM / PM ore row-la; digits keezha HR / MIN (colours maaradhu) */
  .sdp .sdp-face { flex-direction: row; justify-content: center; align-items: center; gap: 10px; padding: 12px 10px; }
  .sdp .sdp-clock { gap: 4px; }
  .sdp .sdp-col::after { content: attr(data-l); margin-top: 1px; font-size: .58rem; font-weight: 800; letter-spacing: .1em; color: var(--muted, #64748b); }
  .sdp .sdp-col button { width: 30px; height: 18px; }
  .sdp .sdp-col input { width: 46px; height: 46px; border: 0; border-radius: 12px; background: var(--soft, #f8f9fd); font-size: 1.45rem; }
  .sdp .sdp-col input:focus { background: var(--card, #fff); box-shadow: inset 0 0 0 2px var(--accent, #3b6fb6), 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .12); }
  .sdp .sdp-colon { padding-bottom: 14px; }
  .sdp .sdp-ampm { flex-direction: column; }
  .sdp .sdp-ampm button { padding: 8px 10px; font-size: .74rem; }
  /* Current date & time: ore line */
  .sdp .sdp-now { justify-content: center; gap: 8px; min-height: 42px; padding: 6px 10px 6px 6px; white-space: nowrap; font-size: .78rem; }
  .sdp .sdp-now .ni { width: 28px; height: 28px; border-radius: 9px; }
  .sdp .sdp-now .ni svg { width: 15px; height: 15px; }
  /* Gradient border-kku keezha repeat aagaama (ending-la dark line illa) - Records button maadhiri smooth */
  .sdp .sdp-now.on { border: 0; padding: 7px 11px 7px 7px; background-origin: border-box; background-repeat: no-repeat; }
  .sdp-foot { grid-column: 1 / -1; display: flex; align-items: center; gap: 8px; padding: 11px 14px; border-top: 1px solid var(--line);
              background: var(--c-fbfbfe, #fbfbfe); }
  .sdp-sum { flex: 1; min-width: 0; font-size: .8rem; font-weight: 700; color: var(--text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sdp-sum.err { color: var(--c-be123c, #be123c); white-space: normal; }
  .sdp-foot button { border: 0; border-radius: 10px; padding: 8px 16px; cursor: pointer; font: 800 .84rem var(--font, inherit); }
  .sdp-clear { background: var(--card, #fff) !important; color: var(--text-2); box-shadow: inset 0 0 0 1px var(--line-strong); }
  .sdp-set { color: #fff; background: var(--grad, var(--accent)); }
  @media (max-width: 560px) { .sdp { grid-template-columns: minmax(0, 1fr); } .sdp-time { border-left: 0; border-top: 1px solid var(--line); } }

  @media (max-width: 860px) { .rt-start { grid-column: 1 / -1; } .sdt { max-width: 320px; } }
  /* Automatic: eppo start aaganum (Start now / Set date & time) */
  .rm-when { margin: 4px 0 6px; }
  .rm-when .rt-title { margin-top: 18px; }
  .rm-when-row { display: flex; align-items: flex-end; gap: 16px; flex-wrap: wrap; }
  .rm-seg { display: inline-flex; padding: 4px; gap: 4px; border-radius: 13px; background: var(--soft); border: 1px solid var(--line); }
  .rm-seg button { border: 0; background: none; padding: 9px 16px; border-radius: 10px; cursor: pointer;
                   font: 700 .85rem var(--font, inherit); color: var(--text-2); display: inline-flex; align-items: center; gap: 7px; }
  .rm-seg button svg { width: 16px; height: 16px; }
  .rm-seg button.on { background: var(--card, #fff); color: var(--accent); box-shadow: 0 1px 3px rgba(15, 23, 42, .12); }
  .rm-when-at { display: flex; gap: 12px; flex-wrap: wrap; }
  .rm-when-at[hidden] { display: none; }
  .rm-when-at .rt-f .ig input { width: auto; min-width: 150px; text-align: left; font-size: .9rem; }
  .rm-when-note { margin-top: 8px; font-size: .8rem; font-weight: 600; color: var(--muted); }
  .rm-when-note b { color: var(--text); }
  .rm-err { display: none; margin-top: 14px; padding: 10px 14px; border-radius: 12px; background: var(--c-fff1f3, #fff1f3); border: 1px solid var(--c-fecdd3, #fecdd3);
            color: var(--c-be123c, #be123c); font-size: .84rem; font-weight: 700; }
  .rm-err:not(:empty) { display: block; }
  .rm-foot { display: flex; align-items: center; gap: 12px; padding: 16px 24px; border-top: 1px solid var(--line); background: var(--c-fbfbfe, #fbfbfe); }
  .rm-foot .flow { flex: 1; min-width: 0; font-size: .8rem; color: var(--muted); font-weight: 600; text-align: center;
                   white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rm-foot .btn { width: auto; padding: 11px 20px; }
  .rm-foot #rmGo { padding: 11px 26px; }
  .rm-foot [hidden] { display: none !important; }
  .rt.ro .ig select { color: var(--text-2); opacity: 1; }
  @media (max-width: 860px) {
    .rm-opts.two { grid-template-columns: 1fr; }
    .rt-row { grid-template-columns: 1fr; }
    .rt-row + .rt-row::before { display: none; }
    .rt-fields { grid-template-columns: 1fr 1fr; padding: 0 16px 14px; }
    .rm-foot .flow { display: none; }
  }
  /* Retry button (failed rows) */
  .rbtn { display: inline-flex; align-items: center; gap: 5px; margin-left: 6px; padding: 4px 10px; border-radius: 999px;
          border: 1px solid var(--c-c7d2fe, #c7d2fe); background: var(--c-eef0ff, #eef0ff); color: #4338ca; font: 700 .74rem inherit; font-family: inherit;
          cursor: pointer; transition: .15s ease; vertical-align: middle; }
  .rbtn:hover { background: #4f46e5; color: #fff; border-color: #4f46e5; }
  .rbtn svg { width: 12px; height: 12px; }
  .retry-all { color: #4338ca !important; border-color: var(--c-c7d2fe, #c7d2fe) !important; background: var(--c-eef0ff, #eef0ff) !important; }
  .retry-all[hidden] { display: none !important; }
  /* Upload problems: endha row, enna thappu */
  .probs { display: none; margin-top: 10px; border: 1px solid var(--c-fde68a, #fde68a); background: var(--c-fffbeb, #fffbeb); border-radius: 12px; overflow: hidden; }
  .probs.show { display: block; }
  .probs .ph { display: flex; align-items: center; gap: 8px; padding: 9px 12px; font-size: .8rem; font-weight: 800; color: var(--c-92400e, #92400e);
               border-bottom: 1px solid var(--c-fde68a, #fde68a); }
  .probs ul { list-style: none; margin: 0; padding: 4px 0; max-height: 180px; overflow-y: auto; }
  .probs li { display: flex; gap: 8px; padding: 5px 12px; font-size: .78rem; color: var(--c-78350f, #78350f); line-height: 1.4; }
  .probs li b { flex: none; min-width: 48px; color: var(--c-b45309, #b45309); }
  .probs .more { padding: 6px 12px 9px; font-size: .75rem; color: var(--c-92400e, #92400e); font-weight: 700; }
  .toast { margin-top: 10px; font-size: .84rem; font-weight: 600; padding: 10px 12px; border-radius: 10px; display: none; }
  .toast.show { display: block; }
  .toast.err { background: var(--err-soft); color: var(--err); border: 1px solid var(--err-line); }
  .toast.ok { background: var(--ok-soft); color: var(--ok); border: 1px solid var(--ok-line); }

  /* ---------- Queue panel ---------- */
  main.card { display: flex; flex-direction: column; min-height: 0; padding: 20px 20px 12px; }
  .stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; flex: none; }
  .stat { min-width: 0; padding: 14px 16px; border-radius: 14px; border: 1px solid var(--line); background: var(--soft); display: flex; align-items: center; gap: 12px; }
  .stat { cursor: pointer; user-select: none; transition: .15s ease; }
  .stat:hover { background: var(--card, #fff); border-color: var(--c-c7d2fe, #c7d2fe); transform: translateY(-1px); }
  .stat.on { background: var(--card, #fff); border-color: var(--accent); box-shadow: 0 0 0 3px rgba(79, 70, 229, .14); }
  .stat:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .fnote { display: none; align-items: center; gap: 8px; font-size: .8rem; color: var(--muted); font-weight: 600; }
  .fnote.show { display: inline-flex; }
  .fnote button { border: 0; background: var(--accent-soft); color: var(--accent); font-weight: 700; font-size: .75rem; padding: 4px 10px;
                  border-radius: 999px; cursor: pointer; font-family: inherit; }
  .nomatch { padding: 28px 12px; text-align: center; color: var(--muted); font-size: .88rem; }
  .stat .si { width: 40px; height: 40px; border-radius: 11px; display: grid; place-items: center; flex: none; }
  .stat .si svg { width: 20px; height: 20px; }
  .stat .n { font-size: 1.6rem; font-weight: 800; line-height: 1; font-variant-numeric: tabular-nums; color: var(--text); }
  .stat .l { font-size: .7rem; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: .06em; margin-top: 4px; }
  .stat.t .si { background: var(--accent-soft); color: var(--accent); }
  .stat.ok .si { background: var(--ok-soft); color: var(--ok); }
  .stat.ok .n { color: var(--ok); }
  .stat.warn .si { background: var(--warn-soft); color: var(--warn); }
  .stat.warn .n { color: var(--warn); }
  .stat.err .si { background: var(--err-soft); color: var(--err); }
  .stat.err .n { color: var(--err); }

  .progress-wrap { display: flex; align-items: center; gap: 12px; margin: 16px 0 14px; flex: none; }
  .progress { flex: 1; height: 8px; border-radius: 99px; background: var(--c-eceff6, #eceff6); overflow: hidden; }
  .progress i { display: block; height: 100%; width: 0; border-radius: inherit; transition: width .6s ease; background: var(--grad); }
  .pct { font-size: .85rem; font-weight: 800; color: var(--text-2); min-width: 44px; text-align: right; font-variant-numeric: tabular-nums; }

  .head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; flex: none; }
  .head { flex-wrap: wrap; }
  .head h2 { margin: 0; display: flex; align-items: center; gap: 10px; white-space: nowrap; flex: none; }
  .now { font-size: .74rem; font-weight: 700; color: var(--info); padding: 4px 10px; border-radius: 999px;
         background: var(--c-eff6ff, #eff6ff); border: 1px solid var(--c-bfdbfe, #bfdbfe); white-space: nowrap; }
  .now:empty { display: none; }
  .head .btn { width: auto; margin: 0; padding: 8px 14px; font-size: .8rem; }

  /* Scroll aagura list (idhu mattum dhaan scroll) */
  .list { flex: 1; min-height: 0; overflow-y: auto; overflow-x: hidden; margin-right: -8px; padding-right: 8px; scroll-behavior: smooth; }
  .list::-webkit-scrollbar, aside::-webkit-scrollbar { width: 8px; }
  .list::-webkit-scrollbar-thumb, aside::-webkit-scrollbar-thumb { background: var(--c-cfd5e3, #cfd5e3); border-radius: 99px; }
  .list::-webkit-scrollbar-thumb:hover { background: #aab3c8; }
  .list::-webkit-scrollbar-track, aside::-webkit-scrollbar-track { background: transparent; }

  /* Table columns: # | PNR | Last Name | Sector | (Phone / Email) | Status */
  .qhead, .qrow { display: grid; grid-template-columns: 36px 104px minmax(110px, .8fr) 118px minmax(0, 1.7fr); align-items: center; gap: 0 14px; }
  body[data-kind="checkin"] .qhead, body[data-kind="checkin"] .qrow {
    grid-template-columns: 36px 104px minmax(100px, .7fr) 118px minmax(150px, 1fr) minmax(0, 1.5fr); }
  .pax { min-width: 0; overflow-wrap: anywhere; }
  .qhead {
    flex: none; padding: 10px 16px; border-radius: 10px; margin-bottom: 8px; background: var(--soft);
    border: 1px solid var(--line); border-left-width: 4px; font-size: .7rem; color: var(--muted); font-weight: 800; text-transform: uppercase; letter-spacing: .07em;
  }
  .qrow {
    padding: 12px 16px; margin-bottom: 8px; border-radius: 12px; background: var(--card, #fff); border: 1px solid var(--line);
    border-left: 4px solid var(--line-strong); font-size: .9rem; font-weight: 600; color: var(--text-2);
    transition: background .2s, box-shadow .2s; animation: in .3s ease both;
  }
  .qrow:hover { background: var(--c-fafbff, #fafbff); box-shadow: 0 4px 14px rgba(15, 23, 42, .06); }
  .qrow .idx { color: var(--faint); }
  /* Saved files: row keezha full width */
  .flist { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 8px;
    margin-top: 12px; padding-top: 12px; border-top: 1px dashed var(--line); }
  .file { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 7px 8px 7px 10px; border-radius: 10px;
    background: var(--soft); border: 1px solid var(--line); }
  .file .fi { width: 30px; height: 28px; border-radius: 8px; display: grid; place-items: center; flex: none;
    background: var(--err-soft); color: var(--err); font-size: .58rem; font-weight: 800; letter-spacing: .03em; }
  .fname { flex: 1; min-width: 0; font-size: .8rem; font-weight: 700; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .file .act { margin-left: 0; padding: 6px 11px; }
  .secbadge { display: inline-flex; align-items: center; gap: 5px; padding: 4px 9px; border-radius: 8px; white-space: nowrap;
    font-family: "JetBrains Mono", ui-monospace, Consolas, monospace; font-size: .78rem; font-weight: 700; letter-spacing: .04em;
    color: var(--accent); background: var(--accent-soft); border: 1px solid var(--c-dcdfff, #dcdfff); }
  .secbadge i { font-style: normal; color: var(--c-a5abf5, #a5abf5); }
  .secany { font-size: .78rem; font-weight: 600; color: var(--faint); }
  .ccell { min-width: 0; display: flex; flex-direction: column; gap: 2px; font-size: .8rem; font-weight: 600; color: var(--text-2); }
  .ccell span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ccell .miss { color: var(--err); }
  .stline { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .tries { font-size: .7rem; font-weight: 700; color: var(--warn); background: var(--warn-soft); border: 1px solid var(--warn-line);
    padding: 2px 8px; border-radius: 99px; white-space: nowrap; }
  .qrow.s-done { border-left-color: #10b981; }
  .qrow.s-running, .qrow.s-downloading { border-left-color: #3b82f6; }
  .qrow.s-manual, .qrow.s-not_available { border-left-color: #f59e0b; }
  .qrow.s-error { border-left-color: #f43f5e; }
  .qrow.s-closed { border-left-color: var(--c-64748b, #64748b); }
  .jlist { grid-column: 1 / -1; display: flex; flex-direction: column; gap: 6px; margin-top: 10px; }
  .journey { border: 1px solid var(--line); border-radius: 10px; padding: 9px 12px; background: var(--soft); }
  .jhead { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .sector { font-family: "JetBrains Mono", ui-monospace, Consolas, monospace; font-weight: 700; color: var(--text); letter-spacing: .04em; }
  .sector i { font-style: normal; color: var(--faint); margin: 0 6px; }
  .jmeta { font-size: .78rem; color: var(--muted); font-weight: 600; flex: 1; min-width: 0; }
  .jsub { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-top: 5px; font-size: .76rem; color: var(--muted); font-weight: 500; }
  .jsub b { color: var(--text-2); font-weight: 700; }
  .qrow.active { background: var(--info-soft); border-color: var(--info-line); border-left-color: #3b82f6; box-shadow: 0 6px 18px rgba(37, 99, 235, .1); }
  @keyframes in { from { opacity: 0; transform: translateY(4px); } }
  .mono { font-family: "JetBrains Mono", ui-monospace, Consolas, monospace; font-weight: 700; letter-spacing: .07em; color: var(--text); }
  .msg { display: block; color: var(--muted); font-size: .76rem; font-weight: 500; margin-top: 5px; line-height: 1.45; overflow-wrap: anywhere; }
  .auto { display: inline-flex; align-items: flex-start; gap: 6px; margin-top: 6px; padding: 5px 9px; border-radius: 8px;
          font-size: .74rem; font-weight: 700; line-height: 1.4; color: #4338ca; background: var(--c-eef0ff, #eef0ff); border: 1px solid var(--c-dcdfff, #dcdfff); }
  .auto svg { width: 13px; height: 13px; flex: none; margin-top: 2px; }

  .pill { display: inline-flex; align-items: center; gap: 7px; padding: 4px 11px; border-radius: 99px; font-size: .74rem; font-weight: 700; white-space: nowrap; border: 1px solid;
    max-width: 100%; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .pill::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; flex: none; }
  .st { min-width: 0; }
  .stline { min-width: 0; }
  .pill.queued { color: var(--c-64748b, #64748b); background: var(--c-f1f5f9, #f1f5f9); border-color: var(--c-e2e8f0, #e2e8f0); }
  .pill.running, .pill.downloading { color: var(--info); background: var(--info-soft); border-color: var(--info-line); }
  .pill.running::before, .pill.downloading::before { animation: pulse 1s ease-in-out infinite; }
  .pill.manual, .pill.not_available { color: var(--c-b45309, #b45309); background: var(--warn-soft); border-color: var(--warn-line); }
  .pill.done { color: var(--c-047857, #047857); background: var(--ok-soft); border-color: var(--ok-line); }
  .pill.closed { color: var(--c-475569, #475569); background: var(--c-f1f5f9, #f1f5f9); border-color: var(--c-cbd5e1, #cbd5e1); }
  .pill.error { color: var(--c-be123c, #be123c); background: var(--err-soft); border-color: var(--err-line); }
  .pill.stopped { color: var(--c-475569, #475569); background: var(--c-f1f5f9, #f1f5f9); border-color: var(--c-cbd5e1, #cbd5e1); }
  .qrow.s-stopped { border-left-color: #94a3b8; }
  .rbtn.stop { color: var(--c-be123c, #be123c); border-color: var(--err-line); background: var(--err-soft); }
  .rbtn.stop svg { width: 11px; height: 11px; }
  .btn.stop-all { color: var(--c-be123c, #be123c); border-color: var(--err-line); }
  .btn.stop-all[hidden], .btn.retry-all[hidden] { display: none !important; }
  .legbox { grid-column: 1 / -1; display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
  .leg { display: grid; grid-template-columns: 120px minmax(0, 1fr); align-items: center; gap: 10px; padding: 8px 10px; border-radius: 11px;
         border: 1px solid var(--line); background: var(--card, #fff); border-left: 4px solid var(--line-strong); }
  .leg.ok { border-left-color: #10b981; } .leg.na { border-left-color: #f43f5e; background: var(--err-soft); }
  .leg.err { border-left-color: #f59e0b; }
  .legsec { font-family: var(--mono, monospace); font-weight: 800; font-size: .82rem; color: var(--text); letter-spacing: .04em; }
  .legfiles { display: flex; flex-wrap: wrap; gap: 6px; }
  .legmsg { display: inline-flex; align-items: center; gap: 7px; font-size: .82rem; font-weight: 700; color: var(--c-be123c, #be123c); }
  .legmsg svg { width: 16px; height: 16px; flex: none; }
  @media (max-width: 640px) { .leg { grid-template-columns: 1fr; gap: 6px; } }
  .qsearch { display: flex; align-items: center; gap: 8px; margin: 10px 0 12px; max-width: 520px; }
  .qs-box { flex: 1; display: flex; align-items: center; gap: 8px; padding: 0 6px 0 12px; height: 40px; border-radius: 12px;
            background: var(--card, #fff); border: 1px solid var(--line-strong, var(--line2, #d3d8e6)); transition: .15s; min-width: 0; }
  .qs-box:focus-within { border-color: var(--accent, var(--pri, #4f46e5)); box-shadow: 0 0 0 3px rgba(79, 70, 229, .12); }
  .qs-box svg { width: 16px; height: 16px; flex: none; color: var(--muted, var(--mute, #64748b)); }
  .qs-box input { flex: 1; min-width: 0; border: 0 !important; outline: 0; background: transparent !important; box-shadow: none !important;
                  padding: 0 !important; margin: 0; height: 100%; font: 600 .88rem var(--font, "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif); color: var(--text, var(--ink, #0f172a)); }
  .qs-box input::-webkit-search-cancel-button { display: none; }
  .qs-x { border: 0; background: var(--soft, #f8f9fd); color: var(--muted, var(--mute, #64748b)); width: 26px; height: 26px; border-radius: 8px;
          font-size: 1.1rem; line-height: 1; cursor: pointer; padding: 0; margin: 0; box-shadow: none; }
  .qs-x:hover { color: var(--text, var(--ink, #0f172a)); transform: none; }
  .qs-btn { height: 40px; padding: 0 18px !important; margin: 0 !important; border: 0; border-radius: 12px; cursor: pointer; font: 700 .86rem var(--font, "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif);
            color: #fff; background: var(--grad); box-shadow: 0 4px 12px rgba(79, 70, 229, .25); }
  .qs-btn:disabled { background: var(--soft, #eef0f6) !important; color: var(--faint, #94a3b8) !important; box-shadow: none !important;
                     cursor: not-allowed; transform: none !important; border: 1px solid var(--line, #e5e8f1); }
  .qs-note { font-size: .8rem; color: var(--muted, var(--mute, #64748b)); margin: -4px 0 10px; }
  .qs-note b { color: var(--text, var(--ink, #0f172a)); }
  @media (max-width: 640px) { .qsearch { max-width: none; } .qs-box input { font-size: 16px; } }
  .steps-live { grid-column: 1 / -1; display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin: 8px 0 0; padding: 8px 10px;
                 border-radius: 10px; background: var(--card, #fff); border: 1px dashed var(--line-strong); }
  .steps-live .sl { display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px 3px 4px; border-radius: 999px; font-size: .7rem;
                    font-weight: 700; color: var(--muted); background: var(--soft); border: 1px solid var(--line); white-space: nowrap; }
  .steps-live .sl b { width: 16px; height: 16px; border-radius: 50%; display: grid; place-items: center; font-size: .62rem;
                      background: var(--card, #fff); border: 1px solid var(--line-strong); }
  .steps-live .sl.done { color: var(--ok); background: var(--ok-soft); border-color: var(--ok-line); padding-left: 8px; }
  .steps-live .sl.now { color: #fff; background: var(--grad); background-origin: border-box; border-color: transparent; box-shadow: 0 3px 10px rgba(79, 70, 229, .3);
                        animation: sl-pulse 1.4s ease-in-out infinite; }
  .steps-live .sl.now b { background: rgba(255, 255, 255, .25); border-color: transparent; color: #fff; }
  .steps-live .sl-sep { width: 8px; height: 2px; border-radius: 2px; background: var(--line-strong); }
  @keyframes sl-pulse { 0%, 100% { box-shadow: 0 3px 10px rgba(79, 70, 229, .3); } 50% { box-shadow: 0 3px 16px rgba(79, 70, 229, .55); } }
  @keyframes pulse { 50% { opacity: .25; transform: scale(.6); } }

  .act { display: inline-flex; align-items: center; gap: 6px; padding: 7px 13px; border-radius: 9px; font-size: .78rem; font-weight: 700;
    color: var(--text-2); text-decoration: none; border: 1px solid var(--line-strong); margin-left: 6px; transition: .2s; background: var(--card, #fff); }
  .act:hover { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .act.primary { color: #fff; border-color: transparent; background: #10b981; box-shadow: 0 4px 12px rgba(16, 185, 129, .3); }
  .act.primary:hover { background: var(--c-059669, #059669); color: #fff; }

  .empty { flex: 1; display: none; flex-direction: column; align-items: center; justify-content: center; text-align: center; color: var(--muted); gap: 6px; padding: 24px; }
  .empty .big { width: 72px; height: 72px; border-radius: 20px; display: grid; place-items: center; background: var(--accent-soft); margin-bottom: 10px; }
  .empty .big svg { width: 34px; height: 34px; color: var(--accent); transform: rotate(45deg); }
  .empty b { color: var(--text); font-size: 1.05rem; }

  /* Chinna screen-la normal page scroll */
  @media (max-width: 1250px) {
    body[data-kind="checkin"] .qhead, body[data-kind="checkin"] .qrow {
      grid-template-columns: 30px 96px minmax(90px, .7fr) 108px minmax(130px, 1fr) minmax(0, 1.4fr); gap: 0 10px; }
  }
  @media (max-width: 900px) {
    body { overflow: auto; }
    .app { height: auto; min-height: 100vh; padding: 16px; }
    .grid { grid-template-columns: minmax(0, 1fr); }
    aside { overflow: visible; }
    main.card { height: 80vh; }
  }
  @media (max-width: 600px) {
    .stats { grid-template-columns: repeat(2, 1fr); }
    .card { padding: 16px; }
    .qhead { display: none; }
    .qrow, body[data-kind="checkin"] .qrow { grid-template-columns: 28px 1fr 1fr; gap: 8px; }
    .qrow > .st, .qrow > .ccell, .qrow > .sec { grid-column: 2 / -1; }
    .flist { grid-template-columns: minmax(0, 1fr); }
  }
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
header .drive { font-size: .82rem; font-weight: 600; padding: 8px 14px; line-height: 1.3; border-radius: 999px; }
@media (max-width: 600px) { header h1 { font-size: 1.1rem; } }
/* ===== Responsive: phone (360-600) / tablet (601-1180) / laptop / big PC ===== */
.app { width: 100%; max-width: 1720px; margin: 0 auto; }
header > *, .head > *, .grid > *, .hacts > * { min-width: 0; }
@media (min-width: 1600px) { .grid { grid-template-columns: 400px minmax(0, 1fr); } }
@media (min-width: 901px) and (max-width: 1180px) { .grid { grid-template-columns: 320px minmax(0, 1fr); } }
@media (max-width: 1100px) { .framed header > .tabs { display: none; } }
/* Queue rows -> cards (tablet + phone): PNR + name on top, contact / status below */
@media (max-width: 1180px) {
  .qhead { display: none !important; }
  .qrow, body[data-kind="checkin"] .qrow {
    grid-template-columns: 28px 96px minmax(0, 1fr) auto; gap: 8px 12px; align-items: center;
    grid-template-areas: "idx pnr pax sec" "idx ci ci ci" "idx st st st"; }
  body:not([data-kind="checkin"]) .qrow { grid-template-areas: "idx pnr pax sec" "idx st st st"; }
  .qrow > .idx { grid-area: idx; align-self: start; }
  .qrow > .mono { grid-area: pnr; }
  .qrow > .pax { grid-area: pax; color: var(--text); font-weight: 700; }
  .qrow > .sec { grid-area: sec; justify-self: end; }
  .qrow > .ccell { grid-area: ci; flex-direction: row; flex-wrap: wrap; gap: 2px 16px; }
  .qrow > .ccell span { max-width: 100%; }
  .qrow > .st { grid-area: st; }
  .qrow > .flist, .qrow > .jlist { grid-column: 1 / -1; }
  .flist { grid-template-columns: repeat(auto-fill, minmax(min(100%, 360px), 1fr)); }
}
@media (max-width: 900px) {
  main.card { height: auto; }
  .list { flex: none; max-height: 75vh; }
  .head .btn, .pickbtn { min-height: 40px; }
}
@media (max-width: 600px) {
  .app { padding: 10px; gap: 10px; }
  .grid, aside { gap: 10px; }
  header { padding: 12px 14px; min-height: 0; gap: 10px; }
  header .brand { width: 100%; }
  header .logo { width: 40px; height: 40px; border-radius: 12px; }
  header .logo svg, .logo svg.ico { width: 21px; height: 21px; }
  header h1 { white-space: normal; font-size: 1.15rem; }
  header .tabs { width: 100%; }
  header .tabs a { flex: 1 1 0; min-width: 0; justify-content: center; text-align: center; white-space: normal; line-height: 1.2;
                   padding: 8px 6px; min-height: 40px; font-size: .8rem; }
  .hright { width: 100%; margin-left: 0; }
  .hright .drive { width: 100%; }
  .modes a { padding: 9px 8px; min-height: 40px; }
  .card { padding: 14px; }
  .card p.sub { margin-bottom: 12px; }
  .drop { padding: 18px 12px; }
  main.card { padding: 14px 12px 10px; }
  .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .stat { padding: 10px; gap: 10px; }
  .stat .si { width: 34px; height: 34px; border-radius: 10px; }
  .stat .si svg { width: 18px; height: 18px; }
  .stat .n { font-size: 1.35rem; }
  .stat .l { font-size: .64rem; letter-spacing: .04em; }
  .progress-wrap { margin: 12px 0; }
  .head { gap: 8px; }
  .head h2 { white-space: normal; flex-wrap: wrap; flex: 1 1 auto; }
  .fnote { flex-wrap: wrap; }
  .hacts { width: 100%; justify-content: stretch; }
  .hacts > * { flex: 1 1 auto; justify-content: center; }
  .pickbtn { white-space: normal; text-align: center; }
  .list { margin-right: 0; padding-right: 0; }
  .qrow, body[data-kind="checkin"] .qrow {
    grid-template-columns: 20px minmax(0, 1fr) auto; gap: 6px 10px; padding: 12px;
    grid-template-areas: "idx pnr sec" "idx pax pax" "idx ci ci" "idx st st"; }
  body:not([data-kind="checkin"]) .qrow { grid-template-areas: "idx pnr sec" "idx pax pax" "idx st st"; }
  .qrow > .idx { padding-top: 3px; font-size: .8rem; }
  .qrow > .ccell { flex-direction: column; }
  .qrow > .st { padding-top: 6px; border-top: 1px dashed var(--line); }
  .pill { white-space: normal; line-height: 1.35; }
  .rbtn { margin-left: 0; padding: 7px 14px; min-height: 34px; }
  .flist { grid-template-columns: minmax(0, 1fr); margin-top: 10px; padding-top: 10px; }
  .file .act { padding: 8px 12px; }
  .fname { white-space: normal; overflow-wrap: anywhere; line-height: 1.3; }
  .probs li { flex-wrap: wrap; gap: 2px 8px; }
  /* Verify popup: screen-kulla fit, ulla scroll */
  .rm-back { padding: 10px; }
  .rm { border-radius: 18px; max-height: calc(100vh - 20px); max-height: calc(100dvh - 20px); }
  .rm-head { padding: 14px 14px 12px 16px; gap: 10px; align-items: flex-start; }
  .rm-head .hi { width: 38px; height: 38px; border-radius: 11px; }
  .rm-head .hi svg { width: 19px; height: 19px; }
  .rm-head h3 { font-size: 1.02rem; }
  .rm-head p { font-size: .8rem; }
  .rm-body { padding: 14px 14px 16px; }
  .rm-opt { padding: 12px 40px 12px 12px; gap: 12px; border-radius: 14px; }
  .rm-opt::after { right: 14px; }
  .rm-opt .ri { width: 40px; height: 40px; border-radius: 12px; }
  .rm-opt b { font-size: .95rem; }
  .rm-opt small { font-size: .78rem; }
  .rt-title { margin: 16px 0 10px; }
  .rt-step { padding: 12px 14px 8px; }
  .rt-step .si { width: 34px; height: 34px; }
  .rt-fields { grid-template-columns: minmax(0, 1fr); gap: 10px; padding: 0 14px 14px; }
  .rt-f label { white-space: normal; overflow: visible; }
  .ig { display: flex; width: 100%; height: 44px; }
  .ig input { flex: 1 1 auto; min-width: 0; width: auto; }
  .ig select, .ig .unit { flex: none; min-width: 104px; font-size: .86rem; }
  .rm-foot { padding: 12px 14px; gap: 10px; }
  .rm-foot .btn, .rm-foot #rmGo { flex: 1 1 0; padding: 12px 14px; }
}

  /* ===== Compact queue: # | PNR | Last Name | Sector | Status | ⌄  (⌄ click -> full details keezha) ===== */
  .qtoggle { width: 30px; height: 30px; border-radius: 9px; border: 1px solid var(--line); background: var(--card, #fff); color: var(--muted);
             display: grid; place-items: center; cursor: pointer; padding: 0; justify-self: end; transition: .15s ease; }
  .qtoggle svg { width: 16px; height: 16px; transition: transform .2s ease; }
  .qtoggle:hover { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .qrow.open .qtoggle { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .qrow.open .qtoggle svg { transform: rotate(180deg); }
  .qrow { cursor: pointer; }
  .qrow .qdet { display: none; grid-column: 1 / -1; cursor: default; text-align: left !important; }
  .qrow.open .qdet { display: block; margin-top: 12px; padding-top: 12px; border-top: 1px dashed var(--line); animation: in .2s ease both; }
  .qdet .qinfo { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 22px; font-size: .84rem; }
  .qdet .qinfo .ccell { display: flex; flex-direction: row; flex-wrap: wrap; gap: 4px 22px; align-items: center; text-align: left; }
  .qdet .qnotes { display: flex; flex-direction: column; gap: 4px; margin-top: 6px; }
  .qdet .qnotes:empty, .qdet .qinfo:empty { display: none; }
  .qdet .flist, .qdet .jlist { margin-top: 10px; }
  .qdet .flist { padding-top: 0; border-top: 0; }
  .qhead > .qh-x { width: 30px; }
  @media (min-width: 1181px) {
    .qhead, .qrow, body[data-kind="checkin"] .qhead, body[data-kind="checkin"] .qrow {
      grid-template-columns: 40px 120px minmax(120px, 1fr) 140px minmax(0, 1.4fr) 34px; }
  }
  @media (min-width: 601px) and (max-width: 1180px) {
    .qrow, body[data-kind="checkin"] .qrow, body:not([data-kind="checkin"]) .qrow {
      grid-template-columns: 28px 96px minmax(0, 1fr) auto 30px;
      grid-template-areas: "idx pnr pax sec tg" "idx st st st st" "det det det det det"; }
  }
  @media (max-width: 600px) {
    .qrow, body[data-kind="checkin"] .qrow, body:not([data-kind="checkin"]) .qrow {
      grid-template-columns: 20px minmax(0, 1fr) auto 30px;
      grid-template-areas: "idx pnr sec tg" "idx pax pax pax" "idx st st st" "det det det det"; }
  }
  @media (max-width: 1180px) {
    .qrow > .qtoggle { grid-area: tg; }
    .qrow > .qdet { grid-area: det; }
  }

  /* Failed / Stopped pill click -> reason popup */
  button.pill.why { cursor: pointer; font-family: inherit; line-height: inherit; }
  button.pill.why .wi { width: 13px; height: 13px; flex: none; opacity: .85; }
  button.pill.why:hover { filter: brightness(.96); box-shadow: 0 0 0 3px rgba(225, 29, 72, .12); }
  .whypop { position: fixed; z-index: 400; padding: 12px 14px 14px; border-radius: 14px; background: var(--card, #fff);
            border: 1px solid var(--line, #e5e8f1); box-shadow: 0 18px 44px rgba(15, 23, 42, .2); text-align: left;
            animation: in .15s ease both; }
  .whypop[hidden] { display: none; }
  .whypop .wh { display: flex; align-items: center; gap: 8px; }
  .whypop .wh b { font-size: .8rem; color: var(--text, #0f172a); min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .whypop .wx { margin-left: auto; width: 26px; height: 26px; border-radius: 8px; border: 1px solid var(--line, #e5e8f1); background: none;
                cursor: pointer; font-size: 1.1rem; line-height: 1; color: var(--muted, #64748b); flex: none; }
  .whypop .wx:hover { color: var(--err, #e11d48); border-color: var(--err, #e11d48); }
  .whypop .wt { margin-top: 10px; font-size: .66rem; font-weight: 800; letter-spacing: .08em; text-transform: uppercase; color: var(--muted, #64748b); }
  .whypop p, .whypop ol { margin: 4px 0 0; font-size: .82rem; line-height: 1.5; color: var(--text-2, #334155); word-break: break-word; }
  .whypop ol { padding-left: 18px; }
  .whypop li + li { margin-top: 4px; }
  /* Nationality: page style dropdown (search + list) */
  .natbox { position: relative; }
  .natbox input { padding-right: 30px !important; }
  .natbox .nat-chev { position: absolute; right: 10px; top: 50%; width: 14px; height: 14px; margin-top: -7px; color: var(--faint);
    pointer-events: none; transition: transform .18s ease, color .18s ease; }
  .natbox.open .nat-chev { transform: rotate(180deg); color: var(--accent); }
  .natpop { position: fixed; z-index: 9999; display: none; overflow-y: auto; padding: 6px; background: var(--card);
    border: 1px solid var(--line); border-radius: 14px; box-shadow: 0 2px 6px rgba(15,23,42,.06), 0 18px 40px rgba(15,23,42,.16);
    scrollbar-width: thin; scrollbar-color: var(--line-strong) transparent; }
  .natpop.open { display: block; animation: natIn .14s ease-out; }
  @keyframes natIn { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: none; } }
  .natpop .nat-head { padding: 6px 10px 6px; font-size: .68rem; font-weight: 800; letter-spacing: .06em; text-transform: uppercase; color: var(--faint); }
  .natpop .nat-opt { display: flex; align-items: center; gap: 10px; padding: 7px 10px; border-radius: 10px; cursor: pointer;
    font-size: .86rem; font-weight: 600; color: var(--text); }
  .natpop .nat-opt .nat-ic { flex: none; width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center;
    background: var(--soft); border: 1px solid var(--line); font-size: .62rem; font-weight: 800; font-style: normal; color: var(--muted); letter-spacing: .02em; }
  .natpop .nat-opt span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .natpop .nat-opt b { color: var(--accent); font-weight: 800; }
  .natpop .nat-opt span small { display: block; margin-top: 1px; font-size: .72rem; font-weight: 600; color: var(--muted); }
  .natpop .nat-opt span small b { color: var(--accent); }
  .natpop .nat-opt.sel span small { color: var(--accent); opacity: .8; }
  .natpop .nat-opt em { font-style: normal; font-size: .64rem; font-weight: 800; padding: 2px 7px; border-radius: 999px;
    background: var(--accent-soft); color: var(--accent); }
  .natpop .nat-opt .nat-ok { flex: none; width: 15px; height: 15px; color: var(--accent); visibility: hidden; }
  .natpop .nat-opt.hi { background: var(--accent-soft); }
  .natpop .nat-opt.sel { color: var(--accent); }
  .natpop .nat-opt.sel .nat-ic { background: var(--grad); border-color: transparent; color: #fff; }
  .natpop .nat-opt.sel .nat-ok { visibility: visible; }
  .natpop .nat-sep { height: 1px; background: var(--line); margin: 5px 6px; }
  .natpop .nat-empty { padding: 14px 12px; font-size: .8rem; font-weight: 600; color: var(--muted); line-height: 1.45; }
</style>
</head>
<body data-kind="{{KIND}}">
<div class="app">
  <header>
    <div class="brand">
      <div>
        <h1>{{HEADING}}</h1>
      </div>
    </div>
    <nav class="tabs">
      <a href="/web-checkin" class="{{CI_ACTIVE}}">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>
        Web Checkin</a>
      <a href="/boarding-pass" class="{{BP_ACTIVE}}">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>
        Boarding Pass Download</a>
    </nav>
    <div class="hright">
      <form class="qsearch" id="qSearch" autocomplete="off" role="search"><span class="qs-box"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><input type="search" placeholder="Search by PNR or name" aria-label="Search by PNR or name"><button type="button" class="qs-x" title="Clear" aria-label="Clear" hidden>&times;</button></span><button type="submit" class="qs-btn" disabled>Search</button></form>
      <div class="drive {{DRIVE_CLASS}}" title="{{SAVE_DIR}}">
        <span class="dot"></span>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
        <span>Saving to</span> <b id="saveDir">{{SAVE_DIR_SHORT}}</b>
      </div>
    </div>
  </header>

  <div class="grid">
    <aside id="aside" data-mode="bulk">
      <!-- Bulk Upload / Single Upload (rendu page-layum) -->
      <nav class="tabs modes">
        <a href="#" data-mode="bulk" class="on">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13l4 4M12 13l-4 4"/></svg>
          Bulk Upload</a>
        <a href="#" data-mode="single">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>
          Single Upload</a>
      </nav>
      <section class="card" id="bulkCard">
        <h2><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"><path d="M12 19V5m0 0-6 6m6-6 6 6"/></svg></span>Upload Excel</h2>

        <form id="uploadForm">
          <label class="drop" id="drop">
            <input type="file" id="file" name="file" accept=".xlsx,.xlsm">
            <div class="ico">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13l4 4M12 13l-4 4"/></svg>
            </div>
            <strong>Drop your Excel file here</strong>
            <span>or click to browse · .xlsx</span>
          </label>
          <div class="picked" id="picked"></div>
          <button class="btn" id="startBtn" type="submit" disabled>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
            {{START_LABEL}}
          </button>
          <div class="toast" id="upToast"></div>
          <div class="probs" id="upProbs"></div>
        </form>
        <a class="link" href="/sample.xlsx?kind={{KIND}}">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>
          Download sample Excel
        </a>
      </section>

      <section class="card" id="singleCard">
        <h2><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg></span>{{SINGLE_TITLE}}</h2>

        <form id="singleForm" autocomplete="off">
          <div class="row2">
            <div class="field"><label for="pnr">PNR</label><input type="text" id="pnr" maxlength="6" placeholder="ABC123"></div>
            <div class="field"><label for="last">Last Name</label><input type="text" id="last" placeholder="SHARMA"></div>
          </div>
          <div class="contact">
            <div class="field"><label for="sector">Sector</label><input type="text" id="sector" maxlength="12" placeholder="BLR-HYD"></div>
          </div>
          <!-- Phone Number rendu page-layum mandatory: 10 digit pottaa mattum dhaan button enable aagum -->
          <div class="row2 natrow">
            <div class="field ci-only"><label for="nationality">Nationality <span class="opt">(optional)</span></label><div class="natbox"><input type="text" id="nationality" maxlength="60" placeholder="India" autocomplete="off" spellcheck="false" role="combobox" aria-controls="natPop"><svg class="nat-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg><div class="natpop" id="natPop" role="listbox" data-list='["India", "Afghanistan", "Albania", "Algeria", "Andorra", "Angola", "Antigua and Barbuda", "Argentina", "Armenia", "Australia", "Austria", "Azerbaijan", "Bahamas", "Bahrain", "Bangladesh", "Barbados", "Belarus", "Belgium", "Belize", "Benin", "Bhutan", "Bolivia", "Bosnia and Herzegovina", "Botswana", "Brazil", "Brunei", "Bulgaria", "Burkina Faso", "Burundi", "Cambodia", "Cameroon", "Canada", "Cape Verde", "Central African Republic", "Chad", "Chile", "China", "Colombia", "Comoros", "Congo", "Costa Rica", "Croatia", "Cuba", "Cyprus", "Czech Republic", "Democratic Republic of the Congo", "Denmark", "Djibouti", "Dominica", "Dominican Republic", "East Timor", "Ecuador", "Egypt", "El Salvador", "Equatorial Guinea", "Eritrea", "Estonia", "Eswatini", "Ethiopia", "Fiji", "Finland", "France", "Gabon", "Gambia", "Georgia", "Germany", "Ghana", "Greece", "Grenada", "Guatemala", "Guinea", "Guinea-Bissau", "Guyana", "Haiti", "Honduras", "Hong Kong", "Hungary", "Iceland", "Indonesia", "Iran", "Iraq", "Ireland", "Israel", "Italy", "Ivory Coast", "Jamaica", "Japan", "Jordan", "Kazakhstan", "Kenya", "Kiribati", "Kosovo", "Kuwait", "Kyrgyzstan", "Laos", "Latvia", "Lebanon", "Lesotho", "Liberia", "Libya", "Liechtenstein", "Lithuania", "Luxembourg", "Macau", "Madagascar", "Malawi", "Malaysia", "Maldives", "Mali", "Malta", "Marshall Islands", "Mauritania", "Mauritius", "Mexico", "Micronesia", "Moldova", "Monaco", "Mongolia", "Montenegro", "Morocco", "Mozambique", "Myanmar", "Namibia", "Nauru", "Nepal", "Netherlands", "New Zealand", "Nicaragua", "Niger", "Nigeria", "North Korea", "North Macedonia", "Norway", "Oman", "Pakistan", "Palau", "Palestine", "Panama", "Papua New Guinea", "Paraguay", "Peru", "Philippines", "Poland", "Portugal", "Qatar", "Romania", "Russia", "Rwanda", "Saint Kitts and Nevis", "Saint Lucia", "Saint Vincent and the Grenadines", "Samoa", "San Marino", "Sao Tome and Principe", "Saudi Arabia", "Senegal", "Serbia", "Seychelles", "Sierra Leone", "Singapore", "Slovakia", "Slovenia", "Solomon Islands", "Somalia", "South Africa", "South Korea", "South Sudan", "Spain", "Sri Lanka", "Sudan", "Suriname", "Sweden", "Switzerland", "Syria", "Taiwan", "Tajikistan", "Tanzania", "Thailand", "Togo", "Tonga", "Trinidad and Tobago", "Tunisia", "Turkey", "Turkmenistan", "Tuvalu", "Uganda", "Ukraine", "United Arab Emirates", "United Kingdom", "United States", "Uruguay", "Uzbekistan", "Vanuatu", "Vatican City", "Venezuela", "Vietnam", "Yemen", "Zambia", "Zimbabwe"]' data-demo='{"India": "Indian", "Afghanistan": "Afghan", "Albania": "Albanian", "Algeria": "Algerian", "Andorra": "Andorran", "Angola": "Angolan", "Antigua and Barbuda": "Antiguan", "Argentina": "Argentine", "Armenia": "Armenian", "Australia": "Australian", "Austria": "Austrian", "Azerbaijan": "Azerbaijani", "Bahamas": "Bahamian", "Bahrain": "Bahraini", "Bangladesh": "Bangladeshi", "Barbados": "Barbadian", "Belarus": "Belarusian", "Belgium": "Belgian", "Belize": "Belizean", "Benin": "Beninese", "Bhutan": "Bhutanese", "Bolivia": "Bolivian", "Bosnia and Herzegovina": "Bosnian", "Botswana": "Motswana", "Brazil": "Brazilian", "Brunei": "Bruneian", "Bulgaria": "Bulgarian", "Burkina Faso": "Burkinabe", "Burundi": "Burundian", "Cambodia": "Cambodian", "Cameroon": "Cameroonian", "Canada": "Canadian", "Cape Verde": "Cape Verdean", "Central African Republic": "Central African", "Chad": "Chadian", "Chile": "Chilean", "China": "Chinese", "Colombia": "Colombian", "Comoros": "Comorian", "Congo": "Congolese", "Costa Rica": "Costa Rican", "Croatia": "Croatian", "Cuba": "Cuban", "Cyprus": "Cypriot", "Czech Republic": "Czech", "Democratic Republic of the Congo": "Congolese", "Denmark": "Danish", "Djibouti": "Djiboutian", "Dominica": "Dominican", "Dominican Republic": "Dominican", "East Timor": "Timorese", "Ecuador": "Ecuadorian", "Egypt": "Egyptian", "El Salvador": "Salvadoran", "Equatorial Guinea": "Equatorial Guinean", "Eritrea": "Eritrean", "Estonia": "Estonian", "Eswatini": "Swazi", "Ethiopia": "Ethiopian", "Fiji": "Fijian", "Finland": "Finnish", "France": "French", "Gabon": "Gabonese", "Gambia": "Gambian", "Georgia": "Georgian", "Germany": "German", "Ghana": "Ghanaian", "Greece": "Greek", "Grenada": "Grenadian", "Guatemala": "Guatemalan", "Guinea": "Guinean", "Guinea-Bissau": "Bissau-Guinean", "Guyana": "Guyanese", "Haiti": "Haitian", "Honduras": "Honduran", "Hong Kong": "Hongkonger", "Hungary": "Hungarian", "Iceland": "Icelandic", "Indonesia": "Indonesian", "Iran": "Iranian", "Iraq": "Iraqi", "Ireland": "Irish", "Israel": "Israeli", "Italy": "Italian", "Ivory Coast": "Ivorian", "Jamaica": "Jamaican", "Japan": "Japanese", "Jordan": "Jordanian", "Kazakhstan": "Kazakh", "Kenya": "Kenyan", "Kiribati": "I-Kiribati", "Kosovo": "Kosovar", "Kuwait": "Kuwaiti", "Kyrgyzstan": "Kyrgyz", "Laos": "Lao", "Latvia": "Latvian", "Lebanon": "Lebanese", "Lesotho": "Basotho", "Liberia": "Liberian", "Libya": "Libyan", "Liechtenstein": "Liechtensteiner", "Lithuania": "Lithuanian", "Luxembourg": "Luxembourgish", "Macau": "Macanese", "Madagascar": "Malagasy", "Malawi": "Malawian", "Malaysia": "Malaysian", "Maldives": "Maldivian", "Mali": "Malian", "Malta": "Maltese", "Marshall Islands": "Marshallese", "Mauritania": "Mauritanian", "Mauritius": "Mauritian", "Mexico": "Mexican", "Micronesia": "Micronesian", "Moldova": "Moldovan", "Monaco": "Monegasque", "Mongolia": "Mongolian", "Montenegro": "Montenegrin", "Morocco": "Moroccan", "Mozambique": "Mozambican", "Myanmar": "Burmese", "Namibia": "Namibian", "Nauru": "Nauruan", "Nepal": "Nepali", "Netherlands": "Dutch", "New Zealand": "New Zealander", "Nicaragua": "Nicaraguan", "Niger": "Nigerien", "Nigeria": "Nigerian", "North Korea": "North Korean", "North Macedonia": "Macedonian", "Norway": "Norwegian", "Oman": "Omani", "Pakistan": "Pakistani", "Palau": "Palauan", "Palestine": "Palestinian", "Panama": "Panamanian", "Papua New Guinea": "Papua New Guinean", "Paraguay": "Paraguayan", "Peru": "Peruvian", "Philippines": "Filipino", "Poland": "Polish", "Portugal": "Portuguese", "Qatar": "Qatari", "Romania": "Romanian", "Russia": "Russian", "Rwanda": "Rwandan", "Saint Kitts and Nevis": "Kittitian", "Saint Lucia": "Saint Lucian", "Saint Vincent and the Grenadines": "Vincentian", "Samoa": "Samoan", "San Marino": "Sammarinese", "Sao Tome and Principe": "Sao Tomean", "Saudi Arabia": "Saudi", "Senegal": "Senegalese", "Serbia": "Serbian", "Seychelles": "Seychellois", "Sierra Leone": "Sierra Leonean", "Singapore": "Singaporean", "Slovakia": "Slovak", "Slovenia": "Slovenian", "Solomon Islands": "Solomon Islander", "Somalia": "Somali", "South Africa": "South African", "South Korea": "South Korean", "South Sudan": "South Sudanese", "Spain": "Spanish", "Sri Lanka": "Sri Lankan", "Sudan": "Sudanese", "Suriname": "Surinamese", "Sweden": "Swedish", "Switzerland": "Swiss", "Syria": "Syrian", "Taiwan": "Taiwanese", "Tajikistan": "Tajik", "Tanzania": "Tanzanian", "Thailand": "Thai", "Togo": "Togolese", "Tonga": "Tongan", "Trinidad and Tobago": "Trinidadian", "Tunisia": "Tunisian", "Turkey": "Turkish", "Turkmenistan": "Turkmen", "Tuvalu": "Tuvaluan", "Uganda": "Ugandan", "Ukraine": "Ukrainian", "United Arab Emirates": "Emirati", "United Kingdom": "British", "United States": "American", "Uruguay": "Uruguayan", "Uzbekistan": "Uzbek", "Vanuatu": "Ni-Vanuatu", "Vatican City": "Vatican", "Venezuela": "Venezuelan", "Vietnam": "Vietnamese", "Yemen": "Yemeni", "Zambia": "Zambian", "Zimbabwe": "Zimbabwean"}'></div></div></div>
            <div class="field"><label for="phone">Phone Number <span class="req">*</span></label>
              <div class="phone"><span>+91</span><input type="tel" id="phone" maxlength="14" inputmode="numeric" placeholder="9876543210" required></div></div>
          </div>
          <div class="fhint natrow-hint" id="phoneHint"></div>
          <div class="ci-only contact">
            <div class="field"><label for="email">Email ID</label><input type="email" id="email" placeholder="name@example.com"></div>
          </div>
          <button class="btn" type="submit" id="singleBtn" disabled>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>
            {{START_LABEL}}</button>
          <div class="toast" id="sgToast"></div>
        </form>
      </section>
    </aside>

    <main class="card">
      <div class="stats">
        <div class="stat t on" data-f="all" role="button" tabindex="0" title="Show all bookings"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18"/></svg></div><div><div class="n" id="sTotal">0</div><div class="l">Total</div></div></div>
        <div class="stat ok" data-f="done" role="button" tabindex="0" title="Show only these"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="m5 12 5 5L20 7"/></svg></div><div><div class="n" id="sDone">0</div><div class="l">{{DONE_LABEL}}</div></div></div>
        <div class="stat warn" data-f="na" role="button" tabindex="0" title="Show only these"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></div><div><div class="n" id="sNa">0</div><div class="l">{{NA_LABEL}}</div></div></div>
        <div class="stat err" data-f="err" role="button" tabindex="0" title="Show only these"><div class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg></div><div><div class="n" id="sErr">0</div><div class="l">{{ERR_LABEL}}</div></div></div>
      </div>
      <div class="progress-wrap"><div class="progress"><i id="bar"></i></div><span class="pct" id="pct">0%</span></div>

      <div class="head">
        <h2>{{QUEUE_TITLE}} <span class="now" id="nowRunning"></span></h2>
        <span class="fnote" id="fnote"><span id="ftext"></span><button type="button" id="fclear">Show all</button></span>
        <div class="hacts">
          <!-- Folder-la irundhu Excel select -> Upload Excel box.
               Web Checkin: Incomplete Checkin; Boarding Pass: Success Checkin + Incomplete Download BP -->
          {{PICKS}}
          <button class="btn ghost retry-all" id="retryAllBtn" type="button" hidden>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>
            <span>Retry all failed</span></button>
          <button class="btn ghost stop-all" id="stopAllBtn" type="button" hidden>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>
            <span>Stop all</span></button>
          <button class="btn ghost xbtn" id="clearBtn" type="button" title="Clear finished files from this list — results stay in Records" aria-label="Clear finished files"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
        </div>
      </div>

      <div class="qs-note" id="qsNote" hidden></div>
      <div class="qhead" id="qhead"><span>#</span><span>PNR</span><span>Last Name</span><span>Sector</span><span>Status</span><span class="qh-x"></span></div>
      <div class="list" id="list"><div id="rows"></div></div>
      <div class="empty" id="empty">
        <div class="big"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg></div>
        <b>No bookings yet</b>
        <div>{{EMPTY_TEXT}}</div>
      </div>
    </main>
  </div>
</div>

<div class="rm-back" id="runModal" role="dialog" aria-modal="true" aria-labelledby="rmTitle">
  <div class="rm">
    <div class="rm-head">
      <div class="hi"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg></div>
      <div><h3 id="rmTitle">How do you want to run?</h3><p id="rmSubTxt">Choose one, then press Confirm.</p></div>
      <button type="button" class="rm-x" id="rmX" title="Close" aria-label="Close"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <div class="rm-body">
      <div class="rm-top"><div class="rm-file"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg><span id="rmCount"></span></div><button type="button" class="rm-vt" id="rmVt" title="See your company's automatic times"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg>View Timer</button></div>
      <div class="rm-tm" id="rmTm" hidden></div>
      <div id="rmStep1">
        <div class="rm-opts two">
          <button type="button" class="rm-opt m" data-mode="manual">
            <span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M8 5v14l11-7z"/></svg></span>
            <span><b id="rmManName">Manual</b><small id="rmManTxt">Run now, one time. Only this step — nothing runs after it.</small></span></button>
          <button type="button" class="rm-opt a" data-mode="auto">
            <span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg></span>
            <span><b id="rmAutoName">All Process</b><small id="rmAutoTxt">Run now and do every next step by itself at the set times.</small></span></button>
        </div>
      </div>
      <div class="rm-when" id="rmWhen" hidden>
        <div class="rt-title">When to start</div>
        <div class="rm-when-row">
          <div class="rm-seg" role="group" aria-label="When to start">
            <button type="button" data-when="now" class="on"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>Start now</button>
            <button type="button" data-when="at"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>Set date &amp; time</button>
          </div>
          <div class="rm-when-at" id="rmWhenAt" hidden>
            <div class="rt-f"><label for="rmDate">Date</label><div class="ig"><input type="date" id="rmDate"></div></div>
            <div class="rt-f"><label for="rmTime">Time</label><div class="ig"><input type="time" id="rmTime"></div></div>
          </div>
        </div>
        <div class="rm-when-note" id="rmWhenNote"></div>
      </div>
      <div id="rmStep2" hidden>
        <div class="rm-opts two">
          <button type="button" class="rm-opt d on" data-timing="default">
            <span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></span>
            <span><b>Default Time</b><small id="rmDefTxt">Use the times saved in Settings.</small></span></button>
          <button type="button" class="rm-opt d" data-timing="custom">
            <span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg></span>
            <span><b>Set Time</b><small id="rmSetTxt">Times set for your company by TeSePr.</small></span></button>
        </div>
        <div class="rt-title" id="rtTitle">These times will be used</div>
        <div class="rt ro" id="rmTimes"></div>
      </div>
      <div class="rm-err" id="rmErr"></div>
    </div>
    <div class="rm-foot">
      <button type="button" class="btn ghost" id="rmBack">Cancel</button>
      <span class="flow" id="rmFlow"></span>
      <button type="button" class="btn" id="rmGo" disabled>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>Confirm</button>
    </div>
  </div>
</div>

<script>
const $ = (id) => document.getElementById(id);
// Row ⌄ (illa row-la enga click pannaalum): full details open / close. Refresh aanaalum open-aave irukkum.
const QOPEN = new Set();
// Failed / Stopped / Closed / Not Available pill click -> enna kaaranam nu popup
const WHY_STATES = ["error", "closed", "stopped", "not_available"];
function whyText(r) {
  if (!WHY_STATES.includes(r.status) || okCheckin(r)) return "";
  const out = [];
  String(r.message || "").split(/\s+\|\s+/).map((x) => dedupeLead(x.trim())).filter(Boolean).forEach((x) => out.push(x));
  (r.legs || []).filter((l) => !(l.status === "saved" || l.status === "already"))
    .forEach((l) => out.push(`${String(l.sector || "").replace("-", " → ")}: ${l.message || "Boarding Pass Not Available"}`));
  if (!out.length && r.label && r.label !== LABEL[r.status]) out.push(r.label);
  return [...new Set(out)].join("\n");
}
let WHY_ROWS = {};
const whyPop = document.createElement("div");
whyPop.className = "whypop"; whyPop.hidden = true; whyPop.setAttribute("role", "dialog");
document.body.appendChild(whyPop);
function closeWhy() { whyPop.hidden = true; whyPop.dataset.id = ""; }
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-why]");
  if (!b) { if (!whyPop.hidden && !whyPop.contains(e.target)) closeWhy(); return; }
  const r = WHY_ROWS[b.dataset.why];
  if (!r || whyPop.dataset.id === r.id) return closeWhy();
  const lines = whyText(r).split("\n");
  whyPop.dataset.id = r.id;
  whyPop.className = "whypop " + r.status;
  whyPop.innerHTML = `<div class="wh"><span class="pill ${r.status}">${esc(r.label || LABEL[r.status] || r.status)}</span>
      <b>${esc(r.pnr)}${r.last_name ? " · " + esc(r.last_name) : ""}</b><button type="button" class="wx" aria-label="Close">&times;</button></div>
    <div class="wt">Reason</div>
    ${lines.length > 1 ? `<ol>${lines.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>` : `<p>${esc(lines[0])}</p>`}`;
  whyPop.querySelector(".wx").onclick = closeWhy;
  whyPop.hidden = false;
  const a = b.getBoundingClientRect(), w = Math.min(380, window.innerWidth - 24);
  whyPop.style.width = w + "px";
  whyPop.style.left = Math.max(12, Math.min(a.left + a.width / 2 - w / 2, window.innerWidth - w - 12)) + "px";
  const h = whyPop.offsetHeight, below = a.bottom + 8;
  whyPop.style.top = (below + h > window.innerHeight - 8 ? Math.max(8, a.top - h - 8) : below) + "px";
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeWhy(); });
window.addEventListener("scroll", closeWhy, true);
window.addEventListener("resize", closeWhy);
document.addEventListener("click", (e) => {
  const row = e.target.closest(".qrow");
  if (!row || e.target.closest(".qdet") || (e.target.closest("button, a, input, select, label") && !e.target.closest(".qtoggle"))) return;
  const id = row.id.slice(2), open = !QOPEN.has(id);
  if (open) QOPEN.add(id); else QOPEN.delete(id);
  row.classList.toggle("open", open);
  const t = row.querySelector(".qtoggle");
  if (t) { t.setAttribute("aria-expanded", open); t.title = open ? "Hide details" : "Show details"; }
});
const KIND = "{{KIND}}";
const LABEL = {{LABELS}};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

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
function toast(el, text, kind) {   // upload box-la message illa -> mela popup
  if (el) { el.className = "toast"; el.textContent = ""; }
  popup(text, kind);
}

// ---- Bulk Upload / Single Upload toggle (page-ku tani-ah nyabagam) ----
function setMode(mode) {
  $("aside").dataset.mode = mode;
  document.querySelectorAll(".modes a").forEach((a) => a.classList.toggle("on", a.dataset.mode === mode));
  try { localStorage.setItem(KIND + "Mode", mode); } catch (e) {}
}
document.querySelectorAll(".modes a").forEach((a) => a.addEventListener("click", (ev) => { ev.preventDefault(); setMode(a.dataset.mode); }));
{ let m = "bulk"; try { m = localStorage.getItem(KIND + "Mode") || "bulk"; } catch (e) {} setMode(m); }

// Web Checkin: Uploaded Excel folder-la save aana file
const savedText = (j) => j.saved_excel ? ` · Saved to Uploaded excel\\${j.saved_excel}`
  : j.saved_excel_error ? ` · Excel copy not saved: ${j.saved_excel_error}` : "";

// ---- Incomplete / Success folder buttons: folder-la file select -> Upload Excel box-la ----
document.querySelectorAll(".pickbtn").forEach((btn) => btn.addEventListener("click", async () => {
  btn.disabled = true;
  setMode("bulk");
  toast($("upToast"), `${btn.dataset.name} folder opened on this computer — choose an Excel file…`, "ok");
  try {
    const r = await fetch("/api/pick-excel?folder=" + btn.dataset.folder, { method: "POST" });
    if (r.status === 204) { $("upToast").className = "toast"; return; }  // cancel
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "Could not open the folder");
    const name = decodeURIComponent(r.headers.get("X-File-Name") || "upload.xlsx");
    const f = new File([await r.blob()], name, { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
    const dt = new DataTransfer(); dt.items.add(f);
    file.files = dt.files; picked();
    const note = btn.dataset.folder.startsWith("incomplete")
      ? ` (after the run, this old Incomplete Excel is replaced by one with only the rows still incomplete)` : "";
    toast($("upToast"), `Selected ${name} — click "{{START_LABEL}}" to start` + note, "ok");
  } catch (e) { toast($("upToast"), e.message, "err"); }
  finally { btn.disabled = false; }
}));

// ---- Verify popup ----
// TeSePr-oda sondha ID (ORG, e.g. TESEPR): pazhaya maadhiri Manual / Automatic -> Default Time / Set Time (times type pannalaam) -> Start.
// Matha client ID-ellaam: "<Page> Only" illa "All Process" (company-oda Time Setup-padi) -> Confirm.
let rmWhen = "now";   // Automatic: "now" illa "at" (Date + Time-la start)
// ORG times table "Start on" values ("YYYY-MM-DDTHH:MM", kaali = udane): start_at = Step 1, bp_start_at = Web Checkin popup-la Boarding Pass row
const RS = { start_at: "", bp_start_at: "" };
let sdpKey = "start_at";   // picker ippo endha box-kku
let rmDone = null, rmPick = "", rmAvail = true, rmOrg = false, rmFields = [], rmTiming = "default", rmInfo = null, rmTimesData = null;
const PAGE_ONLY = KIND === "checkin" ? "Web Checkin Only" : "Boarding Pass Only";
const RM_FLOW = KIND === "checkin" ? "Runs: Check-in → Boarding Pass → WhatsApp → Flown" : "Runs: Boarding Pass → WhatsApp → Flown";
const RM_ICO_GO = '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>';
const RM_ICO_OK = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>';
const fmtMin = (m) => m >= 60 && m % 60 === 0 ? `${m / 60} hour${m === 60 ? "" : "s"}` : `${m} min`;
$("rmManTxt").textContent = KIND === "checkin"
  ? "Web check-in only, one time. No boarding pass download, WhatsApp or Flown after it."
  : "Download the boarding pass only, one time. No WhatsApp or Flown after it.";
function rmLook() {   // ORG -> pazhaya popup, client -> Only / All Process
  document.querySelector("#rmStep1 .rm-opts").classList.toggle("two", !rmOrg);
  $("rmVt").hidden = rmOrg;
  $("rmManName").textContent = rmOrg ? "Manual" : PAGE_ONLY;
  $("rmAutoName").textContent = rmOrg ? "Automatic" : "All Process";
  $("rmAutoTxt").textContent = (KIND === "checkin" ? "Check-in → boarding pass download → WhatsApp → Flown" : "Download → WhatsApp → Flown")
    + (rmOrg ? ", all by itself at the set times." : ", all by itself at your company's times.");
  $("rmSetTxt").textContent = rmOrg ? "Type your own times. Used only for this upload." : "Times set for your company by TeSePr.";
  $("rmGo").innerHTML = rmOrg ? RM_ICO_GO + "Start" : RM_ICO_OK + "Confirm";
}
const rmPad = (n) => String(n).padStart(2, "0");
const rmNowTxt = () => new Date().toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: true })
  .replace(" am", " AM").replace(" pm", " PM");
function rmWhenReset() {   // popup open: Date/Time box-la current date & time (= upload pannina udane odum)
  rmWhen = "at";
  const d = new Date();
  $("rmDate").value = `${d.getFullYear()}-${rmPad(d.getMonth() + 1)}-${rmPad(d.getDate())}`;
  $("rmTime").value = `${rmPad(d.getHours())}:${rmPad(d.getMinutes())}`;
  const t = new Date(); $("rmDate").min = `${t.getFullYear()}-${rmPad(t.getMonth() + 1)}-${rmPad(t.getDate())}`;
  rmWhenPaint();
}
function rmWhenAt() {   // Date + Time -> epoch seconds (0 = thappu)
  const d = $("rmDate").value, t = $("rmTime").value;
  if (!d || !t) return 0;
  const ms = new Date(`${d}T${t}`).getTime();
  return isFinite(ms) ? Math.round(ms / 1000) : 0;
}
function rmWhenPaint() {
  document.querySelectorAll("#rmWhen [data-when]").forEach((b) => b.classList.toggle("on", b.dataset.when === rmWhen));
  $("rmWhenAt").hidden = rmWhen !== "at";
  const at = rmWhenAt();
  $("rmWhenNote").innerHTML = rmWhen === "now" ? "The process starts right after you press " + (rmOrg ? "Start." : "Confirm.")
    : !at ? "Choose the date and the time."
    : at * 1000 <= Date.now() + 60e3 ? "Current date &amp; time — the process starts as soon as you upload."
    : "The process will start on <b>" + esc(new Date(at * 1000).toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric",
        hour: "2-digit", minute: "2-digit", hour12: true })) + "</b>. Until then the bookings wait as Scheduled.";
}
function rmWhenOpts(opts) {   // Start button: Set date & time-na start_at serkkum; thappu-na error text
  opts.start_set = 1;   // popup-la mudivu panniyaachu (backend Settings start-ai thirumba podaadhu)
  let at;
  if (rmOrg) {   // Times table: Step 1 Start on + (Web Checkin) Boarding Pass Start on
    const name = { start_at: "Start on", bp_start_at: "Boarding Pass start" };
    for (const k of Object.keys(RS)) {
      if (!RS[k] || (k === "bp_start_at" && KIND !== "checkin")) continue;
      const a = Math.round(new Date(RS[k]).getTime() / 1000);
      if (!isFinite(a)) return name[k] + ": the date or time is not valid.";
      if (a * 1000 <= Date.now() + 60e3) continue;   // current / mudinja time = upload pannina udane
      opts[k] = a;
    }
    if (opts.start_at && opts.bp_start_at && opts.bp_start_at <= opts.start_at)
      return "Boarding Pass start must be later than the Web Checkin start.";
    return "";
  } else {
    if (rmWhen !== "at") return "";
    at = rmWhenAt();
  }
  if (!at) return "Choose the start date and time.";
  if (at * 1000 <= Date.now() + 60e3) return "";   // current date & time = upload pannina udane
  opts.start_at = at;
  return "";
}
document.querySelectorAll("#rmWhen [data-when]").forEach((b) => b.addEventListener("click", () => {
  rmWhen = b.dataset.when; $("rmErr").textContent = ""; rmWhenPaint();
  if (rmWhen === "at") $("rmDate").focus();
}));
["rmDate", "rmTime"].forEach((id) => $(id).addEventListener("input", () => { $("rmErr").textContent = ""; rmWhenPaint(); }));
function rmShow(step) {   // ORG: step 1 = Manual / Automatic, step 2 = times
  $("rmStep1").hidden = step !== 1; $("rmStep2").hidden = step !== 2;
  $("rmWhen").hidden = true;   // ORG: Start on = Step 1 row right side (times table-kulla)
  document.querySelector("#runModal .rm").classList.toggle("wide", step === 2);
  $("rmTitle").textContent = step === 1 ? "How do you want to run?" : "Automatic — choose the times";
  $("rmSubTxt").textContent = step === 1 ? "Choose Manual or Automatic." : "Use the saved times, or set your own for this upload only.";
  $("rmFlow").textContent = step === 2 ? RM_FLOW : "";
  $("rmGo").hidden = step !== 2; $("rmGo").disabled = false;
  $("rmBack").textContent = step === 1 ? "Cancel" : "Back";
  $("rmErr").textContent = "";
}
function rmPaint() {      // client: choose one, then Confirm
  document.querySelectorAll("#rmStep1 [data-mode]").forEach((b) => b.classList.toggle("on", b.dataset.mode === rmPick));
  $("rmGo").disabled = !rmPick;
  $("rmWhen").hidden = rmPick !== "auto";   // All Process-la mattum "When to start"
  $("rmFlow").textContent = rmPick === "auto" ? RM_FLOW
    : rmPick === "manual" ? `Runs: ${KIND === "checkin" ? "Web Checkin" : "Boarding Pass"} only` : "";
}
function rmClose() { $("runModal").classList.remove("show"); rmDone = null; sdpClose(); }
// Times table (ORG Automatic): oru step = oru row; Default Time-la read-only, Set Time-la type pannalaam
const STEP_ICON = {
  "Web Checkin": ["checkin", '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>'],
  "Boarding Pass": ["bp", '<path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/>'],
  "WhatsApp": ["waas", '<path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.1-5.6A8.4 8.4 0 1 1 21 11.5z"/>'],
  "Flown": ["flown", '<path d="M2 22h20"/><path d="M6.4 17.4 3 14l2-1 4 1.5L15.5 8 6 4l2.5-1.5 11 3 2.4-2.1a1.5 1.5 0 0 1 2.1 2.1L20 9l-1 9-2 1-2.5-6.5-5 4.5"/>'],
};
function renderTimes() {
  const groups = [...new Set(rmFields.map((f) => f.group))];
  $("rmTimes").innerHTML = groups.map((g, gi) => {
    const [cls, icon] = STEP_ICON[g] || ["checkin", ""];
    return `<div class="rt-row g-${cls}">
      <div class="rt-step"><span class="si"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${icon}</svg></span>
        <span><small>Step ${gi + 1}</small><b>${esc(g)}</b></span></div>
      <div class="rt-fields">${rmFields.filter((f) => f.group === g).map((f) => {
        const hrs = f.unit === "min" && f.value >= 60 && f.value % 60 === 0;
        return `<div class="rt-f"><label for="rt-${f.key}" title="${esc(f.label)}">${esc(f.label)}</label><div class="ig">
          <input type="number" id="rt-${f.key}" min="0" step="1" value="${hrs ? f.value / 60 : f.value}">
          ${f.unit === "min"
            ? `<select id="ru-${f.key}"><option value="m"${hrs ? "" : " selected"}>Minutes</option><option value="h"${hrs ? " selected" : ""}>Hours</option></select>`
            : `<span class="unit">tries</span>`}</div></div>`;
      }).join("")}${gi === 0 ? rmStartField("start_at") : KIND === "checkin" && g === "Boarding Pass" ? rmStartField("bp_start_at") : ""}</div></div>`;
  }).join("");
  setTimesEditable(rmTiming === "custom");
}
// Step 1 row right side: "Start on" - oru azhagaana box (calendar icon + "Start now" / "05 Dec 2026, 10:00 AM" + clear).
// Click -> date & time picker. Kaali = udane start.
function rmStartTxt(k) {
  const now = "Current Date & Time";   // kaali / current = udane (Start on, Download on rendukkum)
  if (!RS[k] || new Date(RS[k]).getTime() <= Date.now() + 60e3) return now;   // current / mudinja = udane
  const d = new Date(RS[k]);
  return isFinite(d) ? d.toLocaleString("en-IN", Object.assign({ day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: true },
      d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }))
    .replace(" am", " AM").replace(" pm", " PM") : now;
}
function rmStartSaved() {   // Settings-la save panna Start on / Download on (Default Time-la idhu mattum, fixed)
  const st = (rmInfo && rmInfo.start) || {};
  RS.start_at = st.start_at || ""; RS.bp_start_at = KIND === "checkin" ? st.bp_start_at || "" : "";
}
function rmStartField(k) {
  const set = !!RS[k], bp = k === "bp_start_at";
  return `<div class="rt-f rt-start"><label for="rmSBtn-${k}" title="${bp ? "Leave it as After check-in to download at the time above" : "Leave it as Start now to run right away"}">${bp ? "Download on" : "Start on"}</label>
    <div class="sdt${set ? " set" : ""}" id="rmSBox-${k}">
      <button type="button" class="sdt-btn" id="rmSBtn-${k}" data-sk="${k}" title="Choose the date and time">
        <span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg></span>
        <span id="rmSTxt-${k}">${esc(rmStartTxt(k))}</span></button>
      <button type="button" class="sdt-x" id="rmSX-${k}" data-sk="${k}" title="Clear" aria-label="Clear start time"${set ? "" : " hidden"}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div></div>`;
}
function rmStartPaint(k) {
  k = k || sdpKey;
  if (!$("rmSBox-" + k)) return;
  const set = !!RS[k] && new Date(RS[k]).getTime() > Date.now() + 60e3;
  $("rmSBox-" + k).classList.toggle("set", set);
  $("rmSTxt-" + k).textContent = rmStartTxt(k);
  $("rmSX-" + k).hidden = !set;
}
// Start on picker (namma style): left calendar, right time (hour / minute / AM-PM), keezha Clear / Set
const SDP_MON = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const SDP_UP = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m18 15-6-6-6 6"/></svg>';
const SDP_DN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
let sdp = null, sdpView = null, sdpD = null;   // sdpD = { d: "YYYY-MM-DD", h: 1-12, m: 0-55, pm }
const sdpIso = (d) => `${d.getFullYear()}-${rmPad(d.getMonth() + 1)}-${rmPad(d.getDate())}`;
function sdpWhen(x) {   // draft -> Date
  const [y, mo, d] = x.d.split("-").map(Number);
  return new Date(y, mo - 1, d, (x.h % 12) + (x.pm ? 12 : 0), x.m);
}
function sdpFmt(dt) {
  return dt.toLocaleString("en-IN", { weekday: "short", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: true })
    .replace(" am", " AM").replace(" pm", " PM");
}
function sdpFrom(dt) {
  const H = dt.getHours();
  return { d: sdpIso(dt), h: H % 12 || 12, m: dt.getMinutes(), pm: H >= 12 };
}
function sdpBuild() {
  if (sdp) return sdp;
  sdp = document.createElement("div");
  sdp.className = "sdp"; sdp.hidden = true; sdp.setAttribute("role", "dialog"); sdp.setAttribute("aria-label", "Choose start date and time");
  sdp.innerHTML = `<div class="sdp-cal">
      <div class="sdp-head"><button type="button" class="sdp-nav" data-act="prev" aria-label="Previous month">‹</button><b class="sdp-month"></b>
        <button type="button" class="sdp-nav" data-act="next" aria-label="Next month">›</button></div>
      <div class="sdp-week"><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span><span>Su</span></div>
      <div class="sdp-days"></div></div>
    <div class="sdp-time"><div class="sdp-tl"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>Time</div>
      <div class="sdp-face">
      <div class="sdp-clock">
        <div class="sdp-col" data-l="HR"><button type="button" data-act="h+" aria-label="Hour up">${SDP_UP}</button><input class="sdp-h" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="Hour"><button type="button" data-act="h-" aria-label="Hour down">${SDP_DN}</button></div>
        <span class="sdp-colon">:</span>
        <div class="sdp-col" data-l="MIN"><button type="button" data-act="m+" aria-label="Minute up">${SDP_UP}</button><input class="sdp-m" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="Minute"><button type="button" data-act="m-" aria-label="Minute down">${SDP_DN}</button></div>
      </div>
      <div class="sdp-ampm"><button type="button" data-act="am">AM</button><button type="button" data-act="pm">PM</button></div>
      </div>
        <button type="button" class="sdp-now" data-act="now" title="Runs as soon as you upload"><span class="ni"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></span><span>Current date &amp; time</span></button></div>
    <div class="sdp-foot"><span class="sdp-sum"></span><button type="button" class="sdp-clear" data-act="clear">Clear</button>
      <button type="button" class="sdp-set" data-act="set">Set</button></div>`;
  document.body.appendChild(sdp);
  sdp.addEventListener("input", (e) => {   // Hour / Minute type pannalaam
    const el = e.target;
    if (!el.matches(".sdp-h, .sdp-m")) return;
    el.value = el.value.replace(/[^0-9]/g, "").slice(0, 2);
    const n = parseInt(el.value, 10);
    if (el.matches(".sdp-h") && n >= 1 && n <= 12) sdpD.h = n;
    if (el.matches(".sdp-m") && n >= 0 && n <= 59) sdpD.m = n;
    sdpDraw();
  });
  sdp.addEventListener("focusout", (e) => { if (e.target.matches(".sdp-h, .sdp-m")) setTimeout(() => sdpDraw(), 0); });
  sdp.addEventListener("click", sdpClick);
  sdp.addEventListener("wheel", (e) => {   // digits mela mouse wheel: mela = koodum, keezha = kurayum
    const col = e.target.closest(".sdp-col");
    if (!col) return;
    e.preventDefault();
    const up = e.deltaY < 0, isH = !!col.querySelector('[data-act="h+"]');
    if (isH) sdpD.h = up ? sdpD.h % 12 + 1 : (sdpD.h + 10) % 12 + 1;
    else sdpD.m = up ? (sdpD.m + 5) % 60 : (sdpD.m + 55) % 60;
    sdpDraw();
  }, { passive: false });
  return sdp;
}
function sdpDraw(err) {
  const q = (s) => sdp.querySelector(s), y = sdpView.getFullYear(), m = sdpView.getMonth(), t = new Date(), today = sdpIso(t);
  q(".sdp-month").textContent = SDP_MON[m] + " " + y;
  q('[data-act="prev"]').disabled = y < t.getFullYear() || (y === t.getFullYear() && m <= t.getMonth());
  const start = new Date(y, m, 1 - ((new Date(y, m, 1).getDay() + 6) % 7));
  let html = "";
  for (let i = 0; i < 42; i++) {
    const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i), v = sdpIso(day);
    const c = ["sdp-d"];
    if (day.getMonth() !== m) c.push("out");
    if (v === today) c.push("now");
    if (v === sdpD.d) c.push("on");
    html += `<button type="button" class="${c.join(" ")}" data-d="${v}"${v < today ? " disabled" : ""}>${day.getDate()}</button>`;
  }
  q(".sdp-days").innerHTML = html;
  [["h", sdpD.h], ["m", sdpD.m]].forEach(([u, n]) => { const el = q(".sdp-" + u); if (document.activeElement !== el) el.value = rmPad(n); });
  sdp.querySelectorAll(".sdp-ampm button").forEach((b) => b.classList.toggle("on", (b.dataset.act === "pm") === sdpD.pm));
  const nw = sdpFrom(new Date());   // Current date & time button: ippo select aagirundhaa highlight
  sdp.querySelector(".sdp-now").classList.toggle("on", nw.d === sdpD.d && nw.h === sdpD.h && nw.m === sdpD.m && nw.pm === sdpD.pm);
  const sum = q(".sdp-sum");
  sum.classList.toggle("err", !!err);
  const w = sdpWhen(sdpD);
  sum.textContent = err || (w.getTime() <= Date.now() + 60e3 ? "Current time — runs as soon as you upload"
    : (sdpKey === "bp_start_at" ? "Download " : "Starts ") + sdpFmt(w));
}
function sdpPlace() {
  const box = $("rmSBox-" + sdpKey);
  if (!sdp || sdp.hidden || !box) return;
  const r = box.getBoundingClientRect(), w = sdp.offsetWidth, h = sdp.offsetHeight, vw = innerWidth, vh = innerHeight;
  let top = r.bottom + 8;
  if (top + h > vh - 8 && r.top - h - 8 >= 8) top = r.top - h - 8;
  sdp.style.top = Math.max(8, Math.min(top, vh - h - 8)) + "px";
  sdp.style.left = Math.max(8, Math.min(r.right - w, vw - w - 8)) + "px";
}
function sdpOpen(k) {
  sdpBuild();
  sdpKey = k || "start_at";
  const cur = RS[sdpKey] ? new Date(RS[sdpKey]) : null;
  const base = cur && isFinite(cur) && cur.getTime() > Date.now() ? cur : new Date();   // illana current date & time
  sdpD = sdpFrom(base);
  sdpView = new Date(base.getFullYear(), base.getMonth(), 1);
  sdp.hidden = false; $("rmSBtn-" + sdpKey).setAttribute("aria-expanded", "true");
  sdpDraw(); sdpPlace();
}
function sdpClose() {
  if (!sdp || sdp.hidden) return;
  sdp.hidden = true;
  const b = $("rmSBtn-" + sdpKey); if (b) b.setAttribute("aria-expanded", "false");
}
function sdpClick(e) {
  const b = e.target.closest("button");
  if (!b) return;
  const act = b.dataset.act;
  if (b.dataset.d) sdpD.d = b.dataset.d;
  else if (act === "prev" || act === "next") sdpView = new Date(sdpView.getFullYear(), sdpView.getMonth() + (act === "next" ? 1 : -1), 1);
  else if (act === "h+") sdpD.h = sdpD.h % 12 + 1;
  else if (act === "h-") sdpD.h = (sdpD.h + 10) % 12 + 1;
  else if (act === "m+") sdpD.m = (sdpD.m + 5) % 60;
  else if (act === "m-") sdpD.m = (sdpD.m + 55) % 60;
  else if (act === "am" || act === "pm") sdpD.pm = act === "pm";
  else if (act === "now") { const n = new Date(); sdpD = sdpFrom(n); sdpView = new Date(n.getFullYear(), n.getMonth(), 1); }
  else if (act === "clear") { RS[sdpKey] = ""; $("rmErr").textContent = ""; rmStartPaint(); sdpClose(); return; }
  else if (act === "set") {
    const dt = sdpWhen(sdpD);
    // current (illa konjam munnaadi) time = kaali = upload pannina udane
    RS[sdpKey] = dt.getTime() <= Date.now() + 60e3 ? "" : `${sdpD.d}T${rmPad(dt.getHours())}:${rmPad(dt.getMinutes())}`;
    $("rmErr").textContent = ""; rmStartPaint(); sdpClose(); $("rmSBtn-" + sdpKey).focus();
    return;
  }
  sdpDraw();
}
$("rmTimes").addEventListener("click", (e) => {
  if (e.target.closest(".sdt.ro")) return;   // Default Time: fixed
  const sb = e.target.closest(".sdt-btn"), sx = e.target.closest(".sdt-x");
  if (sb) { const same = sdp && !sdp.hidden && sdpKey === sb.dataset.sk; sdpClose(); if (!same) sdpOpen(sb.dataset.sk); }
  else if (sx) { sdpClose(); RS[sx.dataset.sk] = ""; $("rmErr").textContent = ""; rmStartPaint(sx.dataset.sk); }
});
document.addEventListener("mousedown", (e) => {
  if (sdp && !sdp.hidden && !sdp.contains(e.target) && !e.target.closest(".sdt")) sdpClose();
});
document.addEventListener("keydown", (e) => {   // Esc: mudhalla picker mattum close (popup illa)
  if (e.key === "Escape" && sdp && !sdp.hidden) { e.stopImmediatePropagation(); sdpClose(); const b = $("rmSBtn-" + sdpKey); if (b) b.focus(); }
}, true);
setInterval(() => { if ($("runModal").classList.contains("show")) { rmStartPaint("start_at"); rmStartPaint("bp_start_at"); } }, 30000);
window.addEventListener("resize", sdpPlace);
window.addEventListener("scroll", sdpPlace, true);
function setTimesEditable(on) {
  $("rmTimes").classList.toggle("ro", !on);
  $("rmTimes").querySelectorAll(".rt-f:not(.rt-start) input, .rt-f:not(.rt-start) select").forEach((el) => { el.disabled = !on; });
  $("rmTimes").querySelectorAll(".sdt").forEach((b) => {   // Default Time: Start on / Download on fixed
    b.classList.toggle("ro", !on);
    b.querySelectorAll("button").forEach((x) => { x.disabled = !on; });
  });
  $("rtTitle").textContent = on ? "Type your times — used only for this upload" : "These times will be used — saved in Settings";
}
async function rmLoad() {
  try { rmInfo = await (await fetch("/api/run-defaults?kind=" + KIND)).json(); } catch (e) { /* old value stays */ }
  return rmInfo;
}
function rmData(j) {      // run-defaults vandhadhum: times / View Timer / available
  rmTimesData = j || null;
  rmAvail = !j || j.available !== false;
  rmFields = (j && j.fields) || [];
  $("rmDefTxt").textContent = j && j.available === false ? "Automatic is not available (database not connected)."
    : j ? "Use the times saved in Settings." : "Could not load the saved times.";
  document.querySelector('#rmStep1 [data-mode="auto"]').classList.toggle("off", !rmOrg && !rmAvail);
  if (rmOrg) { if (rmTiming !== "custom") renderTimes(); }
  else if (!$("rmTm").hidden) rmTimer(true);
}
rmLoad();   // page open-la: ORG-aa client-aa nu munnaadiye theriyanum
async function askRun(what, done) {
  rmDone = done; rmPick = ""; rmTiming = "default"; rmTimer(false); RS.start_at = ""; RS.bp_start_at = ""; rmWhenReset();
  if (!rmInfo) await rmLoad();
  rmOrg = !!(rmInfo && rmInfo.org);
  rmLook();
  // Settings-la save panna Start on / Download on (Automatic Time Setup illa client Set Time) -> box-la munnaadiye
  const st = (rmInfo && rmInfo.start) || {};
  rmStartSaved();
  if (!rmOrg && st.start_at) { rmWhen = "at"; [$("rmDate").value, $("rmTime").value] = st.start_at.split("T"); rmWhenPaint(); }
  $("rmCount").textContent = what;
  document.querySelectorAll("[data-timing]").forEach((b) => b.classList.toggle("on", b.dataset.timing === "default"));
  rmShow(1);
  if (!rmOrg) { $("rmSubTxt").textContent = "Choose one, then press Confirm."; $("rmGo").hidden = false; rmPaint(); }
  rmData(rmInfo);
  $("runModal").classList.add("show");
  rmLoad().then((j) => { if (j && rmDone === done) rmData(j); });   // latest times
}
document.querySelectorAll("#rmStep1 [data-mode]").forEach((b) => b.addEventListener("click", () => {
  if (rmOrg) {
    if (b.dataset.mode === "manual") { const d = rmDone; rmClose(); if (d) d({ mode: "manual" }); }
    else rmShow(2);
    return;
  }
  if (b.dataset.mode === "auto" && !rmAvail) { $("rmErr").textContent = "All Process is not available (database not connected)."; return; }
  rmPick = b.dataset.mode; $("rmErr").textContent = ""; rmPaint();
}));
document.querySelectorAll("[data-timing]").forEach((b) => b.addEventListener("click", () => {
  rmTiming = b.dataset.timing;
  document.querySelectorAll("[data-timing]").forEach((x) => x.classList.toggle("on", x === b));
  sdpClose();
  if (rmTiming === "custom") setTimesEditable(true);
  else { rmStartSaved(); renderTimes(); }  // Default -> saved times + saved Start on / Download on thirumba
  $("rmErr").textContent = "";
}));
$("rmBack").addEventListener("click", () => { if (rmOrg && $("rmStep1").hidden) rmShow(1); else rmClose(); });
$("rmX").addEventListener("click", rmClose);
$("runModal").addEventListener("click", (e) => { if (e.target.id === "runModal") rmClose(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("runModal").classList.contains("show")) rmClose(); });
$("rmGo").addEventListener("click", () => {
  if (!rmOrg) {   // Confirm: edhaavadhu onnu choose pannina dhaan
    if (!rmPick) return;
    const o = rmPick === "manual" ? { mode: "manual" } : { mode: "auto", timing: "company" };
    const bad = o.mode === "auto" ? rmWhenOpts(o) : "";
    if (bad) { $("rmErr").textContent = bad; return; }
    const d = rmDone; rmClose();
    if (d) d(o);
    return;
  }
  const opts = { mode: "auto", timing: rmTiming };
  const badWhen = rmWhenOpts(opts);
  if (badWhen) { $("rmErr").textContent = badWhen; return; }
  if (rmTiming === "custom") {
    for (const f of rmFields) {
      const raw = $("rt-" + f.key).value.trim(), n = Number(raw);
      const mult = f.unit === "min" && $("ru-" + f.key).value === "h" ? 60 : 1;
      const v = Math.round(n * mult);
      if (raw === "" || !isFinite(n) || v < f.low || v > f.high) {
        $("rmErr").textContent = `${f.group} - ${f.label}: enter ` +
          (f.unit === "min" ? `${fmtMin(f.low)} to ${fmtMin(f.high)}.` : `${f.low} to ${f.high} tries.`);
        $("rt-" + f.key).focus();
        return;
      }
      opts[f.key] = v;
    }
  }
  const d = rmDone; rmClose(); if (d) d(opts);
});
function runText(o) {
  if (o.mode === "manual") return rmOrg ? "Manual" : PAGE_ONLY;
  return o.timing === "company" ? "All Process" : o.timing === "custom" ? "Automatic (your times)" : "Automatic (default time)";
}
// View Timer: company-oda Automatic times (Settings > Clients > Time Setup) - read only, popup-kulla
const RM_TM = [
  ["Check-in", "#3b6fb6", [["checkin.after_open_min", "Start after open"], ["checkin.retry_min", "Retry every"]]],
  ["Boarding Pass", "#18bcd4", [["bp.after_checkin_min", "Download after check-in"], ["bp.interval_min", "Retry every"], ["bp.max_checks", "Stop after"]]],
  ["WhatsApp", "#16a34a", [["waas.delay_min", "Send after download"]]],
  ["Flown", "#f59e0b", [["flown.after_dep_min", "Check after departure"], ["flown.retry_min", "Retry after"], ["flown.max_checks", "Stop after"]]],
];
function rmFmt(f, v) {
  if (f.unit !== "min") return `${v} ${v === 1 ? "try" : "tries"}`;
  if (v < 60) return `${v} min`;
  const h = Math.floor(v / 60), m = v % 60;
  return m ? `${h}h ${m}m` : `${h} hour${h === 1 ? "" : "s"}`;
}
function rmTimer(show) {
  $("rmTm").hidden = !show; $("rmVt").classList.toggle("on", show);
  if (!show) return;
  const j = rmTimesData;
  if (!j) { $("rmTm").innerHTML = '<div class="rm-tm-h">Loading the times…</div>'; return; }
  const by = Object.fromEntries((j.fields || []).map((f) => [f.key, f]));
  $("rmTm").innerHTML = `<div class="rm-tm-h"><span>Automatic times</span>${j.has_set ? "<small>Set Time · " + esc(j.company || "") + "</small>" : ""}</div>
    <div class="rm-tm-g">${RM_TM.filter(([, , rows]) => rows.some(([k]) => by[k])).map(([title, color, rows]) =>
      `<div class="rm-tm-c"><h5><i style="background:${color}"></i>${esc(title)}</h5>${rows.filter(([k]) => by[k]).map(([k, label]) => {
        const f = by[k], v = j.has_set && f.set != null ? f.set : f.value;
        return `<div class="rm-tm-r"><span>${esc(label)}</span><b>${esc(rmFmt(f, v))}</b></div>`;
      }).join("")}${rmTmStart(title, j)}</div>`).join("")}</div>`;
}
// View Timer: Start on / Download on (company Set Time illana Automatic Time Setup; future mattum varum)
function rmTmStart(title, j) {
  const st = j.start || {};
  const f = (v) => v ? new Date(v).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: true })
    .replace(" am", " AM").replace(" pm", " PM") : "";
  let label, val;
  const CUR = "Current Date & Time";   // set pannalanaa (udane) - date / time kaattaadhu
  if (title === "Check-in") { label = "Start on"; val = f(st.start_at) || CUR; }
  else if (title === "Boarding Pass" && KIND === "checkin") { label = "Download on"; val = f(st.bp_start_at) || CUR; }
  else if (title === "Boarding Pass") { label = "Start on"; val = f(st.start_at) || CUR; }
  else return "";
  return `<div class="rm-tm-r"><span>${label}</span><b>${esc(val)}</b></div>`;
}
$("rmVt").addEventListener("click", () => rmTimer($("rmTm").hidden));


// ---- Upload ----
const drop = $("drop"), file = $("file");
function picked() {
  const f = file.files[0];
  $("picked").textContent = f ? "📄 " + f.name : "";
  $("startBtn").disabled = !f;
}
file.addEventListener("change", picked);
["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((e) => drop.addEventListener(e, () => drop.classList.remove("over")));
drop.addEventListener("drop", (ev) => { ev.preventDefault(); if (ev.dataTransfer.files.length) { file.files = ev.dataTransfer.files; picked(); } });

$("uploadForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  if (!file.files[0]) return;
  askRun("File: " + file.files[0].name, uploadNow);
});
function showProblems(list, total) {
  const box = $("upProbs");
  if (!list || !list.length) { box.className = "probs"; box.innerHTML = ""; return; }
  box.innerHTML = `<div class="ph">⚠ ${total} row${total > 1 ? "s" : ""} in the Excel need${total > 1 ? "" : "s"} checking</div>
    <ul>${list.slice(0, 50).map((p) => `<li><b>Row ${p.row}</b><span>${p.pnr ? esc(p.pnr) + " · " : ""}${esc(p.problem)}</span></li>`).join("")}</ul>
    ${total > 50 ? `<div class="more">+ ${total - 50} more row(s)</div>` : ""}`;
  box.className = "probs show";
}
async function uploadNow(opts) {
  if (!file.files[0]) return;
  showProblems([]);
  const btn = $("startBtn"); btn.disabled = true;
  const fd = new FormData(); fd.append("file", file.files[0]);
  Object.entries(opts).forEach(([k, v]) => fd.append(k, v));
  try {
    const r = await fetch("/api/upload?kind=" + KIND, { method: "POST", body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || "Upload failed");
    showProblems(j.problems, j.problem_count || 0);
    const miss = KIND === "checkin" && j.no_contact ? ` · ${j.no_contact} without Phone / Email (check the Excel columns)` : "";
    toast($("upToast"), `${j.queued} booking(s) queued · ${runText(opts)}` + (j.invalid ? ` · ${j.invalid} invalid row(s) skipped` : "")
          + (j.already ? ` · ${j.already} already downloaded (not downloaded again)` : "")
          + (j.same_pnr ? ` · ${j.same_pnr} row(s) share a PNR with an earlier row: checked in together using the first row's Last Name, Phone and Email` : "") + miss
          + (j.replaces ? ` · ${j.replaces} will be replaced by a new Incomplete Excel (only rows still incomplete) when this run finishes` : "")
          + savedText(j), miss || j.saved_excel_error ? "err" : "ok");
    file.value = ""; picked(); refresh();
  } catch (e) { toast($("upToast"), e.message, "err"); btn.disabled = false; }
}

// ---- Single ----
// Phone Number: '+91 98765 43210' / '098765-43210' -> '9876543210' (server-la bp.clean_phone maadhiriye)
function cleanPhone(v) {
  let d = String(v || "").replace(/\D/g, "");
  if (d.length === 12 && d.startsWith("91")) d = d.slice(2);
  if (d.length === 11 && d.startsWith("0")) d = d.slice(1);
  return d;
}
function checkPhone() {
  const d = cleanPhone($("phone").value), ok = d.length === 10, hint = $("phoneHint");
  $("singleBtn").disabled = !ok;   // 10 digit phone pottaa mattum dhaan submit
  if (ok) { hint.textContent = ""; hint.className = "fhint natrow-hint"; }
  else if (!d) { hint.textContent = ""; hint.className = "fhint natrow-hint"; }
  else { hint.textContent = `${d.length} digits entered, 10 needed.`; hint.className = "fhint natrow-hint bad"; }
  return ok;
}
$("phone").addEventListener("input", checkPhone);
checkPhone();

$("singleForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  if (!checkPhone()) { $("phone").focus(); return; }
  const pnr = $("pnr").value.trim().toUpperCase(), last = $("last").value.trim().toUpperCase();
  if (!/^[A-Z0-9]{6}$/.test(pnr) || !last) { toast($("sgToast"), "Enter a 6-character PNR and Last Name.", "err"); return; }
  askRun(`PNR ${pnr} · ${last}`, singleNow);
});
// Nationality: page style dropdown (type panna filter; arrow keys / Enter; list-la illaadha country type pannalaam)
(() => {
  const inp = document.getElementById("nationality"), pop = document.getElementById("natPop");
  if (!inp || !pop) return;
  const box = inp.closest(".natbox");
  const ALL = JSON.parse(pop.dataset.list || "[]"), DEMO = JSON.parse(pop.dataset.demo || "{}");
  let items = [], hi = -1;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const ini = (c) => c.split(/[\s-]+/).filter((w) => !/^(and|the|of)$/i.test(w)).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  const mark = (c, q) => {
    const i = q ? c.toLowerCase().indexOf(q) : -1;
    return i < 0 ? esc(c) : esc(c.slice(0, i)) + "<b>" + esc(c.slice(i, i + q.length)) + "</b>" + esc(c.slice(i + q.length));
  };
  const isOpen = () => pop.classList.contains("open");
  function place() {
    const r = inp.getBoundingClientRect(), w = Math.max(r.width, 270);
    pop.style.width = w + "px";
    pop.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
    const below = innerHeight - r.bottom - 12, above = r.top - 12;
    const up = below < 220 && above > below;
    pop.style.maxHeight = Math.max(150, Math.min(300, up ? above : below)) + "px";
    if (up) { pop.style.top = ""; pop.style.bottom = (innerHeight - r.top + 6) + "px"; }
    else { pop.style.bottom = ""; pop.style.top = (r.bottom + 6) + "px"; }
  }
  function draw() {
    const q = inp.value.trim().toLowerCase();
    const dm = (c) => (DEMO[c] || "").toLowerCase();
    const starts = (c) => c.toLowerCase().startsWith(q) || dm(c).startsWith(q);
    items = !q ? ALL.slice() : ALL.filter((c) => c.toLowerCase().includes(q) || dm(c).includes(q))
      .sort((a, b) => starts(b) - starts(a));
    const exact = items.findIndex((c) => c.toLowerCase() === q || dm(c) === q);
    hi = exact >= 0 ? exact : (items.length ? 0 : -1);
    const cur = (inp.value.trim() || "India").toLowerCase();
    const curC = (ALL.find((c) => c.toLowerCase() === cur || dm(c) === cur) || "").toLowerCase();
    const ok = '<svg class="nat-ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5L20 7"/></svg>';
    const row = (c, i) => `<div class="nat-opt${i === hi ? " hi" : ""}${c.toLowerCase() === curC ? " sel" : ""}" data-i="${i}" role="option">`
      + `<i class="nat-ic">${ini(c)}</i><span>${mark(c, q)}<small>${mark(DEMO[c] || "", q)}</small></span>${c === "India" ? "<em>Default</em>" : ""}${ok}</div>`;
    if (!items.length) {
      pop.innerHTML = `<div class="nat-empty">No country matches “${esc(inp.value.trim())}”.<br>It will be used exactly as typed.</div>`;
      return;
    }
    pop.innerHTML = (q ? `<div class="nat-head">${items.length} match${items.length === 1 ? "" : "es"}</div>`
                       : `<div class="nat-head">Select nationality</div>`)
      + items.map((c, i) => row(c, i) + (!q && i === 0 ? '<div class="nat-sep"></div>' : "")).join("");
  }
  function scrollHi() {
    const el = pop.querySelector(".nat-opt.hi");
    if (el) el.scrollIntoView({ block: "nearest" });
  }
  function open() { draw(); place(); pop.classList.add("open"); box && box.classList.add("open"); scrollHi(); }
  function close() { pop.classList.remove("open"); box && box.classList.remove("open"); }
  function pick(i) {
    if (i < 0 || i >= items.length) return;
    inp.value = items[i];
    inp.dispatchEvent(new Event("change", { bubbles: true }));
    close();
  }
  function move(d) {
    if (!items.length) return;
    hi = (hi + d + items.length) % items.length;
    pop.querySelectorAll(".nat-opt").forEach((el) => el.classList.toggle("hi", +el.dataset.i === hi));
    scrollHi();
  }
  inp.addEventListener("focus", open);
  inp.addEventListener("click", () => { if (!isOpen()) open(); });
  inp.addEventListener("input", open);
  inp.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!isOpen()) open(); else move(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Enter" && isOpen() && hi >= 0) { e.preventDefault(); pick(hi); }
    else if (e.key === "Escape" && isOpen()) { e.preventDefault(); close(); }
    else if (e.key === "Tab") close();
  });
  pop.addEventListener("mousedown", (e) => {
    e.preventDefault();   // input focus pogaama
    const o = e.target.closest(".nat-opt");
    if (o) pick(+o.dataset.i);
  });
  pop.addEventListener("mousemove", (e) => {
    const o = e.target.closest(".nat-opt");
    if (o && +o.dataset.i !== hi) { hi = +o.dataset.i; pop.querySelectorAll(".nat-opt").forEach((el) => el.classList.toggle("hi", el === o)); }
  });
  document.addEventListener("mousedown", (e) => { if (isOpen() && e.target !== inp && !pop.contains(e.target)) close(); });
  addEventListener("resize", () => { if (isOpen()) place(); });
  addEventListener("scroll", () => { if (isOpen()) place(); }, true);
})();
async function singleNow(opts) {
  try {
    const r = await fetch("/api/single?kind=" + KIND, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pnr: $("pnr").value, last_name: $("last").value,
                             sector: $("sector").value, phone: $("phone").value, email: $("email").value,
                             nationality: ($("nationality") || {}).value || "", ...opts }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || "Failed");
    toast($("sgToast"), (j.already ? "Already downloaded — not downloaded again" : "Added to queue · " + runText(opts)) + savedText(j),
          j.saved_excel_error ? "err" : "ok");
    $("pnr").value = ""; $("last").value = ""; $("sector").value = ""; $("phone").value = ""; $("email").value = ""; if ($("nationality")) $("nationality").value = ""; checkPhone(); refresh();
  } catch (e) { toast($("sgToast"), e.message, "err"); }
}

$("clearBtn").addEventListener("click", async () => { if (!(await askStop("Finished files (Done / Stopped) will be removed from this list. Their results stay in Records.", "Do you want to clear?", {ok: "Confirm", cancel: "Cancel", icon: "x"}))) return; await fetch("/api/clear?kind=" + KIND, { method: "POST" }); refresh(); });

// ---- Row cells ----
function sectorHtml(r) {
  const sec = r.sector || r.sector_found;   // sector_found: "Any open" upload-ku IndiGo-la irundha sector
  if (!sec) return `<span class="secany">${KIND === "checkin" ? "Any open" : "All sectors"}</span>`;
  return String(sec).split(/\s*,\s*/).filter(Boolean).map((one) =>
    `<span class="secbadge">${one.split(/[-\s>→]+/).filter(Boolean).map(esc).join("<i>→</i>")}</span>`).join(" ");
}
function contactHtml(r) {
  return `<span class="ccell ci-only">
    <span class="${r.phone ? "" : "miss"}">${r.phone ? "+91 " + esc(r.phone) : "No phone"}</span>
    <span class="${r.email ? "" : "miss"}" title="${esc(r.email)}">${r.email ? esc(r.email) : "No email"}</span></span>`;
}
function legsHtml(r) {
  // Rendu / adhigam sectors-na: ovvoru sector-kkum adhoda file, illana "Not Available — <IndiGo reason>"
  const legs = r.legs || [];
  if (KIND !== "bp" || legs.length < 2 && !(legs.length === 1 && legs[0].status === "not_available")) return "";
  return `<div class="legbox">${legs.map((l) => {
    const files = (r.files || []).filter((f) => (l.files || []).includes(f.name));
    const ok = l.status === "saved" || l.status === "already";
    return `<div class="leg ${ok ? "ok" : l.status === "not_available" ? "na" : "err"}">
      <span class="legsec">${esc(l.sector.replace("-", " → "))}</span>
      ${ok && files.length ? `<div class="legfiles">${files.map((f) => `
        <span class="file"><span class="fi">PDF</span>
          <span class="fname" title="${esc(f.name)}">${esc(f.name.replace(/\.pdf$/i, "").replace(/_/g, " · "))}</span>
          <a class="act primary" href="/file/${r.id}/${f.n}" target="_blank">Open</a>
          <a class="act" href="/file/${r.id}/${f.n}?dl=1" title="Download">&#8681;</a></span>`).join("")}</div>`
        : `<span class="legmsg"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/></svg>${esc(l.message || "Boarding Pass Not Available")}</span>`}
    </div>`;
  }).join("")}</div>`;
}
function filesHtml(r) {
  const files = r.files || [];
  if (!files.length || legsHtml(r)) return "";
  return `<div class="flist">${files.map((f) => `
    <span class="file">
      <span class="fi">PDF</span>
      <span class="fname" title="${esc(f.name)}">${esc(f.name.replace(/\.pdf$/i, "").replace(/_/g, " · "))}</span>
      <a class="act primary" href="/file/${r.id}/${f.n}" target="_blank">Open</a>
      <a class="act" href="/file/${r.id}/${f.n}?dl=1" title="Download">&#8681;</a>
    </span>`).join("")}</div>`;
}

// ---- Web Checkin: ovvoru flight details ----
const JSTATE = { open: "done", opens: "not_available", closed: "closed", checked: "done", unknown: "error" };
// "Web Check-in Web check-in window ..." -> "Web check-in window ..." (IndiGo heading + message serndhu repeat aagaama)
function dedupeLead(t) {
  const w = String(t || "").split(/\s+/).filter(Boolean), norm = (x) => x.toLowerCase().replace(/[^a-z0-9]/g, "");
  for (let n = 4; n >= 1; n--)
    if (w.length >= 2 * n && w.slice(0, n).map(norm).join() === w.slice(n, 2 * n).map(norm).join()) return w.slice(n).join(" ");
  return w.join(" ");
}
function journeyHtml(j) {
  const bits = [j.flight, j.date, (j.dep_time || j.arr_time) ? `${esc(j.dep_time)} → ${esc(j.arr_time)}` : "", j.pax]
    .filter(Boolean).map((b, i) => i === 2 ? b : esc(b));
  return `<div class="journey">
    <div class="jhead">
      <span class="sector">${esc(j.from)}<i>→</i>${esc(j.to)}</span>
      <span class="jmeta">${bits.join(" · ")}</span>
      <span class="pill ${JSTATE[j.state] || "error"}" title="${esc(dedupeLead(j.status) || j.label)}">${esc(j.label)}</span>
    </div>
    <div class="jsub">
      ${j.closes ? `<span><b>${esc(j.closes)}</b></span>` : ""}
      ${j.status ? `<span>${esc(dedupeLead(j.status))}</span>` : ""}
      ${(j.passengers || []).length ? `<span>Passengers: ${j.passengers.map(esc).join(", ")}</span>` : ""}
    </div>
  </div>`;
}

// ---- Stat cards = filter (Total / Available / Opens Later / Failed click panna adhu mattum) ----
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
let qSearch = "";
makeSearch("qSearch", (v) => { qSearch = v; lastJson = ""; refresh(); });
const FILTERS = { all: null, done: ["done"], na: ["not_available"], err: ["error", "closed", "stopped"] };
const LIVE = ["queued", "running", "manual", "downloading"];
// Live step tracker: IndiGo-la ippo endha page-la irukku
const STEPS = KIND === "checkin"
  ? ["Login", "Web Check-in", "Passengers", "Add-ons & Seat", "Passenger Details", "Agree & Continue"]
  : ["Login", "Booking", "Boarding Pass", "Saving PDF"];
function stepOf(r) {
  const t = ((r.label || "") + " " + (r.message || "")).toLowerCase();
  if (r.status === "queued") return -1;
  if (KIND === "checkin") {
    if (t.includes("agree and continue")) return 5;
    if (t.includes("passenger details") || t.includes("filling") || t.includes("ticking the consent") || t.includes("indigo saving") || t.includes("saving all passengers")) return 4;
    if (t.includes("clicking next")) return 3;
    if (t.includes("ticking passenger") || t.includes("selecting passengers")) return 2;
    if (t.includes("opening web check-in") || t.includes("clicking modify") || t.includes("booking page opened")) return 1;
    return 0;
  }
  if (t.includes("downloading") || t.includes("passengers ready")) return 3;
  if (t.includes("print") || t.includes("save as pdf")) return 2;
  if (r.status === "downloading" || t.includes("booking page opened") || t.includes("download boarding pass link")) return 1;
  return 0;
}
function stepsHtml(r) {
  if (!["running", "manual", "downloading"].includes(r.status)) return "";
  const cur = stepOf(r);
  return `<div class="steps-live">${STEPS.map((s, i) =>
    `<span class="sl ${i < cur ? "done" : i === cur ? "now" : ""}">${i < cur ? "✓" : `<b>${i + 1}</b>`}${esc(s)}</span>`).join('<i class="sl-sep"></i>')}</div>`;
}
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
async function sendStop(body, what) {
  if (!(await askStop(what, body.all ? "Stop all?" : "Stop this booking?"))) return;   // Continue to Run = nothing
  try {
    const res = await fetch("/api/stop?kind=" + KIND, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await res.json();
    if (!res.ok) throw new Error(j.error || "Could not stop");
    toast($("upToast"), j.message || "Stopped", "ok");
    lastJson = ""; refresh();
  } catch (e) { toast($("upToast"), e.message, "err"); }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-stop]");
  if (!b) return;
  const r = lastRows.find((x) => x.id === b.dataset.stop);
  sendStop({ ids: [b.dataset.stop] }, `Stop PNR ${r ? r.pnr + " · " + r.last_name : ""}? Its Chrome window will close.`);
});
const FKEY = "bp-filter-" + KIND;
let filter = "all";
try { filter = localStorage.getItem(FKEY) || "all"; } catch {}
if (!FILTERS.hasOwnProperty(filter)) filter = "all";
function setFilter(f) {
  filter = (f === filter && f !== "all") ? "all" : f;      // same card thirumba click = ellaam
  try { localStorage.setItem(FKEY, filter); } catch {}
  lastJson = "";
  refresh();
}
document.querySelectorAll(".stat[data-f]").forEach((el) => {
  el.addEventListener("click", () => setFilter(el.dataset.f));
  el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setFilter(el.dataset.f); } });
});
$("fclear").addEventListener("click", () => setFilter("all"));

// ---- Retry (failed rows) -> Manual / Automatic popup ----
const OK_CHECKIN = {{OK_CHECKIN}};
// Web Checkin full-aa mudinjaa (Agree and Continue Clicked): pill-la "Success" mattum, periya step details kaattaadhu
function okCheckin(r) {
  return KIND === "checkin" && r.status === "done" && r.label === "Agree and Continue Clicked";
}
function needsRetry(r) {
  // Failed aana rows mattum (Waiting / Opens Later / Not Available-ku retry illa - adhu automatic-aa odum)
  if (r.status === "error" || r.status === "stopped") return true;
  return KIND === "checkin" && r.status === "done" && !OK_CHECKIN.includes(r.label);
}
let lastRows = [];
async function sendRetry(ids, what) {
  askRun(what, async (opts) => {
    try {
      const res = await fetch("/api/retry?kind=" + KIND, { method: "POST", headers: { "Content-Type": "application/json" },
                                                           body: JSON.stringify({ ids, ...opts }) });
      const j = await res.json();
      if (!res.ok) throw new Error(j.error || "Retry failed");
      toast($("upToast"), j.message || "Sent for retry", "ok");
      lastJson = ""; refresh();
    } catch (e) { toast($("upToast"), e.message, "err"); }
  });
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-retry]");
  if (!b) return;
  const r = lastRows.find((x) => x.id === b.dataset.retry);
  sendRetry([b.dataset.retry], `Retry · PNR ${r ? r.pnr + " · " + r.last_name : ""}`);
});
$("stopAllBtn").addEventListener("click", () => {
  const n = lastRows.filter((r) => LIVE.includes(r.status) || r.auto_at).length;
  sendStop({ all: true }, `Stop all ${n} waiting / running booking${n > 1 ? "s" : ""}? Their Chrome windows will close.`);
});
$("retryAllBtn").addEventListener("click", () => {
  const ids = lastRows.filter((r) => !r.leader && needsRetry(r)).map((r) => r.id);
  if (ids.length) sendRetry(ids, `Retry all failed · ${ids.length} booking${ids.length > 1 ? "s" : ""}`);
});

// ---- Live status ----
let lastJson = "", lastActive = null;
async function refresh() {
  let data;
  try { data = await (await fetch("/api/status?kind=" + KIND)).json(); } catch { return; }
  const rows = data.rows;
  lastRows = rows;
  // Clear (X): clear panna mudinja rows illana click aagaadhu
  $("clearBtn").disabled = !rows.some((r) => ["done", "not_available", "closed", "error", "stopped"].includes(r.status) && !r.auto_at);
  const nFail = rows.filter((r) => !r.leader && needsRetry(r)).length;
  $("retryAllBtn").hidden = !nFail;
  $("retryAllBtn").querySelector("span").textContent = `Retry all failed (${nFail})`;
  const nLive = rows.filter((r) => LIVE.includes(r.status) || r.auto_at).length;
  $("stopAllBtn").hidden = !nLive;
  $("stopAllBtn").querySelector("span").textContent = `Stop all (${nLive})`;
  const count = (s) => rows.filter((r) => s.includes(r.status)).length;
  const done = count(["done"]), na = count(["not_available"]), err = count(["error", "closed", "stopped"]);
  const finished = done + na + err;
  $("sTotal").textContent = rows.length; $("sDone").textContent = done; $("sNa").textContent = na; $("sErr").textContent = err;
  const pct = rows.length ? Math.round(finished / rows.length * 100) : 0;
  $("bar").style.width = pct + "%"; $("pct").textContent = pct + "%";
  const active = rows.find((r) => ["running", "manual", "downloading"].includes(r.status));
  const nActive = rows.filter((r) => ["running", "manual", "downloading"].includes(r.status)).length;
  $("nowRunning").textContent = active ? (nActive > 1 ? `Processing ${nActive} bookings` : `Processing ${active.pnr}`)
    : data.other ? `Waiting — ${data.other.page} is busy`
    : (rows.length && finished === rows.length
        ? (rows.some((r) => r.auto_at) ? `${rows.filter((r) => r.auto_at).length} waiting` : "")   // ellaam mudinjaa badge illa (All done kaattaadhu)
        : "");
  $("empty").style.display = rows.length ? "none" : "flex";
  $("list").style.display = $("qhead").style.display = rows.length ? "" : "none";

  document.querySelectorAll(".stat[data-f]").forEach((el) => el.classList.toggle("on", el.dataset.f === filter));
  const shown = rows.map((r, i) => ({ r, i })).filter(({ r }) => (!FILTERS[filter] || FILTERS[filter].includes(r.status))
    && searchMatch(qSearch, r.pnr, r.last_name, r.first_name, `${r.first_name || ""} ${r.last_name || ""}`, r.phone, r.sector));
  $("qsNote").hidden = !qSearch;
  $("qsNote").innerHTML = qSearch ? `Showing <b>${shown.length}</b> of ${rows.length} for “${esc(qSearch)}”` : "";
  const fname = document.querySelector(`.stat[data-f="${filter}"] .l`);
  $("fnote").classList.toggle("show", filter !== "all");
  $("ftext").textContent = filter !== "all" ? `Showing ${shown.length} ${fname ? fname.textContent : ""}` : "";

  WHY_ROWS = Object.fromEntries(rows.map((r) => [r.id, r]));
  const json = filter + "|" + qSearch + JSON.stringify(rows);
  if (json === lastJson) return;
  lastJson = json;
  $("rows").innerHTML = (qSearch && rows.length && !shown.length)
    ? `<div class="nomatch">No booking matches “${esc(qSearch)}”.</div>`
    : (filter !== "all" && rows.length && !shown.length)
    ? `<div class="nomatch">No ${esc(fname ? fname.textContent : "")} bookings. <a href="#" onclick="setFilter('all');return false">Show all</a></div>`
    : shown.map(({ r, i }) => `
    <div id="r-${r.id}" class="qrow s-${r.status}${active && active.id === r.id ? " active" : ""}${QOPEN.has(r.id) ? " open" : ""}">
      <span class="idx">${i + 1}</span>
      <span class="mono">${esc(r.pnr) || "—"}</span>
      <span class="pax">${r.first_name ? esc(r.first_name) + " " : ""}${esc(r.last_name) || "—"}</span>
      <span class="sec">${sectorHtml(r)}</span>
      <span class="st">
        <span class="stline">${whyText(r) ? `<button type="button" class="pill ${r.status} why" data-why="${r.id}" title="Click to see why">${esc(r.label || LABEL[r.status] || r.status)}<svg class="wi" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg></button>` : `<span class="pill ${r.status}" title="${esc(r.label || LABEL[r.status] || r.status)}">${esc(okCheckin(r) ? "Success" : (r.label || LABEL[r.status] || r.status))}</span>`}
          ${!r.leader && needsRetry(r) ? `<button type="button" class="rbtn" data-retry="${r.id}" title="Try this booking again">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>Retry</button>` : ""}
          ${!r.leader && (LIVE.includes(r.status) || r.auto_at) ? `<button type="button" class="rbtn stop" data-stop="${r.id}" title="Stop this booking">
            <svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>Stop</button>` : ""}</span></span>
      <button type="button" class="qtoggle" aria-expanded="${QOPEN.has(r.id)}" title="${QOPEN.has(r.id) ? "Hide details" : "Show details"}" aria-label="Details"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="qdet">
        <div class="qinfo">${KIND === "checkin" ? contactHtml(r) : ""}</div>
        <div class="qnotes">${r.message && !legsHtml(r) && !okCheckin(r) ? `<span class="msg">${esc(r.message)}</span>` : ""}${r.auto ? `<span class="auto" title="Settings → Automatic Time Setup"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg>${esc(r.auto)}</span>` : ""}</div>
        ${stepsHtml(r)}
        ${legsHtml(r)}
        ${filesHtml(r)}
        ${(r.journeys || []).length ? `<div class="jlist">${r.journeys.map(journeyHtml).join("")}</div>` : ""}
      </div>
    </div>`).join("");
  // Processing aagura row-ah list-kulla mattum scroll panni kaattum
  if (active && active.id !== lastActive) {
    const tr = document.getElementById("r-" + active.id);
    if (tr) tr.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  lastActive = active ? active.id : null;
}
refresh();
setInterval(refresh, 2000);
</script>
</body>
</html>"""


def _flow(*steps: str) -> str:
    return "".join(f"<span><b>{i}</b>{s}</span>" for i, s in enumerate(steps, start=1))


PAGES = {
    "bp": {
        "TITLE": "Boarding Pass Download",
        "HEADING": "Boarding Pass Download",
        "UPLOAD_SUB": "Columns <b>PNR</b>, <b>First Name</b>, <b>Last Name</b> and <b>Sector</b> (e.g. BLR-HYD). "
                      "One row per passenger: each row gets its own boarding pass, or <b>Not Available</b> if that "
                      "passenger has no Download Boarding Pass link.",
        "START_LABEL": "Verify & Download",
        # Queue header buttons: (folder key, label, colour class, tooltip)
        "PICKS": [],
        "SINGLE_TITLE": "Single Upload",
        "SINGLE_SUB": "One booking. Every passenger's boarding pass for the Sector you enter (e.g. BLR-HYD) is downloaded.",
        "DONE_LABEL": "Downloaded",
        "NA_LABEL": "Not Available",
        "ERR_LABEL": "Failed",
        "QUEUE_TITLE": "Download Queue",
        "EMPTY_TEXT": "Upload an Excel file to start downloading boarding passes.",
        "LABELS": {"queued": "Queued", "running": "Opening booking", "manual": "Action needed",
                   "downloading": "Downloading", "done": "Success",
                   "not_available": "Not Available Boarding Pass", "error": "Failed"},
    },
    "checkin": {
        "TITLE": "Web Checkin",
        "HEADING": "Web Checkin",
        "UPLOAD_SUB": "Columns <b>PNR</b>, <b>First Name</b>, <b>Last Name</b>, <b>Sector</b> (e.g. BLR-HYD), <b>Phone Number</b> "
                      "and <b>Email ID</b>. Web check-in is done for that sector, and Phone / Email are "
                      "filled on IndiGo's Passenger Details page.",
        "START_LABEL": "Verify & Checkin",
        "PICKS": [],
        "SINGLE_TITLE": "Single Upload",
        "SINGLE_SUB": "One booking. Web check-in is done for the Sector you enter (e.g. BLR-HYD). "
                      "Phone Number and Email ID are filled on IndiGo's Passenger Details page.",
        "DONE_LABEL": "Available",
        "NA_LABEL": "Opens Later",
        "ERR_LABEL": "Closed / Failed",
        "QUEUE_TITLE": "Check-in Queue",
        "EMPTY_TEXT": "Upload an Excel file to check web check-in status.",
        "LABELS": {"queued": "Queued", "running": "Opening booking", "manual": "Action needed",
                   "downloading": "Checking status", "done": "Check-in Clicked",
                   "not_available": "Opens Later", "closed": "Checkin Closed", "error": "Failed"},
    },
}


_FOLDER_ICON = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
                'stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 '
                '1-2-2z"/><path d="M12 11v5m0-5-2 2m2-2 2 2"/></svg>')


def _pick_buttons(picks: list) -> str:
    return " ".join(
        f'<button class="pickbtn {cls}" data-folder="{key}" data-name="{_esc(label)}" type="button" '
        f'title="{_esc(tip)}">{_FOLDER_ICON} {_esc(label)}</button>' for key, label, cls, tip in picks)


def render_page(kind: str) -> str:
    cfg = PAGES[kind]
    html = PAGE
    for key, value in cfg.items():
        if key == "PICKS":
            value = _pick_buttons(value)
        html = html.replace("{{%s}}" % key, json.dumps(value) if key == "LABELS" else value)
    html = html.replace("{{OK_CHECKIN}}", json.dumps(sorted(SUCCESS_CHECKIN_LABELS)))
    html = html.replace("{{LOGO}}", PAGE_LOGOS.get(kind, ""))
    return (html.replace("{{KIND}}", kind)
                .replace("{{BP_ACTIVE}}", "on" if kind == "bp" else "")
                .replace("{{CI_ACTIVE}}", "on" if kind == "checkin" else "")
                .replace("{{DRIVE_CLASS}}", "hide" if kind == "checkin" else "")
                # Header-la chinnadhaa: "My Drive\Boarding Pass" (full path tooltip-la)
                .replace("{{SAVE_DIR_SHORT}}", _esc(os.sep.join(bp.SAVE_DIR.split(os.sep)[-2:])))
                .replace("{{SAVE_DIR}}", _esc(bp.SAVE_DIR)))


HOME = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>IndiGo Automation</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  :root { --text: var(--c-0f172a, #0f172a); --muted: var(--c-64748b, #64748b); --line: var(--c-e5e8f1, #e5e8f1); --accent: #4f46e5;
          --grad: linear-gradient(135deg, #4f46e5 0%, #6366f1 45%, #0ea5e9 100%); }
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px 16px;
    font-family: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--text);
    background:
      radial-gradient(700px 400px at 0% 0%, rgba(99, 102, 241, .12), transparent 60%),
      radial-gradient(700px 420px at 100% 100%, rgba(14, 165, 233, .12), transparent 60%),
      var(--c-f4f6fb, #f4f6fb);
  }
  .wrap { width: 100%; max-width: 860px; text-align: center; }
  .logo { width: 64px; height: 64px; border-radius: 18px; display: grid; place-items: center; margin: 0 auto 16px;
          background: var(--grad); box-shadow: 0 10px 26px rgba(79, 70, 229, .32); }
  .logo svg { width: 34px; height: 34px; color: #fff; transform: rotate(45deg); }
  h1 { margin: 0; font-size: 1.9rem; font-weight: 800; letter-spacing: -.02em; }
  p.lead { margin: 8px 0 32px; color: var(--muted); }
  .choices { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
  a.choice {
    display: flex; flex-direction: column; align-items: flex-start; gap: 10px; padding: 26px; border-radius: 20px;
    text-align: left; text-decoration: none; color: var(--text); background: var(--card, #fff); border: 1px solid var(--line);
    box-shadow: 0 1px 2px rgba(15, 23, 42, .04), 0 8px 24px rgba(15, 23, 42, .06); transition: .2s ease;
  }
  a.choice:hover { transform: translateY(-3px); border-color: var(--c-c7cdf9, #c7cdf9); box-shadow: 0 16px 36px rgba(79, 70, 229, .16); }
  .ic { width: 52px; height: 52px; border-radius: 15px; display: grid; place-items: center; background: var(--grad); }
  .ic svg { width: 26px; height: 26px; color: #fff; }
  .choice b { font-size: 1.2rem; font-weight: 800; }
  .choice span { color: var(--muted); font-size: .9rem; line-height: 1.5; }
  .go { margin-top: 6px; font-weight: 700; color: var(--accent); font-size: .9rem; }
  @media (max-width: 640px) { .choices { grid-template-columns: minmax(0, 1fr); } h1 { font-size: 1.5rem; } }
</style>
</head>
<body>
<div class="wrap">
  <div class="logo"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg></div>
  <h1>IndiGo Automation</h1>
  <p class="lead">Choose what you want to do.</p>
  <div class="choices">
    <a class="choice" href="/web-checkin">
      <div class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg></div>
      <b>Web Checkin</b>
      <span>Upload PNR and Last Name. See if web check-in is available, when it opens, or closed.</span>
      <span class="go">Open Web Checkin →</span>
    </a>
    <a class="choice" href="/boarding-pass">
      <div class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg></div>
      <b>Boarding Pass Download</b>
      <span>Upload PNR and Last Name. Every passenger's boarding pass is saved to Drive.</span>
      <span class="go">Open Boarding Pass Download →</span>
    </a>
  </div>
</div>
</body>
</html>"""


PORT = 5000


def _port_busy(port: int) -> bool:
    """Port-la yaaraavadhu already listen pannraangalaa (pazhaya server / adhoda Chrome)."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _orphan_automation_chrome() -> list:
    """Pazhaya web.py run open panna automation Chrome (--kiosk-printing + AutomationControlled), adhoda
    parent (web.py / chromedriver) close aagiduchu. Unga normal Chrome-ai edukkaadhu."""
    try:
        import psutil
    except ImportError:
        return []
    found = []
    for p in psutil.process_iter(["pid", "ppid", "name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() != "chrome.exe":
                continue
            cmd = " ".join(p.info["cmdline"] or [])
            if ("--kiosk-printing" in cmd and "AutomationControlled" in cmd and "--type=" not in cmd
                    and not psutil.pid_exists(p.info["ppid"])):
                found.append(p)
        except Exception:
            continue
    return found


def _port_holder(port: int) -> str:
    """Port-ai yaar pidichirukka-nu chinna vivaram (eg: 'web.py in D:\\...\\Boarding Pass')."""
    try:
        import psutil
        for c in psutil.net_connections("tcp"):
            if c.laddr and c.laddr.port == port and c.status == "LISTEN" and c.pid:
                p = psutil.Process(c.pid)
                args = " ".join(p.cmdline()[1:])
                where = p.cwd()
                return f"{p.name()} {args} (folder: {where})".strip()
    except Exception:
        pass
    return ""


def _stop_old_web_servers() -> int:
    """Indha folder-oda pazhaya `python web.py` (port 5000-la odittu irukkura) -> adhaiyum adhu open panna
    automation Chrome-aiyum nirutthum (pudhu run pazhaya server-ai replace pannum). Evlo-nu return."""
    try:
        import psutil
    except ImportError:
        return 0
    me = {os.getpid()}
    try:
        me |= {p.pid for p in psutil.Process().parents()}
    except Exception:
        pass
    here = os.path.dirname(os.path.abspath(__file__)).lower()
    stopped = 0
    for p in psutil.process_iter(["pid", "name", "cmdline", "cwd"]):
        try:
            if p.info["pid"] in me or "python" not in (p.info["name"] or "").lower():
                continue
            args = p.info["cmdline"] or []
            if not any(os.path.basename(a).lower() == "web.py" for a in args[1:]):
                continue
            if (p.info["cwd"] or "").lower() != here and not any(here in a.lower() for a in args):
                continue  # vera project-oda web.py -> thodaadhu
            print(f"  Pazhaya web.py server (PID {p.pid}) odittu irukku -> nirutthuren...")
            for child in p.children(recursive=True):  # adhu open panna Chrome / chromedriver
                child.kill()
            p.kill()
            stopped += 1
        except Exception:
            continue
    return stopped


def _close_orphan_automation_chrome() -> int:
    """Port-ai pidichirukkura orphan automation Chrome-ai (+ adhoda child processes) close. Evlo-nu return."""
    closed = 0
    for proc in _orphan_automation_chrome():
        try:
            print(f"  Leftover automation Chrome (PID {proc.pid}) close pannuren...")
            for child in proc.children(recursive=True):
                child.kill()
            proc.kill()
            closed += 1
        except Exception as e:
            print(f"  Close aagala (PID {proc.pid}): {e}")
    return closed


if __name__ == "__main__":
    if _port_busy(PORT) and (_stop_old_web_servers() + _close_orphan_automation_chrome()):
        for _ in range(10):  # port free aagura varaikkum
            time.sleep(0.5)
            if not _port_busy(PORT):
                break
    if _port_busy(PORT):
        # Vera program / vera folder-oda web.py port 5000-la -> adhai thodaama adutha free port-la start
        holder = _port_holder(PORT)
        free = next((p for p in range(PORT + 1, PORT + 20) if not _port_busy(p)), None)
        if free is None:
            print(f"\nPort {PORT} is used by {holder or 'another program'} and no free port was found nearby.")
            raise SystemExit(1)
        print(f"\nPort {PORT} is already used by {holder or 'another program'}.")
        print(f"This web.py starts on port {free} instead.")
        PORT = free
    os.makedirs(bp.SAVE_DIR, exist_ok=True)
    kept = load_rows()
    if kept:
        print(f"Queue: {kept} earlier booking(s) loaded (Clear finished removes them)")
    threading.Thread(target=_save_rows_loop, daemon=True, name="save-queue").start()
    threading.Thread(target=_heal_records_loop, daemon=True, name="records-heal").start()
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=auto_loop, daemon=True, name="auto-time-setup").start()
    threading.Thread(target=remember_folder, daemon=True, name="remember-boarding-passes").start()
    print(f"Boarding passes will be saved to: {bp.SAVE_DIR}")
    print(f"Open in browser:  http://127.0.0.1:{PORT}")
    print(f"  Web Checkin:            http://127.0.0.1:{PORT}/web-checkin")
    print(f"  Boarding Pass Download: http://127.0.0.1:{PORT}/boarding-pass")
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", PORT, web, threaded=True)
    # undetected-chromedriver Windows-la Chrome-ai close_fds=False-oda start pannum -> inheritable
    # handles ellaam Chrome-kku pogum. Server socket inherit aaga koodaadhu (illana server close aanaalum
    # Chrome port 5000-ai pidichu vechu page loading-laye nikkum).
    server.socket.set_inheritable(False)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
