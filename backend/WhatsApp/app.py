import difflib
import io
import json
import os
import sys
import re
import shutil
import uuid
from datetime import datetime

from flask import Flask, render_template, request, jsonify, send_file, send_from_directory, abort, redirect
from markupsafe import escape
from werkzeug.exceptions import HTTPException, NotFound
from werkzeug.utils import secure_filename
import openpyxl
import pymysql

import config
import db
import company as _company   # Company ID of the login (backend/company.py; db.py put backend on the path)
from matcher import (
    normalize_pdf_name,
    normalize_spnr,
    parse_boarding_pass_filename,
    parse_from_sector,
    clean_phone_str,
    last5_digits,
    format_whatsapp_phone,
    parse_excel_date,
)
from whatsapp_client import send_whatsapp_message, check_pdf_url, header_type
from gdrive_sync import sync_from_drive
import tunnel
from urllib.parse import quote
import bp_storage as _bp_storage   # backend/bp_storage.py: .env GOOGLE_DRIVE / SERVER

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
try:
    import sys as _tsys
    _troot = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _troot not in _tsys.path:
        _tsys.path.append(_troot)
    import theme
    theme.install(app)   # Settings -> 7. Theme (Light / Dark)
    import public_access
    public_access.protect(app)   # Internet Access: login needed from outside this PC
except Exception as _e:  # noqa: BLE001
    print(f"Theme not available ({_e})")


@app.before_request
def _wa_setup():
    config.apply_settings()   # Settings -> 6. WhatsApp Setup changes (checked every 3 sec)


@app.errorhandler(Exception)
def handle_any_error(exc):
    """Every /api/ error comes back as JSON {"error": "<readable reason>"} so the
    page can show what went wrong instead of a generic 'server error'."""
    if isinstance(exc, HTTPException):
        if not request.path.startswith("/api/"):
            return exc
        messages = {404: "Not found.", 405: "Method not allowed.",
                    413: "File is too large to upload."}
        return jsonify({"error": messages.get(exc.code, exc.description)}), exc.code
    app.logger.exception("Unhandled error on %s", request.path)
    message = friendly_error(exc)
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 500
    return (f"<h2 style='font-family:sans-serif;color:#be123c'>Error</h2>"
            f"<p style='font-family:sans-serif'>{escape(message)}</p>"
            f"<p style='font-family:sans-serif'><a href='javascript:location.reload()'>Retry</a></p>"), 500

os.makedirs(config.UPLOAD_FOLDER_EXCEL, exist_ok=True)
os.makedirs(config.UPLOAD_FOLDER_BOARDINGPASS, exist_ok=True)
os.makedirs(config.BOARDING_PASS_FOLDER, exist_ok=True)


def friendly_error(exc):
    """Turn technical exceptions into a message a user can act on."""
    text = str(exc)
    if isinstance(exc, pymysql.MySQLError) or "MySQL" in text:
        if "Access denied" in text:
            return "Database login failed - check MYSQL_USER / MYSQL_PASSWORD (XAMPP default: root, no password)."
        if any(k in text for k in ("Can't connect", "timed out", "2003", "Lost connection")):
            return ("Cannot connect to the MySQL database (127.0.0.1:3306). "
                    "Open the XAMPP Control Panel and Start MySQL.")
        return f"Database error: {text[:300]}"
    if isinstance(exc, PermissionError):
        return f"File access denied (is the file open in another program?): {exc.filename or text}"
    return f"{type(exc).__name__}: {text[:300]}"


def migrate_spnr_schema():
    """Creates / upgrades the WhatsApp tables in XAMPP MySQL (schema_mysql.sql, safe to re-run)."""
    db.init_db()


try:
    migrate_spnr_schema()
except Exception as _exc:  # DB down at start -> app still opens and shows a clear error
    print("!" * 60)
    print(" DATABASE ERROR at startup:", friendly_error(_exc))
    print("!" * 60)


def _co_wa(co=None):
    """Settings -> Clients -> WhatsApp Setup of this company (only the filled values) or {}."""
    try:
        import clients
        return clients.company_wa(co or _company.current()) or {}
    except Exception as e:  # noqa: BLE001
        print(f"[WhatsApp] company WhatsApp Setup not read ({e})")
        return {}


def _co_folders():
    """Every client's own Boarding Pass / Google Drive folder (PDFs are looked for there too)."""
    try:
        import clients
        return clients.all_wa_folders()
    except Exception:  # noqa: BLE001
        return []


def get_waas_mapping():
    config.apply_settings()
    own = _co_wa()   # company's own WhatsApp Setup wins over the common one
    if own.get("wa.map_id"):
        return own.get("wa.product") or config.DEFAULT_PRODUCT, own["wa.map_id"], config.DEFAULT_API_URL
    if own.get("wa.product"):
        mapping = db.query_one("SELECT ProductName, MappingID, APIURL FROM whatsappsender_accounts "
                               "WHERE ProductName=? ORDER BY CreatedDate DESC LIMIT 1", (own["wa.product"],))
        return (own["wa.product"], str((mapping or {}).get("MappingID") or config.DEFAULT_MAP_ID),
                (mapping or {}).get("APIURL") or config.DEFAULT_API_URL)
    if config.MAP_ID_FROM_SETTINGS:   # Settings -> 6. WhatsApp Setup wins
        return config.DEFAULT_PRODUCT, config.DEFAULT_MAP_ID, config.DEFAULT_API_URL
    mapping = db.query_one(
        "SELECT ProductName, MappingID, APIURL FROM whatsappsender_accounts "
        "WHERE ProductName=? ORDER BY CreatedDate DESC LIMIT 1",
        (config.DEFAULT_PRODUCT,),
    )
    if not mapping:
        return config.DEFAULT_PRODUCT, config.DEFAULT_MAP_ID, config.DEFAULT_API_URL
    return (
        mapping.get("ProductName") or config.DEFAULT_PRODUCT,
        str(mapping.get("MappingID") or config.DEFAULT_MAP_ID),
        mapping.get("APIURL") or config.DEFAULT_API_URL,
    )


def _loose_pdf_key(name):
    """PDF name key where space, underscore and hyphen are the same character (case-insensitive)."""
    return re.sub(r"[\s_\-]+", "_", (name or "").strip().lower())


_PNR_IN_PDF_RE = re.compile(r"_([A-Za-z0-9]{5,8})_[A-Za-z]{3}\.pdf$")


def _pnr_of(row):
    """PNR of a whatsappsender_history row: the saved SPNR, else taken from the PDF name
    ('Name_PNR_AMD.pdf' -> 'PNR')."""
    if row.get("SPNR"):
        return row["SPNR"]
    m = _PNR_IN_PDF_RE.search(row.get("PdfFileName") or "")
    return m.group(1).upper() if m else ""


# =============================================================================
# HELPER: SYNC BOARDING PASS FOLDER
# =============================================================================
def sync_boarding_pass_folder():
    """
    Scans the Boarding_Pass directory (and fallback upload folders) on disk.
    Registers any new PDF files into the database with their parsed metadata
    so that Excel filtration can instantly match against them.
    Also updates file paths if files were moved.
    """
    folders = [
        config.BOARDING_PASS_FOLDER,
        config.UPLOAD_FOLDER_BOARDINGPASS,
        config.GDRIVE_CACHE_FOLDER,
    ]
    # Check desktop Boarding Pass folder as well if present
    desktop_bp = os.path.expanduser(r"~\Desktop\Boarding Pass")
    if os.path.isdir(desktop_bp) and desktop_bp not in folders:
        folders.append(desktop_bp)

    # Google Drive for Desktop: main "My Drive\Boarding Pass" folder (created if missing)
    # plus the sibling "Boarding Pass" / "Boarding_Pass" folders that exist
    gdrive_main = config.get_gdrive_local_folder()
    if gdrive_main:
        try:
            os.makedirs(gdrive_main, exist_ok=True)
        except OSError as e:
            print(f"Could not create Google Drive folder '{gdrive_main}': {e}")
    for gdrive_folder in config.get_gdrive_local_folders() + _co_folders():
        if gdrive_folder not in folders:
            folders.append(gdrive_folder)
    # .env GOOGLE_DRIVE=False -> boarding passes are kept in backend/downloads/Server Boarding Pass
    if _bp_storage.LOCAL_DIR not in folders:
        folders.append(_bp_storage.LOCAL_DIR)

    added = 0
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        try:
            for fname in os.listdir(folder):
                # Any PDF name is accepted - the Excel "File Name" column decides
                # which PDF goes to which phone number.
                if not fname.lower().endswith(".pdf"):
                    continue
                parsed = parse_boarding_pass_filename(fname) or {}

                file_path = os.path.join(folder, fname)
                existing = db.query_one("SELECT Id, FilePath, IsSent FROM whatsappsender_pdfs WHERE FileName = ?", (fname,))
                if not existing:
                    db.execute(
                        "INSERT INTO whatsappsender_pdfs (FileName, FilePath, SPNR, Last5Digits, IsSent) "
                        "VALUES (?, ?, ?, ?, 0)",
                        (fname, file_path, parsed.get("spnr"), parsed.get("last5")),
                    )
                    added += 1
                else:
                    # Keep file path accurate
                    if existing.get("FilePath") != file_path and os.path.isfile(file_path):
                        db.execute("UPDATE whatsappsender_pdfs SET FilePath = ? WHERE Id = ?", (file_path, existing["Id"]))
        except Exception as e:
            print(f"Error scanning folder '{folder}': {e}")
    return added


# =============================================================================
# PAGE ROUTES
# =============================================================================
@app.route("/")
def dashboard_page():
    return render_template("dashboard.html", active="dashboard")


def _automation_module():
    """Project-level automation.py (imported further below; lazy fallback here)."""
    mod = globals().get("automation")
    if mod is None:
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            import automation as mod  # noqa: F811
        except Exception:  # noqa: BLE001
            return None
    return mod


@app.context_processor
def _inject_auto_locked():
    """Ellaa page-kkum (base.html switch): Automatic upload irundhaa Manual lock."""
    return {"auto_locked": _auto_locked()}


def _auto_locked():
    """True when a Web Checkin / Boarding Pass upload was Automatic -> Manual is off."""
    mod = _automation_module()
    if mod is None:
        return False
    try:
        return bool(mod.auto_whatsapp_view().get("locked"))
    except Exception as exc:  # noqa: BLE001
        print(f"Automatic status not available ({exc})")
        return False


@app.route("/send-message")
def send_message_page():
    locked = _auto_locked()
    if not locked:
        sync_boarding_pass_folder()
    product_name, map_id, _ = get_waas_mapping()
    return render_template(
        "send_message.html",
        active="send",
        auto_locked=locked,
        default_product=product_name,
        default_map_id=map_id,
        default_message_content=config.DEFAULT_MESSAGE_CONTENT,
        bp_folder_name=os.path.basename(config.BOARDING_PASS_FOLDER),
    )


@app.route("/history")
def history_page():
    return render_template("history.html", active="history")


@app.route("/mapping")
def mapping_page_redirect():
    """Mapping page removed as requested — redirects to Send Message."""
    return redirect("/send-message")


@app.route("/automatic")
def automatic_page_redirect():
    return redirect("/send-message?mode=auto")


@app.route("/api/auto/status")
def api_auto_status():
    """Automatic WhatsApp queue: rows + counts + lock (used by the Automatic view)."""
    mod = _automation_module()
    if mod is None:
        return jsonify(error="Automatic mode is not available on this computer.",
                       rows=[], counts={"total": 0, "success": 0, "pending": 0, "failed": 0},
                       locked=False, pending=0), 503
    try:
        return jsonify(mod.auto_whatsapp_view(_company.current()))
    except Exception as exc:  # noqa: BLE001
        print(f"/api/auto/status failed: {exc}")
        return jsonify(error="Could not read the automatic list from the database. Is MySQL (XAMPP) running?",
                       rows=[], counts={"total": 0, "success": 0, "pending": 0, "failed": 0},
                       locked=False, pending=0), 500


@app.post("/api/held/run")
def api_held_run():
    """All files-la "Save for later" (held) file -> Run: indha file-oda download aana boarding passes-ai
    WhatsApp-la ellaarukkum anuppum (WhatsApp mattum; Check-in / Download / Flown idhu pannaadhu)."""
    mod = _automation_module()
    if mod is None:
        return jsonify(error="Run is not available right now (database not connected)."), 503
    body = request.get_json(silent=True) or {}
    try:
        file_id = int(body.get("file_id") or 0)
    except (TypeError, ValueError):
        file_id = 0
    gate = mod.gate_state(file_id) if file_id else None
    if gate and "waas" in gate["gates"]:   # Step Run toggle ON: Run -> auto-send (10 sec-la) indha file Excels-ai anuppum
        err = mod.gate_order_error(gate, "waas") if "waas" not in gate["ran"] else ""
        if err:
            return jsonify(error=err), 409
        if "waas" not in gate["ran"] and not [n for n in mod.gate_excels(file_id)
                                              if os.path.isfile(os.path.join(config.SUCCESS_BP_FOLDER, n))]:
            return jsonify(error="No boarding pass is downloaded for this file yet. Press Run after the Boarding Pass "
                                 "download finishes."), 409
        got, err = mod.gate_claim(file_id, "waas", _company.current())
        if err:
            return jsonify(error=err), 409
        mod.log("waas", gate.get("FileName") or f"File #{file_id}", "Run Started",
                "WhatsApp Sender started from All files; the next steps follow at the set times", mode="auto-set")
        return jsonify(ok=True, message="Started · WhatsApp will be sent for this file in a few seconds")
    held = mod.held_state(file_id) if file_id else None
    if not held:
        return jsonify(error="This file is not saved for later any more."), 404
    st = held["state"]
    if not st["bp_excels"]:
        return jsonify(error="No boarding pass is downloaded for this file yet. Open Boarding Pass, choose this file "
                             "and press Run first." if "bp" not in st["ran"] else
                             "No boarding pass is downloaded for this file yet (download still running, or none "
                             "were available). Try again after the download finishes."), 400
    held, err = mod.held_claim(file_id, "waas", _company.current())
    if err:
        return jsonify(error=err), 409
    names = [n for n in st["bp_excels"] if os.path.isfile(os.path.join(config.SUCCESS_BP_FOLDER, n))]
    if not names:
        mod.held_unclaim(file_id, "waas")
        return jsonify(error="The boarding pass Excel of this file is not in the Success Download BP folder "
                             "(moved or already sent)."), 400
    mod.log("waas", held.get("FileName") or f"File #{file_id}", "Run Started",
            f"Sending WhatsApp for {len(names)} boarding pass Excel(s) (Run from All files)", mode="manual")

    def work():
        for name in names:
            try:
                _auto_waas_send(name, datetime.fromtimestamp(int(os.path.getmtime(
                    os.path.join(config.SUCCESS_BP_FOLDER, name)))))
            except Exception as e:  # noqa: BLE001
                _auto_waas_record(name, datetime.now(), "Failed", detail=str(e)[:500])
    _threading.Thread(target=work, daemon=True, name="held-waas").start()
    return jsonify(ok=True, message="Started · sending WhatsApp to everyone in this file")


# =============================================================================
# DASHBOARD API
# =============================================================================
@app.route("/api/dashboard/stats")
def api_dashboard_stats():
    sync_boarding_pass_folder()
    product_name, map_id, _ = get_waas_mapping()
    co = _company.current()
    total_sent = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_history WHERE Status='Success' AND CompanyId=?",
                              (co,))["c"]
    sent_today = db.query_one(
        "SELECT COUNT(*) AS c FROM whatsappsender_history "
        "WHERE Status='Success' AND DATE(SentDate) = CURDATE() AND CompanyId=?", (co,))["c"]
    total_boarding_passes = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_pdfs WHERE IsSent=0")["c"]
    total_boarding_passes_all = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_pdfs")["c"]
    total_batches = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_excel_uploads WHERE CompanyId=?", (co,))["c"]

    recent = db.query_all(
        "SELECT FirstName, LastName, PhoneNumber, PdfFileName, ProductName, Status, SentDate "
        "FROM whatsappsender_history WHERE CompanyId=? ORDER BY SentDate DESC LIMIT 10", (co,)
    )
    for r in recent:
        if r["SentDate"] and hasattr(r["SentDate"], "strftime"):
            r["SentDate"] = r["SentDate"].strftime("%d-%m-%Y %H:%M")
        elif r["SentDate"]:
            r["SentDate"] = str(r["SentDate"])[:16]

    return jsonify({
        "total_sent": total_sent,
        "sent_today": sent_today,
        "total_boarding_passes_available": total_boarding_passes,
        "total_boarding_passes_all": total_boarding_passes_all,
        "total_batches": total_batches,
        "default_product": product_name,
        "default_map_id": map_id,
        "recent": recent,
    })


# =============================================================================
# BOARDING PASS UPLOAD & SYNC API
# =============================================================================
@app.route("/api/boardingpass/count", methods=["GET"])
def api_boardingpass_count():
    sync_boarding_pass_folder()
    total = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_pdfs")["c"]
    available = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_pdfs WHERE IsSent=0")["c"]
    return jsonify({
        "total": total,
        "available": available,
        "folder": os.path.basename(config.BOARDING_PASS_FOLDER),
    })


@app.route("/api/boardingpass/list", methods=["GET"])
def api_boardingpass_list():
    """All boarding pass PDFs with sent status and who they were sent to.
    Rescans the folder first so newly uploaded/synced PDFs appear immediately."""
    sync_boarding_pass_folder()
    rows = db.query_all(
        "SELECT bp.Id, bp.FileName, bp.FilePath, bp.SPNR, "
        "       bp.Last5Digits, bp.IsSent, bp.UploadedDate, "
        "       sm.FirstName AS SentFirstName, sm.LastName AS SentLastName, "
        "       sm.PhoneNumber AS SentPhone, sm.Status AS SentStatus, sm.SentDate "
        "FROM whatsappsender_pdfs bp "
        # Best whatsappsender_history row per PDF (Success first, then latest)
        "LEFT JOIN whatsappsender_history sm ON sm.Id = ("
        "    SELECT s.Id FROM whatsappsender_history s WHERE s.PdfFileName = bp.FileName "
        "    ORDER BY CASE WHEN s.Status = 'Success' THEN 0 ELSE 1 END, s.SentDate DESC, s.Id DESC LIMIT 1) "
        # Latest activity first: just-sent PDFs (by sent time) and newly added PDFs (by upload time)
        "ORDER BY COALESCE(sm.SentDate, bp.UploadedDate) DESC, bp.Id DESC"
    )
    files = []
    for r in rows:
        if r["IsSent"]:
            status = "Sent"
        elif r.get("SentStatus") == "Failed":
            status = "Failed"
        else:
            status = "Pending"
        files.append({
            "id": r["Id"],
            "file_name": r["FileName"],
            "file_exists": bool(r["FilePath"]) and os.path.isfile(r["FilePath"]),
            "spnr": r.get("SPNR") or "",
            "last5": r["Last5Digits"],
            "uploaded_date": str(r["UploadedDate"])[:19] if r["UploadedDate"] else "",
            "status": status,
            "sent_to_name": " ".join(x for x in [r.get("SentFirstName"), r.get("SentLastName")] if x),
            "sent_to_phone": r.get("SentPhone") or "",
            "sent_date": str(r["SentDate"])[:19] if r.get("SentDate") else "",
        })
    return jsonify({
        "files": files,
        "total": len(files),
        "available": sum(1 for f in files if f["status"] != "Sent"),
        "sent": sum(1 for f in files if f["status"] == "Sent"),
    })


@app.route("/api/boardingpass/sync", methods=["POST"])
def api_boardingpass_sync():
    drive = sync_from_drive()
    added = sync_boarding_pass_folder()
    total = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_pdfs")["c"]
    available = db.query_one("SELECT COUNT(*) AS c FROM whatsappsender_pdfs WHERE IsSent=0")["c"]

    message = f"Boarding Pass folder synced ({added} new files indexed)."
    if drive["enabled"]:
        if drive["error"]:
            message = f"Google Drive sync failed: {drive['error']}. " + message
        else:
            message = f"Google Drive: {drive['downloaded']} file(s) downloaded. " + message
    return jsonify({
        "message": message,
        "drive_error": drive["error"],
        "added": added,
        "total": total,
        "available": available,
    })


@app.route("/api/boardingpass/upload", methods=["POST"])
def api_boardingpass_upload():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "No files received."}), 400

    added, skipped_duplicate, invalid_format = 0, [], []

    for f in files:
        # Folder upload: original per (spaces ok - Excel "File Name" column-oda match aaganum); path / thappu chars mattum remove
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", os.path.basename((f.filename or "").replace("\\", "/"))).strip().strip(".")
        if filename.lower().endswith("pdf") and not filename.lower().endswith(".pdf"):
            filename = ""
        if not filename or filename in (".pdf",):
            filename = secure_filename(f.filename or "")
        if not filename.lower().endswith(".pdf"):
            invalid_format.append(f.filename)
            continue

        parsed = parse_boarding_pass_filename(filename) or {}

        existing = db.query_one("SELECT Id FROM whatsappsender_pdfs WHERE FileName=?", (filename,))
        if existing:
            skipped_duplicate.append(filename)
            continue

        # Save directly to the company's Boarding Pass Folder (Settings -> Clients), else config.BOARDING_PASS_FOLDER
        own_folder = _co_wa().get("wa.bp_folder") or config.BOARDING_PASS_FOLDER
        try:
            os.makedirs(own_folder, exist_ok=True)
        except OSError:
            own_folder = config.BOARDING_PASS_FOLDER
        save_path = os.path.join(own_folder, filename)
        f.save(save_path)
        save_path = _bp_storage.after_save(save_path)   # .env GOOGLE_DRIVE / SERVER (backend/bp_storage.py)

        db.execute(
            "INSERT INTO whatsappsender_pdfs (FileName, FilePath, SPNR, Last5Digits, IsSent) "
            "VALUES (?, ?, ?, ?, 0)",
            (filename, save_path, parsed.get("spnr"), parsed.get("last5")),
        )
        added += 1

    return jsonify({
        "added": added,
        "skipped_duplicate": skipped_duplicate,
        "invalid_format": invalid_format,
    })


@app.route("/api/boardingpass/file/<path:filename>")
def api_boardingpass_file(filename):
    # 1) Exact name from the database (names may contain spaces etc. now).
    #    Safe: only paths the app itself indexed are served.
    bp = db.query_one("SELECT FileName, FilePath FROM whatsappsender_pdfs WHERE FileName = ?", (filename,))
    if bp and bp.get("FilePath") and os.path.isfile(bp["FilePath"]):
        return send_from_directory(os.path.dirname(bp["FilePath"]), os.path.basename(bp["FilePath"]))

    safe_name = secure_filename(filename)
    bp = db.query_one("SELECT FilePath FROM whatsappsender_pdfs WHERE FileName = ?", (safe_name,))
    if bp and bp.get("FilePath") and os.path.isfile(bp["FilePath"]):
        return send_from_directory(os.path.dirname(bp["FilePath"]), os.path.basename(bp["FilePath"]))

    # Check known folders
    for folder in [config.BOARDING_PASS_FOLDER, config.UPLOAD_FOLDER_BOARDINGPASS, config.GDRIVE_CACHE_FOLDER,
                   *config.get_gdrive_local_folders(), *_co_folders()]:
        full_path = os.path.join(folder, safe_name)
        if os.path.isfile(full_path):
            return send_from_directory(folder, safe_name)

    abort(404)


@app.route("/api/records/sent-pdf")
def api_records_sent_pdf():
    """Settings -> Records: WhatsApp-la anuppuna boarding pass PDF-ai view (PNR + per vachu history-la thedum)."""
    pnr = (request.args.get("pnr") or "").strip().upper()
    first = (request.args.get("first") or "").strip().upper()
    last = (request.args.get("last") or "").strip().upper()
    name = (request.args.get("pdf") or "").strip()
    co = _company.current()
    if not name and pnr:
        rows = db.query_all(
            "SELECT FirstName, LastName, PdfFileName FROM whatsappsender_history WHERE Status='Success' AND CompanyId=? "
            "AND (UPPER(SPNR)=? OR UPPER(PdfFileName) LIKE ?) ORDER BY SentDate DESC LIMIT 50",
            (co, pnr, f"%{pnr}%"))
        def score(r):
            fn, ln = (r.get("FirstName") or "").upper(), (r.get("LastName") or "").upper()
            return (ln == last) + (fn == first)
        best = max(rows, key=score) if rows else None
        name = (best or {}).get("PdfFileName") or ""
    if name:
        try:
            return api_boardingpass_file(name)
        except NotFound:
            pass
    return ("<div style='font:15px system-ui;padding:40px;text-align:center;color:#475569'>"
            "<b style='font-size:18px;color:#0f172a'>PDF not found</b><br><br>The boarding pass PDF sent on WhatsApp "
            "for this passenger is no longer on this PC (moved or deleted).</div>", 404)


# =============================================================================
# EXCEL UPLOAD + FILTER API
# =============================================================================
def _manual_blocked():
    """Automatic upload active -> Manual upload / send server-laiyum block (automatic sender header-oda varum)."""
    if request.headers.get("X-AeroPass-Auto") == "1":
        return None
    try:
        import sys as _s
        _s.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import automation as _auto
        if _auto.auto_locked():
            return jsonify({"error": "Manual is off — an Automatic upload is active."}), 403
    except Exception:  # noqa: BLE001 - DB down -> manual-ai block pannaadhu
        return None
    return None


@app.route("/api/excel/upload", methods=["POST"])
def api_excel_upload():
    blocked = _manual_blocked()
    if blocked:
        return blocked
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"error": "No Excel file received."}), 400

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in config.ALLOWED_EXCEL_EXT:
        return jsonify({"error": _excel_reason_ext(file.filename)}), 400

    unique_name = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
    save_path = os.path.join(config.UPLOAD_FOLDER_EXCEL, unique_name)
    file.save(save_path)
    return load_excel_batch(save_path, file.filename)


# -----------------------------------------------------------------------------
# "Waas Sent Success" folder: Excel goes here once all its messages are sent
# -----------------------------------------------------------------------------
BATCH_SOURCES_FILE = os.path.join(config.UPLOAD_FOLDER_EXCEL, "_batch_sources.json")


def _load_batch_sources():
    try:
        with open(BATCH_SOURCES_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save_batch_sources(sources):
    try:
        with open(BATCH_SOURCES_FILE, "w", encoding="utf-8") as fh:
            json.dump(sources, fh, indent=1)
    except OSError:
        app.logger.exception("Could not save %s", BATCH_SOURCES_FILE)


def remember_batch_source(batch_id, saved_path, display_name, origin_path=None):
    """Remembers which Excel file a batch came from (kept on disk, survives restarts)."""
    sources = _load_batch_sources()
    sources[str(batch_id)] = {"saved": saved_path, "name": display_name, "origin": origin_path}
    _save_batch_sources(sources)


def move_batch_excel_to_sent_success(batch_id):
    """Moves the batch's Excel into WAAS_SENT_SUCCESS_FOLDER. Returns the new file name or None.

    Picked from the Success Download BP folder -> the original file is moved out of that folder.
    Uploaded from PC -> the uploaded copy is moved (the PC's original can't be reached).
    """
    sources = _load_batch_sources()
    src = sources.get(str(batch_id))
    if not src:
        return None
    os.makedirs(config.WAAS_SENT_SUCCESS_FOLDER, exist_ok=True)

    name = os.path.basename(src.get("name") or "") or os.path.basename(src["saved"])
    dest = os.path.join(config.WAAS_SENT_SUCCESS_FOLDER, name)
    if os.path.exists(dest):   # same name already there -> add time so nothing is overwritten
        stem, ext = os.path.splitext(name)
        dest = os.path.join(config.WAAS_SENT_SUCCESS_FOLDER,
                            f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}")

    moved = False
    origin = src.get("origin")
    if origin and os.path.isfile(origin):
        try:
            shutil.move(origin, dest)
            moved = True
        except OSError:   # e.g. the Excel is open in Excel -> fall back to the uploaded copy
            app.logger.warning("Could not move %s (open in Excel?) - moving the uploaded copy", origin)
    if not moved and os.path.isfile(src["saved"]):
        try:
            shutil.move(src["saved"], dest)
            moved = True
        except OSError:
            app.logger.exception("Could not move %s to %s", src["saved"], dest)
    if not moved:
        return None

    sources.pop(str(batch_id), None)
    _save_batch_sources(sources)
    return os.path.basename(dest)


# -----------------------------------------------------------------------------
# "Success Download BP" folder: pick an Excel that is already on this PC
# -----------------------------------------------------------------------------
def _success_folder_path(rel=""):
    """Resolve a path inside SUCCESS_BP_FOLDER; refuses anything outside it."""
    root = os.path.realpath(config.SUCCESS_BP_FOLDER)
    target = os.path.realpath(os.path.join(root, rel or ""))
    if target != root and not target.startswith(root + os.sep):
        abort(400, description="Invalid path.")
    return root, target


def _file_company(name: str) -> str:
    """Company of a Success Download BP Excel (saved with its run mode by the Boarding Pass page). Old files -> TeSePr."""
    mod = _automation_module()
    try:
        run = (mod.file_run(name) if mod else None) or {}
    except Exception:  # noqa: BLE001
        run = {}
    return (run.get("company") or _company.ORG).upper()


@app.route("/api/excel/folder-files", methods=["GET"])
def api_excel_folder_files():
    """Lists sub-folders and Excel files in the Success Download BP folder (newest first)."""
    rel = request.args.get("path", "")
    root, target = _success_folder_path(rel)
    if not os.path.isdir(root):
        return jsonify({"error": f"Folder not found: {config.SUCCESS_BP_FOLDER}. "
                                 "Check the SUCCESS_BP_FOLDER setting."}), 404
    if not os.path.isdir(target):
        return jsonify({"error": f"Folder not found: {rel}"}), 404

    folders, files = [], []
    for entry in os.scandir(target):
        if entry.name.startswith(("~$", ".")):      # skip Excel lock files / hidden files
            continue
        st = entry.stat()
        item = {
            "name": entry.name,
            "path": os.path.relpath(entry.path, root).replace("\\", "/"),
            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%d-%m-%Y %I:%M %p"),
            "mtime": st.st_mtime,
        }
        if entry.is_dir():
            folders.append(item)
        elif os.path.splitext(entry.name)[1].lower() in config.ALLOWED_EXCEL_EXT:
            if _file_company(entry.name) != _company.current():
                continue   # another company's boarding pass Excel
            item["size_kb"] = max(1, round(st.st_size / 1024))
            files.append(item)
    folders.sort(key=lambda x: x["mtime"], reverse=True)
    files.sort(key=lambda x: x["mtime"], reverse=True)

    rel_now = "" if target == root else os.path.relpath(target, root).replace("\\", "/")
    parent = None
    if rel_now:
        parent = os.path.dirname(rel_now).replace("\\", "/")
    return jsonify({
        "root": config.SUCCESS_BP_FOLDER,
        "path": rel_now,
        "parent": parent,
        "folders": folders,
        "files": files,
    })


@app.route("/api/excel/from-folder", methods=["POST"])
def api_excel_from_folder():
    """Uploads an Excel from the Success Download BP folder, exactly like 'Bulk Excel'."""
    blocked = _manual_blocked()
    if blocked:
        return blocked
    body = request.get_json(silent=True) or {}
    rel = body.get("path", "")
    root, target = _success_folder_path(rel)
    if not os.path.isfile(target):
        return jsonify({"error": f"Excel file not found: {rel} (was it moved or deleted?)"}), 404
    name = os.path.basename(target)
    if os.path.splitext(name)[1].lower() not in config.ALLOWED_EXCEL_EXT:
        return jsonify({"error": "Only .xlsx files can be selected."}), 400

    # Work on a copy so the original file in the folder is never changed or locked
    save_path = os.path.join(config.UPLOAD_FOLDER_EXCEL, f"{uuid.uuid4().hex}_{secure_filename(name)}")
    try:
        shutil.copyfile(target, save_path)
    except PermissionError:
        return jsonify({"error": f"'{name}' is open in another program - close it and try again."}), 400
    # Automatic send (auto=True) -> Boarding Pass Excel already Records-la irukku; thirumba file-aa podaadhu
    return load_excel_batch(save_path, name, origin_path=target, record=not body.get("auto"))


def _record_upload(batch_id, display_name, rows):
    """Settings -> Records: WhatsApp page-la upload panna Excel (file + passengers, upload time)."""
    if globals().get("automation") is None:
        return
    try:
        automation.register_upload(display_name, "waas", f"wa{batch_id}", mode="manual", company=_company.current(), passengers=
                                   [(r["row_no"], r["spnr"] or _pnr_of({"PdfFileName": r.get("pdf_name") or ""}),
                                     r["first_name"], r["last_name"] or r["first_name"],
                                     r["sector_raw"] or "", r["phone"]) for r in rows])
    except Exception as e:  # noqa: BLE001 - Records illaama irundhaalum upload nadakkanum
        print(f"[records] WhatsApp upload not recorded ({e})")


def _excel_errors():
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import excel_errors
        return excel_errors
    except Exception:  # noqa: BLE001
        return None


def _excel_reason_ext(name):
    ee = _excel_errors()
    return (ee.ext_error(name, (".xlsx",)) if ee else "") or "Only .xlsx Excel files are allowed."


def _excel_reason_open(path, exc):
    ee = _excel_errors()
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        data = b""
    return ee.open_error(data, exc) if ee else f"This file could not be opened as an Excel workbook ({type(exc).__name__})."


def _excel_reason_empty(wb):
    ee = _excel_errors()
    return ee.empty_sheet_error(wb) if ee else "The Excel sheet is empty."


def load_excel_batch(save_path, display_name, origin_path=None, record=True):
    """Reads a saved Excel file and stores its rows as a new batch."""
    ext = os.path.splitext(display_name)[1].lower()
    if ext == ".xls":
        return jsonify({"error": "Old .xls format is not supported. Open the file in Excel and "
                                 "'Save As' → Excel Workbook (.xlsx), then upload again."}), 400
    try:
        # Read from memory so the saved file on disk is never left locked
        with open(save_path, "rb") as fh:
            wb = openpyxl.load_workbook(io.BytesIO(fh.read()), data_only=True)
        ws = wb.active
    except PermissionError:
        return jsonify({"error": "Could not read the Excel file - close it in Excel and upload again."}), 400
    except Exception as exc:
        return jsonify({"error": _excel_reason_open(save_path, exc)}), 400

    if ws.max_row < 2:
        reason = _excel_reason_empty(wb) if ws.max_row < 1 or not any(c.value for c in ws[1]) else \
            "Only the header row is in the Excel - add the passenger rows from row 2 and upload again."
        wb.close()
        return jsonify({"error": reason}), 400

    header_row = [str(c.value).strip().lower() if c.value else "" for c in ws[1]]
    all_rows = list(ws.iter_rows(min_row=2, values_only=True))
    wb.close()   # release the file so it isn't locked while the app runs

    def col_index(*names):
        for n in names:
            if n in header_row:
                return header_row.index(n)
        return None

    # "Passenger Name" (Success Download BP Excel) is used as the name when there is no First Name
    idx_first = col_index("first name", "firstname", "passenger name", "name")
    idx_last = col_index("last name", "lastname")
    idx_phone = col_index("phone number", "phone", "mobile", "mobile number")
    idx_file = col_index("file name", "filename", "file", "pdf", "pdf file", "pdf name",
                         "pdf file name", "document", "document name", "boarding pass")
    # Optional - stored for display / message variables only
    idx_spnr = col_index("spnr", "s pnr", "s.pnr", "s-pnr", "pnr")
    idx_sector = col_index("sector")
    idx_date = col_index("date", "travel date", "traveldate")

    # Matching rule: the PDF named in the "File Name" column is sent to the
    # "Phone Number" on the same row. Everything else is optional.
    missing = [name for name, idx in (("Phone Number", idx_phone), ("File Name", idx_file)) if idx is None]
    if missing:
        found = ", ".join(h for h in header_row if h) or "(no headers)"
        return jsonify({
            "error": f"Excel column missing: {', '.join(missing)}. "
                     "Required columns: Phone Number, File Name (First Name, Last Name, Sector, SPNR are optional). "
                     f"Columns found in row 1: {found}"
        }), 400

    def cell(row, idx):
        if idx is None or idx >= len(row) or row[idx] is None:
            return ""
        return str(row[idx]).strip()

    rows, skipped = [], []
    for row_no, row in enumerate(all_rows, start=2):
        if row is None or all(v is None or str(v).strip() == "" for v in row):
            continue
        first_name = cell(row, idx_first)
        last_name = cell(row, idx_last)
        phone = clean_phone_str(row[idx_phone]) if idx_phone < len(row) else ""
        raw_file = cell(row, idx_file)
        pdf_name = normalize_pdf_name(raw_file)
        spnr = normalize_spnr(cell(row, idx_spnr)) or None
        sector_raw = cell(row, idx_sector)
        travel_date = parse_excel_date(row[idx_date]) if idx_date is not None and idx_date < len(row) else None
        name = f"{first_name} {last_name}".strip()

        # Row-level checks - every problem is reported with its Excel row number
        problems = []
        wa_phone = format_whatsapp_phone(phone)
        if not phone:
            problems.append("Phone Number is empty")
        elif not (11 <= len(wa_phone) <= 15):
            problems.append(f"Phone Number '{phone}' is not valid (needs a 10-digit mobile number)")
        if not raw_file:
            problems.append("File Name is empty")
        if problems:
            skipped.append({"row": row_no, "name": name, "phone": phone, "file": raw_file,
                            "reason": " · ".join(problems)})
            continue

        rows.append({
            "row_no": row_no,
            "first_name": first_name,
            "last_name": last_name,
            "phone": phone,
            "pdf_name": pdf_name,
            "spnr": spnr,
            "sector_raw": sector_raw or None,
            "from_sector": parse_from_sector(sector_raw) or None,
            "travel_date": travel_date,
        })

    if not rows:
        return jsonify({
            "error": f"No valid rows in the Excel file - all {len(skipped)} row(s) have problems. "
                     "See the problem list below." if skipped else
                     "No data rows found in the Excel file (data must start from row 2).",
            "skipped_rows": skipped,
        }), 400

    batch_guid = str(uuid.uuid4())
    batch_id = db.execute(
        "INSERT INTO whatsappsender_excel_uploads (BatchGuid, FileName, TotalRecords, CompanyId) VALUES (?, ?, ?, ?)",
        (batch_guid, display_name, len(rows), _company.current()),
        return_id=True,
    )

    for r in rows:
        db.execute(
            "INSERT INTO whatsappsender_excel_rows (BatchId, RowNo, FirstName, LastName, PhoneNumber, PdfFileName, SPNR, "
            "                              Sector, FromSector, TravelDate) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (batch_id, r["row_no"], r["first_name"], r["last_name"], r["phone"], r["pdf_name"], r["spnr"],
             r["sector_raw"], r["from_sector"], r["travel_date"]),
        )

    remember_batch_source(batch_id, save_path, display_name, origin_path)
    if record:
        _record_upload(batch_id, display_name, rows)

    # Sync boarding pass folder now so counts and index are fresh
    sync_boarding_pass_folder()

    return jsonify({
        "batch_id": batch_id,
        "file_name": display_name,
        "total_records": len(rows),
        "skipped_rows": skipped,   # rows not loaded, each with its row number + reason
    })


@app.route("/api/excel/batch/<int:batch_id>/filter", methods=["POST"])
def api_excel_filter(batch_id):
    # 1. Pull new PDFs from Google Drive (if configured), then sync folders on disk
    sync_from_drive()
    sync_boarding_pass_folder()

    batch = db.query_one("SELECT * FROM whatsappsender_excel_uploads WHERE Id=?", (batch_id,))
    if not batch:
        return jsonify({"error": "Batch not found."}), 404

    records = db.query_all("SELECT * FROM whatsappsender_excel_rows WHERE BatchId=? ORDER BY Id", (batch_id,))
    matched_count = 0
    not_found, already_sent_files = [], []
    issues = []                 # one entry per Excel row that will NOT be sent, with the reason
    used_by_row = {}            # (BoardingPass Id, phone) -> Excel row that already took it
    all_pdf_names = None        # loaded lazily for "did you mean" suggestions

    def unmatch(rec):
        db.execute("UPDATE whatsappsender_excel_rows SET MatchedBoardingPassId=NULL, IsMatched=0 WHERE Id=?", (rec["Id"],))

    def add_issue(rec, reason):
        issues.append({
            "row": rec.get("RowNo"),
            "name": f"{rec.get('FirstName') or ''} {rec.get('LastName') or ''}".strip(),
            "phone": rec.get("PhoneNumber") or "",
            "file": rec.get("PdfFileName") or "",
            "reason": reason,
        })

    def last_success(file_name, phone=""):
        if phone:
            return db.query_one(
                "SELECT FirstName, LastName, PhoneNumber, SentDate FROM whatsappsender_history "
                "WHERE PdfFileName=? AND Status='Success' AND PhoneNumber=? ORDER BY SentDate DESC LIMIT 1",
                (file_name, phone))
        return db.query_one(
            "SELECT FirstName, LastName, PhoneNumber, SentDate FROM whatsappsender_history "
            "WHERE PdfFileName=? AND Status='Success' ORDER BY SentDate DESC LIMIT 1", (file_name,))

    def sent_info(file_name, phone=""):
        s = last_success(file_name, phone) or last_success(file_name)
        if not s:
            return "PDF is already marked as sent"
        who = f"{s.get('FirstName') or ''} {s.get('LastName') or ''}".strip() or "someone"
        when = str(s["SentDate"])[:16] if s.get("SentDate") else ""
        return f"PDF already sent to {who} ({s.get('PhoneNumber') or ''}) on {when}"

    for rec in records:
        clean_to = format_whatsapp_phone(rec["PhoneNumber"])
        pdf_name = normalize_pdf_name(rec.get("PdfFileName"))

        # Match rule: the PDF whose name is in this row's "File Name" column
        # (case-insensitive, ".pdf" optional in Excel) goes to this row's phone.
        if not pdf_name:
            add_issue(rec, "File Name is empty")
            unmatch(rec)
            continue

        bp = db.query_one(
            "SELECT * FROM whatsappsender_pdfs "
            "WHERE UPPER(TRIM(FileName))=? "
            "ORDER BY IsSent ASC, Id DESC LIMIT 1",
            (pdf_name.upper(),),
        )

        if not bp:
            # Space / underscore / hyphen count as the same character:
            # Excel "Gurunathan_V_BEHCWA_AMD.pdf" -> PDF "Gurunathan V_BEHCWA_AMD.pdf"
            if all_pdf_names is None:
                all_pdf_names = [r["FileName"] for r in db.query_all("SELECT FileName FROM whatsappsender_pdfs")]
            key = _loose_pdf_key(pdf_name)
            loose = sorted({n for n in all_pdf_names if _loose_pdf_key(n) == key})
            if len(loose) > 1:
                add_issue(rec, f"PDF '{pdf_name}' matches more than one file ({', '.join(loose)}) - "
                               "rename the Excel File Name to the exact PDF name")
                unmatch(rec)
                continue
            if len(loose) == 1:
                bp = db.query_one(
                    "SELECT * FROM whatsappsender_pdfs WHERE FileName=? ORDER BY IsSent ASC, Id DESC LIMIT 1",
                    (loose[0],),
                )

        if not bp:
            not_found.append(pdf_name)
            if all_pdf_names is None:
                all_pdf_names = [r["FileName"] for r in db.query_all("SELECT FileName FROM whatsappsender_pdfs")]
            close = difflib.get_close_matches(pdf_name.lower(), [n.lower() for n in all_pdf_names], n=1, cutoff=0.75)
            hint = ""
            if close:
                real = next(n for n in all_pdf_names if n.lower() == close[0])
                hint = f" - did you mean '{real}'?"
            add_issue(rec, f"PDF '{pdf_name}' not found in the Boarding Pass folder{hint}")
            unmatch(rec)
            continue

        # Verify file physically exists in the Boarding Pass folder
        if not bp["FilePath"] or not os.path.isfile(bp["FilePath"]):
            not_found.append(pdf_name)
            add_issue(rec, f"PDF '{bp['FileName']}' was deleted or moved from the folder")
            unmatch(rec)
            continue

        # Same PDF + same phone on two Excel rows -> once. (Same PDF, vera phone = OK: Corporate + Passenger number)
        if (bp["Id"], clean_to) in used_by_row:
            add_issue(rec, f"Same PDF and phone number are also on Excel row {used_by_row[(bp['Id'], clean_to)]} - "
                           "sent only once")
            unmatch(rec)
            continue

        # Strict de-duplication check:
        # If this recipient/phone was already sent this PDF file successfully, do not send again!
        already_sent = db.query_one(
            "SELECT Id FROM whatsappsender_history "
            "WHERE (PhoneNumber=? OR PhoneNumber=?) AND PdfFileName=? AND Status='Success' LIMIT 1",
            (rec["PhoneNumber"], clean_to, bp["FileName"]),
        )
        if already_sent:
            already_sent_files.append(bp["FileName"])
            db.execute("UPDATE whatsappsender_pdfs SET IsSent=1 WHERE Id=?", (bp["Id"],))
            add_issue(rec, sent_info(bp["FileName"], clean_to))
            if automation is not None and rec.get("SPNR") and rec.get("LastName"):
                automation.track(rec["SPNR"], rec.get("FirstName") or "", rec["LastName"], "waas", "Success",
                                 sent_info(bp["FileName"], clean_to).replace("PDF already sent", "Already sent"))
            unmatch(rec)
            continue

        db.execute(
            "UPDATE whatsappsender_excel_rows SET MatchedBoardingPassId=?, IsMatched=1 WHERE Id=?",
            (bp["Id"], rec["Id"]),
        )
        used_by_row[(bp["Id"], clean_to)] = rec.get("RowNo") or "?"
        matched_count += 1

    return jsonify({
        "total_excel_count": batch["TotalRecords"],
        "after_filter_count": matched_count,
        "not_found": not_found,                # File Name in Excel but no such PDF in the folder
        "already_sent": already_sent_files,    # PDF exists but was already sent
        "issues": issues,                      # every row that won't be sent + the exact reason
    })


@app.route("/api/excel/batch/<int:batch_id>/matched", methods=["GET"])
def api_excel_matched(batch_id):
    """
    Returns only passengers whose details matched an existing, unsent boarding pass PDF.
    """
    rows = db.query_all(
        "SELECT er.Id AS RecordId, er.RowNo, er.FirstName, er.LastName, er.PhoneNumber, er.SPNR, "
        "       bp.FileName AS DocumentName, er.Status "
        "FROM whatsappsender_excel_rows er "
        "JOIN whatsappsender_pdfs bp ON bp.Id = er.MatchedBoardingPassId "
        "WHERE er.BatchId = ? AND er.IsMatched = 1 "
        "ORDER BY er.Id ASC",
        (batch_id,),
    )
    return jsonify(rows)


@app.route("/api/manual/files", methods=["GET"])
def api_manual_files():
    """Send Message page "All files": indha company upload panna Excel files (puthusu modhal) + counts."""
    rows = db.query_all(
        "SELECT u.Id, u.FileName, u.UploadedDate, COUNT(er.Id) AS Total, "
        "       SUM(er.Status = 'Sent') AS Sent, SUM(er.Status = 'Failed') AS Failed "
        "FROM whatsappsender_excel_uploads u LEFT JOIN whatsappsender_excel_rows er ON er.BatchId = u.Id "
        "WHERE u.CompanyId = ? GROUP BY u.Id, u.FileName, u.UploadedDate ORDER BY u.Id DESC LIMIT 300",
        (_company.current(),))
    out = []
    for r in rows:
        at = r.get("UploadedDate")
        out.append({"id": r["Id"], "name": r.get("FileName") or f"File #{r['Id']}",
                    "at": at.strftime("%Y-%m-%dT%H:%M:%S") if hasattr(at, "strftime") else str(at or ""),
                    "total": int(r.get("Total") or 0), "sent": int(r.get("Sent") or 0), "failed": int(r.get("Failed") or 0)})
    return jsonify(files=out)


@app.route("/api/manual/files/<int:batch_id>", methods=["GET"])
def api_manual_file_rows(batch_id):
    """All files-la choose panna Excel: adhoda passengers + WhatsApp status (Boarding Pass Files table format)."""
    if not db.query_one("SELECT Id FROM whatsappsender_excel_uploads WHERE Id = ? AND CompanyId = ?",
                        (batch_id, _company.current())):
        return jsonify(error="This file was not found."), 404
    rows = db.query_all(
        "SELECT er.Id, er.FirstName, er.LastName, er.PhoneNumber, er.SPNR, er.PdfFileName, er.Status, er.IsMatched, "
        "       bp.FileName AS DocName, bp.FilePath, "
        "       (SELECT h.SentDate FROM whatsappsender_history h WHERE h.PdfFileName = bp.FileName "
        "        ORDER BY h.Id DESC LIMIT 1) AS SentDate "
        "FROM whatsappsender_excel_rows er LEFT JOIN whatsappsender_pdfs bp ON bp.Id = er.MatchedBoardingPassId "
        "WHERE er.BatchId = ? ORDER BY er.Id ASC", (batch_id,))
    files = []
    for r in rows:
        st = r.get("Status")
        status = "Sent" if st == "Sent" else "Failed" if st == "Failed" else "Pending" if r.get("IsMatched") else "NoPdf"
        sd = r.get("SentDate")
        name = r.get("DocName") or r.get("PdfFileName") or ""
        files.append({"id": r["Id"], "file_name": name,
                      "file_exists": bool(r.get("FilePath")) and os.path.isfile(r["FilePath"]),
                      "spnr": r.get("SPNR") or "", "last5": "", "status": status,
                      "sent_to_name": " ".join(x for x in [r.get("FirstName"), r.get("LastName")] if x),
                      "sent_to_phone": r.get("PhoneNumber") or "",
                      "sent_date": (sd.strftime("%Y-%m-%d %H:%M:%S") if hasattr(sd, "strftime") else str(sd or ""))
                                   if status in ("Sent", "Failed") else ""})
    return jsonify(files=files, total=len(files), available=sum(1 for f in files if f["status"] == "Pending"))


@app.route("/api/manual/files/<int:batch_id>/export", methods=["GET"])
def api_manual_file_export(batch_id):
    """All files-la choose panna Excel -> download (Web Checkin download button maadhiri)."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    up = db.query_one("SELECT Id, FileName FROM whatsappsender_excel_uploads WHERE Id = ? AND CompanyId = ?",
                      (batch_id, _company.current()))
    if not up:
        return jsonify(error="This file was not found."), 404
    files = api_manual_file_rows(batch_id).get_json().get("files") or []
    label = {"Sent": "Success", "Failed": "Failed", "Pending": "Pending", "NoPdf": "No PDF"}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "WhatsApp"
    head = ["S.No", "File Name", "Sent To", "Phone Number", "PNR", "Status", "Sent Date"]
    ws.append(head)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F766E")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    green, red, amber = Font(bold=True, color="15803D"), Font(bold=True, color="B91C1C"), Font(bold=True, color="B45309")
    for n, f in enumerate(files, start=1):
        sd = f.get("sent_date") or ""
        try:
            sd = datetime.strptime(sd, "%Y-%m-%d %H:%M:%S") if sd else ""
        except ValueError:
            pass
        ws.append([n, f.get("file_name") or "", f.get("sent_to_name") or "", f.get("sent_to_phone") or "",
                   f.get("spnr") or "", label.get(f.get("status"), f.get("status") or ""), sd])
        ws.cell(row=n + 1, column=6).font = green if f.get("status") == "Sent" else amber if f.get("status") == "Pending" else red
        ws.cell(row=n + 1, column=7).number_format = "DD-MM-YYYY HH:MM:SS"
    for col, width in enumerate([7, 45, 24, 16, 10, 11, 20], start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(head))}{len(files) + 1}"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    base = os.path.splitext(str(up.get("FileName") or ""))[0]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", base).strip().strip(".")[:80] or f"File_{batch_id}"
    return send_file(buf, as_attachment=True, download_name=f"WhatsApp_{name}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# =============================================================================
# SEND MESSAGE API
# =============================================================================
_SENDING = [0]   # /api/send odittu irukkura count (portal top bar green dot)


@app.before_request
def _send_started():
    if request.path == "/api/send" and request.method == "POST":
        _SENDING[0] += 1
        request.environ["ash.sending"] = True


@app.teardown_request
def _send_finished(_exc=None):
    if request.environ.get("ash.sending"):
        _SENDING[0] = max(0, _SENDING[0] - 1)


@app.route("/api/busy")
def api_busy():
    return jsonify(busy=_SENDING[0] > 0)


@app.route("/api/send", methods=["POST"])
def api_send():
    """
    Sends WhatsApp messages using the default WaaS credentials.
    """
    blocked = _manual_blocked()
    if blocked:
        return blocked
    data = request.get_json(force=True) or {}
    content = (data.get("content") or "").strip()
    if not content:
        content = config.DEFAULT_MESSAGE_CONTENT
    record_ids = data.get("record_ids") or []

    if not record_ids:
        return jsonify({"error": "Select at least one recipient."}), 400
    return jsonify(_send_records(record_ids, content))


def _single_check(data):
    """Single Upload: Name + Phone Number + File Name -> (info dict, None) illa (None, error text)."""
    name = " ".join(str(data.get("name") or "").split())[:120]
    phone_raw = str(data.get("phone") or "").strip()
    fname = str(data.get("file") or "").strip()
    if not name:
        return None, "Enter the passenger name."
    digits = re.sub(r"\D", "", phone_raw)
    to_phone = format_whatsapp_phone(phone_raw)
    if len(digits) < 10 or not (len(to_phone) == 12 and to_phone.startswith("91")):
        return None, "Enter a valid 10-digit mobile number."
    if not fname:
        return None, "Enter the boarding pass file name."
    sync_boarding_pass_folder()
    want = fname if fname.lower().endswith(".pdf") else fname + ".pdf"
    bp = db.query_one("SELECT Id, FileName, FilePath FROM whatsappsender_pdfs WHERE LOWER(FileName) = LOWER(?) "
                      "ORDER BY Id DESC LIMIT 1", (want,))
    if not bp:
        return None, f"File \"{want}\" was not found in the Boarding Pass folder. Check the file name."
    if not (bp.get("FilePath") and os.path.isfile(bp["FilePath"])):
        return None, f"File \"{bp['FileName']}\" is listed but missing on this PC. Sync the folder and try again."
    if db.query_one("SELECT Id FROM whatsappsender_history WHERE PdfFileName=? AND Status='Success' "
                    "AND (PhoneNumber=? OR PhoneNumber=?) LIMIT 1", (bp["FileName"], digits[-10:], to_phone)):
        return None, f"\"{bp['FileName']}\" was already sent to +{to_phone[:2]} {to_phone[2:]}."
    parts = name.split(" ")
    first, last = (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else (name, "")
    product_name, _map_id, _url = get_waas_mapping()
    return {"name": name, "first_name": first, "last_name": last, "phone": to_phone, "file": bp["FileName"],
            "bp_id": bp["Id"],
            "spnr": _pnr_of({"SPNR": (parse_boarding_pass_filename(bp["FileName"]) or {}).get("spnr"),
                             "PdfFileName": bp["FileName"]}) or None,
            "product": product_name}, None


@app.route("/api/boardingpass/contact")
def api_bp_contact():
    """WhatsApp Sender list -> Pending row 'Send': Boarding Pass page-la download pannumbodhu kudutha
    Name + Phone (bookings table) - indha PDF file-ku. Phone illana error."""
    fname = str(request.args.get("file") or "").strip()
    if not fname:
        return jsonify(error="File name is missing."), 400
    co = _company.current()
    q = ("SELECT name, mobile, pnr FROM bookings WHERE company_id = ? AND TRIM(COALESCE(mobile, '')) <> '' AND {} "
         "ORDER BY id DESC LIMIT 1")
    row = None
    try:
        row = db.query_one(q.format("LOWER(bp_file_name) = LOWER(?)"), (co, fname))
        if not row:   # file name maari irundhaa: PNR (Name_PNR_FROM.pdf) vechu
            pnr = _pnr_of({"SPNR": (parse_boarding_pass_filename(fname) or {}).get("spnr"), "PdfFileName": fname})
            if pnr:
                row = db.query_one(q.format("UPPER(pnr) = ?"), (co, str(pnr).upper()))
    except Exception as e:  # noqa: BLE001
        return jsonify(error=f"Could not read the Boarding Pass details ({e})."), 500
    digits = re.sub(r"\D", "", str((row or {}).get("mobile") or ""))[-10:]
    if not row or len(digits) != 10:
        return jsonify(error="No phone number was saved for this passenger on the Boarding Pass page. "
                             "Use Single Upload to send it."), 404
    return jsonify(ok=True, name=" ".join(str(row.get("name") or "").split()), phone=digits, pnr=row.get("pnr") or "", file=fname)


@app.route("/api/single/verify", methods=["POST"])
def api_single_verify():
    """Single Upload -> Verify & Send: details sari-yaa nu paarkkum (anuppaadhu)."""
    blocked = _manual_blocked()
    if blocked:
        return blocked
    info, err = _single_check(request.get_json(silent=True) or {})
    if err:
        return jsonify(error=err), 400
    return jsonify(ok=True, name=info["name"], phone=info["phone"], file=info["file"], product=info["product"])


@app.route("/api/single/send", methods=["POST"])
def api_single_send():
    """Single Upload -> Send: oru customer-ku WhatsApp (boarding pass PDF) anuppum. History / Records-la serum."""
    blocked = _manual_blocked()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    info, err = _single_check(data)
    if err:
        return jsonify(error=err), 400
    batch_id = db.execute(
        "INSERT INTO whatsappsender_excel_uploads (BatchGuid, FileName, TotalRecords, CompanyId) VALUES (?, ?, ?, ?)",
        (uuid.uuid4().hex, f"Single Upload - {info['name']}"[:250], 1, _company.current()), return_id=True)
    rid = db.execute(
        "INSERT INTO whatsappsender_excel_rows (BatchId, RowNo, FirstName, LastName, PhoneNumber, PdfFileName, SPNR) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (batch_id, 1, info["first_name"], info["last_name"], info["phone"][2:], info["file"], info["spnr"]), return_id=True)
    db.execute("UPDATE whatsappsender_excel_rows SET MatchedBoardingPassId=?, IsMatched=1 WHERE Id=?", (info["bp_id"], rid))
    # Settings -> Records: Single Upload-um oru file-aa (1 passenger) serum; WhatsApp status adhula theriyum
    sec = re.search(r"_([A-Za-z]{3})\.pdf$", info["file"], re.I)
    _record_upload(batch_id, f"Single Upload - {info['name']}"[:250], [{
        "row_no": 1, "spnr": info["spnr"] or "", "pdf_name": info["file"], "first_name": info["first_name"] or info["name"],
        "last_name": info["last_name"], "sector_raw": sec.group(1).upper() if sec else "", "phone": info["phone"][2:]}])
    _SENDING[0] += 1
    try:
        out = _send_records([rid], (data.get("content") or "").strip() or config.DEFAULT_MESSAGE_CONTENT)
    finally:
        _SENDING[0] -= 1
    d = (out.get("details") or [{}])[0]
    if d.get("status") != "Success":
        return jsonify(error=f"Not sent: {d.get('info') or d.get('status') or 'unknown error'}", **out), 502
    return jsonify(ok=True, message=f"WhatsApp sent to {info['name']} (+{info['phone'][:2]} {info['phone'][2:]}).", **out)


@app.route("/api/retry", methods=["POST"])
def api_retry():
    """Records page Retry (WhatsApp Failed passengers): andha passenger-oda kadaisi matched Excel row-ai thirumba anuppum."""
    data = request.get_json(silent=True) or {}
    co = _company.current()
    ids, missing = [], []
    for p in data.get("passengers") or []:
        pnr = str(p.get("pnr") or "").strip().upper()
        last = str(p.get("last_name") or "").strip()
        if not pnr or not last:
            continue
        row = db.query_one(
            "SELECT er.Id FROM whatsappsender_excel_rows er JOIN whatsappsender_excel_uploads u ON u.Id = er.BatchId "
            "WHERE UPPER(er.SPNR) = ? AND UPPER(er.LastName) = UPPER(?) AND er.MatchedBoardingPassId IS NOT NULL "
            "AND u.CompanyId = ? ORDER BY er.Id DESC LIMIT 1", (pnr, last, co))
        if row:
            ids.append(row["Id"])
        else:
            missing.append(f"{pnr} / {last}")
    if not ids:
        return jsonify(error="No boarding pass found to send again for "
                             + (", ".join(missing) or "these passengers")
                             + ". Download the boarding pass first, then retry."), 400
    out = _send_records(ids, (data.get("content") or "").strip() or config.DEFAULT_MESSAGE_CONTENT)
    out.update(ok=True, queued=len(ids), missing=missing)
    return jsonify(out)


def _send_records(record_ids, content):
    """Send Message page + Records Retry: indha Excel rows-ku WhatsApp anuppum -> result dict."""
    product_name, map_id, api_url = get_waas_mapping()

    success_count, failed_count, details = 0, 0, []
    no_header = header_type(map_id) == "none"   # Setup > Header = No header: PDF link check vendaam
    batch_results = {}   # BatchId -> {"ok": n, "failed": n} for this send

    # Public base URL WhatsApp uses to download PDFs:
    # 1) live auto-tunnel URL (fresh every start), else 2) PUBLIC_APP_URL,
    # else 3) the address the browser used to open this app when not localhost.
    public_base = tunnel.current_url() if config.AUTO_TUNNEL else ""
    if not public_base:
        public_base = (config.PUBLIC_APP_URL or "").rstrip("/")
    if not public_base:
        host = request.headers.get("X-Forwarded-Host") or request.host
        if host and not host.split(":")[0] in ("localhost", "127.0.0.1", "0.0.0.0"):
            scheme = request.headers.get("X-Forwarded-Proto") or request.scheme
            if "trycloudflare.com" in host:
                scheme = "https"
            public_base = f"{scheme}://{host}"

    for rid in record_ids:
        rec = db.query_one(
            "SELECT er.*, bp.FileName AS DocFileName, bp.FilePath AS DocFilePath, bp.Id AS BoardingPassId "
            "FROM whatsappsender_excel_rows er JOIN whatsappsender_pdfs bp ON bp.Id = er.MatchedBoardingPassId "
            "WHERE er.Id = ?",
            (rid,),
        )
        if not rec:
            continue

        # Format individual recipient phone
        to_phone = format_whatsapp_phone(rec["PhoneNumber"])

        # De-duplication: the same PDF is never sent twice to the SAME phone (a new phone number is fine)
        if db.query_one("SELECT Id FROM whatsappsender_history WHERE PdfFileName=? AND Status='Success' "
                        "AND (PhoneNumber=? OR PhoneNumber=?) LIMIT 1",
                        (rec["DocFileName"], rec["PhoneNumber"], to_phone)):
            details.append({"record_id": rid, "status": "Skipped (already sent)"})
            continue

        # Construct each passenger's own PDF URL. WhatsApp downloads the PDF from
        # this URL and delivers it to the customer as a PDF attachment.
        # (Previously this fell back to the sample PDF's folder on crm.tesepr.com,
        # where our local PDFs don't exist -> 404 -> message never delivered.)
        pdf_name = rec["DocFileName"]
        if public_base:
            header_url = f"{public_base}/api/boardingpass/file/{quote(pdf_name)}"
        elif config.BASE_MEDIA_URL:
            header_url = f"{config.BASE_MEDIA_URL.rstrip('/')}/{quote(pdf_name)}"
        else:
            header_url = None
        # .env SERVER on -> WhatsApp downloads the PDF from the server's https link (uploaded first if needed)
        if not no_header:
            header_url = _bp_storage.send_url(rec.get("DocFilePath"), pdf_name) or header_url

        pdf_error = None
        if no_header:
            pass
        elif not header_url:
            pdf_error = ("PDF not publicly reachable: set PUBLIC_APP_URL (or BASE_MEDIA_URL) "
                         "so WhatsApp can download the boarding pass PDF.")
        elif not config.DEMO_MODE:
            pdf_error = check_pdf_url(header_url)

        result = batch_results.setdefault(rec["BatchId"], {"ok": 0, "failed": 0})

        if pdf_error:
            db.execute("UPDATE whatsappsender_excel_rows SET Status='Failed' WHERE Id=?", (rid,))
            failed_count += 1
            result["failed"] += 1
            db.execute(
                "INSERT INTO whatsappsender_history (FirstName, LastName, PhoneNumber, Content, PdfFileName, ProductName, MappingID, Status, SPNR, CompanyId) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rec["FirstName"], rec["LastName"], to_phone, content,
                 pdf_name, product_name, map_id, "Failed", rec.get("SPNR"), _company.current()),
            )
            details.append({"record_id": rid, "to": to_phone, "pdf_file": pdf_name,
                            "status": "Failed", "info": pdf_error})
            _track_waas(rec, False, pdf_error)
            continue

        # Construct each passenger's personalized message content
        passenger_name = f"{rec['FirstName']} {rec['LastName']}".strip()
        travel_date = rec["TravelDate"]
        if travel_date and hasattr(travel_date, "strftime"):
            travel_date = travel_date.strftime("%Y-%m-%d")
        personalized_content = content
        if personalized_content:
            personalized_content = personalized_content.replace("{name}", passenger_name).replace("{Name}", passenger_name)
            personalized_content = personalized_content.replace("{first_name}", rec["FirstName"] or "").replace("{First_Name}", rec["FirstName"] or "")
            personalized_content = personalized_content.replace("{last_name}", rec["LastName"] or "").replace("{Last_Name}", rec["LastName"] or "")
            personalized_content = personalized_content.replace("{sector}", rec["Sector"] or "").replace("{Sector}", rec["Sector"] or "")
            personalized_content = personalized_content.replace("{date}", travel_date or "").replace("{Date}", travel_date or "")
            personalized_content = personalized_content.replace("{phone}", rec["PhoneNumber"] or "")

        ok, info = send_whatsapp_message(
            to_phone=to_phone,
            header_url=header_url,
            file_name=os.path.splitext(pdf_name)[0],
            message=personalized_content,
            api_url=api_url,
            map_id=map_id,
            product_name=product_name,
            # template-la {{1}}.. variables irundhaa idhu order-la pogum
            var_values=[passenger_name, rec.get("SPNR") or rec.get("PNR") or "", rec.get("Sector") or "",
                        travel_date or "", rec.get("PhoneNumber") or ""],
        )

        status = "Success" if ok else "Failed"

        if ok:
            db.execute("UPDATE whatsappsender_pdfs SET IsSent=1 WHERE Id=?", (rec["BoardingPassId"],))
            db.execute("UPDATE whatsappsender_excel_rows SET Status='Sent' WHERE Id=?", (rid,))
            success_count += 1
            result["ok"] += 1
        else:
            db.execute("UPDATE whatsappsender_excel_rows SET Status='Failed' WHERE Id=?", (rid,))
            failed_count += 1
            result["failed"] += 1

        db.execute(
            "INSERT INTO whatsappsender_history (FirstName, LastName, PhoneNumber, Content, PdfFileName, ProductName, MappingID, Status, SPNR, CompanyId) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rec["FirstName"], rec["LastName"], to_phone, personalized_content,
             rec["DocFileName"], product_name, map_id, status, rec.get("SPNR"), _company.current()),
        )
        _track_waas(rec, ok, info)
        details.append({
            "record_id": rid,
            "passenger": passenger_name,
            "to": to_phone,
            "pdf_file": rec["DocFileName"],
            "status": status,
            "info": info
        })

    # Excel fully sent (at least one success, no failures) -> move it to "Waas Sent Success"
    moved_excels = []
    for batch_id, result in batch_results.items():
        if result["ok"] and not result["failed"]:
            moved = move_batch_excel_to_sent_success(batch_id)
            if moved:
                moved_excels.append(moved)

    return {
        "success_count": success_count,
        "failed_count": failed_count,
        "details": details,
        "moved_excels": moved_excels,
    }


# =============================================================================
# HISTORY API
# =============================================================================
@app.route("/api/history", methods=["GET"])
def api_history():
    rows = db.query_all(
        "SELECT Id, FirstName, LastName, PhoneNumber, Content, PdfFileName, ProductName, MappingID AS MapId, "
        "       Status, SentDate, SPNR "
        "FROM whatsappsender_history WHERE CompanyId=? ORDER BY SentDate DESC", (_company.current(),)
    )
    for r in rows:
        r["PNR"] = _pnr_of(r)
        r.pop("SPNR", None)
        r["SentISO"] = ""
        if r["SentDate"] and hasattr(r["SentDate"], "strftime"):
            r["SentISO"] = r["SentDate"].strftime("%Y-%m-%dT%H:%M:%S")   # local time, for the time filter
            r["SentDate"] = r["SentDate"].strftime("%d-%m-%Y %H:%M:%S")
        elif r["SentDate"]:
            r["SentDate"] = str(r["SentDate"])[:19]
    _add_record_files(rows)
    return jsonify(rows)


def _add_record_files(rows: list) -> None:
    """History row -> andha PNR upload aana Records files (page-la 'All files' picker)."""
    mod = _automation_module()
    pnrs = sorted({r["PNR"] for r in rows if r.get("PNR")})
    for r in rows:
        r["Files"] = []
    if mod is None or not pnrs:
        return
    try:
        got = mod.run("SELECT DISTINCT p.PNR, f.FileId, f.FileName, f.UploadedAt "
                      "FROM settings_records_passengers p JOIN settings_records_files f ON f.FileId = p.FileId "
                      "ORDER BY f.FileId DESC", fetch=True) or []
    except Exception:  # noqa: BLE001
        return
    by_pnr: dict = {}
    for x in got:
        at = x.get("UploadedAt")
        by_pnr.setdefault(x["PNR"], []).append({
            "id": x["FileId"], "name": x.get("FileName") or "",
            "at": at.strftime("%Y-%m-%dT%H:%M:%S") if hasattr(at, "strftime") else str(at or "")})
    for r in rows:
        r["Files"] = by_pnr.get(r.get("PNR"), [])


@app.route("/api/history/export", methods=["POST"])
def api_history_export():
    """Excel of exactly the History rows shown on screen (ids sent by the page)."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    data = request.get_json(silent=True) or {}
    try:
        ids = sorted({int(i) for i in (data.get("ids") or [])})
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid row ids."}), 400
    if not ids:
        return jsonify({"error": "No rows to export - change the time range or search."}), 400
    range_text = str(data.get("range_text") or "")[:200]
    label = str(data.get("file_label") or "Export")[:60]

    rows = []
    for start in range(0, len(ids), 1000):   # keep each IN (...) list a reasonable size
        chunk = ids[start:start + 1000]
        rows += db.query_all(
            "SELECT Id, FirstName, LastName, PhoneNumber, PdfFileName, ProductName, Status, SentDate, SPNR "
            f"FROM whatsappsender_history WHERE Id IN ({','.join('?' * len(chunk))})",
            tuple(chunk),
        )
    rows.sort(key=lambda r: (r["SentDate"] or datetime.min, r["Id"]), reverse=True)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "History"
    head = ["S.No", "First Name", "Last Name", "Phone Number", "PNR", "PDF File", "Product", "Status", "Sent Date"]
    ws.append(head)
    header_fill = PatternFill("solid", fgColor="0F766E")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    green, red = Font(bold=True, color="15803D"), Font(bold=True, color="B91C1C")
    success = 0
    for n, r in enumerate(rows, start=1):
        ws.append([n, r["FirstName"] or "", r["LastName"] or "", r["PhoneNumber"] or "", _pnr_of(r),
                   r["PdfFileName"] or "", r["ProductName"] or "", r["Status"] or "", r["SentDate"]])
        status_cell = ws.cell(row=n + 1, column=8)
        status_cell.font = green if r["Status"] == "Success" else red
        ws.cell(row=n + 1, column=9).number_format = "DD-MM-YYYY HH:MM:SS"
        success += r["Status"] == "Success"

    for col, width in enumerate([7, 22, 18, 16, 10, 45, 18, 11, 20], start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(head))}{len(rows) + 1}"

    summary = wb.create_sheet("Summary")
    for item in (("Time range", range_text), ("Total", len(rows)), ("Success", success),
                 ("Failed", len(rows) - success),
                 ("Downloaded on", datetime.now().strftime("%d-%m-%Y %H:%M:%S"))):
        summary.append(item)
    for cell in summary["A"]:
        cell.font = Font(bold=True)
    summary.column_dimensions["A"].width = 16
    summary.column_dimensions["B"].width = 45

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(
        buf, as_attachment=True,
        download_name=f"WhatsApp_History_{secure_filename(label) or 'Export'}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =============================================================================
# AUTOMATIC TIME SETUP (portal Settings): WhatsApp auto-send
#   New Excel in "Success Download BP" (= boarding passes downloaded) -> after the
#   configured minutes -> load + match + send, exactly like the Send Message page.
#   Each Excel is handled once (MySQL table whatsappsender_automatic_files); results in Settings -> Records.
# =============================================================================
import sys as _sys
import threading as _threading
import time as _time

_sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import automation
except Exception as _e:  # noqa: BLE001
    automation = None
    print(f"Automatic Time Setup not available ({_e})")

AUTO_WAAS_TICK_SECONDS = 10   # every 10 sec: new boarding pass -> WhatsApp quickly


def _track_waas(rec, ok, info):
    """Settings -> Records: indha passenger WaaS Success / Failed (+ reason). PNR = Excel SPNR / PNR column."""
    # PNR: Excel SPNR, illana PDF name-la irundhu ('Name_PNR_AMD.pdf'); oru-vaarthai per -> adhuve Last Name
    pnr = _pnr_of({"SPNR": rec.get("SPNR"), "PdfFileName": rec.get("DocFileName") or rec.get("PdfFileName") or ""})
    last = rec.get("LastName") or rec.get("FirstName") or ""
    if automation is None or not pnr or not last:
        return
    first = rec.get("FirstName") or ""
    if first.upper().endswith(" " + last.upper()):  # 'Passenger Name' column-la full per vandhaa
        first = ""
    to = format_whatsapp_phone(rec.get("PhoneNumber") or "")
    automation.track(pnr, first, last, "waas", "Success" if ok else "Failed",
                     f"Sent to {to}: {rec.get('DocFileName') or ''}" if ok else str(info or "Send failed"))


def _waas_mode(name):
    """Records badge: Set Time-la anuppunadhaa, illa Default Time-aa."""
    run = automation.file_run(name)
    return "auto-set" if (run or {}).get("times") else "auto-default"


def _auto_waas_record(name, file_time, status, sent=0, failed=0, detail="", quiet=False):
    automation.run(
        "INSERT INTO whatsappsender_automatic_files (FileName, FileTime, Status, SentCount, FailedCount, Detail) "
        "VALUES (?, ?, ?, ?, ?, ?)", (name, file_time, status, sent, failed, detail[:1000]))
    if quiet:  # ellaa boarding pass-um munnaadiye anuppiyaachu -> Records / console-la note podaadhu
        return
    action = {"Sent": "Sent", "Partly Sent": "Partly Sent", "Nothing To Send": "Nothing To Send"}.get(status, "Send Failed")
    automation.log("waas", name, action, detail, mode=_waas_mode(name))


def _auto_waas_send(name, file_time):
    """Sends one Success Download BP Excel through the app's own API (same checks as the Send page)."""
    client = app.test_client()
    co_hdr = {"X-Ash-Company": _file_company(name)}   # the booking's company (history, records)
    r = client.post("/api/excel/from-folder", json={"path": name, "auto": True}, headers={"X-AeroPass-Auto": "1", **co_hdr})
    data = r.get_json(silent=True) or {}
    if r.status_code != 200:
        err = data.get("error") or f"HTTP {r.status_code}"
        if "open in another program" in err:
            return  # Excel open-la irukku -> adutha round-la thirumba try
        _auto_waas_record(name, file_time, "Failed", detail=err)
        return
    batch_id = data["batch_id"]
    f = client.post(f"/api/excel/batch/{batch_id}/filter", headers=co_hdr).get_json(silent=True) or {}
    matched = client.get(f"/api/excel/batch/{batch_id}/matched", headers=co_hdr).get_json(silent=True) or []
    ids = [m["RecordId"] for m in matched]
    issues = f.get("issues") or []
    skipped = "; ".join(f"row {i.get('row')}: {i.get('reason')}" for i in issues[:3]) + \
        (f" (+{len(issues) - 3} more)" if len(issues) > 3 else "")
    if not ids:
        # Ellaa rows-um "already sent" -> idhu thappu illa (munnaadiye anuppiyaachu); amaidhiyaa skip
        already = bool(issues) and all("already sent" in str(i.get("reason", "")).lower() for i in issues)
        _auto_waas_record(name, file_time, "Nothing To Send", quiet=already,
                          detail=skipped or "No passenger in this Excel matched an unsent boarding pass PDF")
        return
    automation.log("waas", name, "Started", mode=_waas_mode(name),
                   detail=f"Boarding passes downloaded {file_time:%d %b %Y, %I:%M %p}; sending WhatsApp now")
    res = client.post("/api/send", json={"content": "", "record_ids": ids}, headers={"X-AeroPass-Auto": "1", **co_hdr}).get_json(silent=True) or {}
    ok, bad = res.get("success_count", 0), res.get("failed_count", 0)
    errors = "; ".join(f"{d.get('passenger')}: {d.get('info')}" for d in res.get("details") or []
                       if d.get("status") != "Success")[:400]
    detail = f"{ok} sent, {bad} failed" + (f" — {errors}" if errors else "") + (f" | Skipped: {skipped}" if skipped else "")
    _auto_waas_record(name, file_time, "Sent" if ok and not bad else "Partly Sent" if ok else "Failed", ok, bad, detail)


def _auto_waas_tick():
    s = automation.settings()
    global_on = automation.on(s, "waas")
    folder = config.SUCCESS_BP_FOLDER
    if not os.path.isdir(folder):
        return
    try:
        since = datetime.strptime(s.get("waas.enabled_at") or "", "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        since = _time.time()
    now = _time.time()
    for name in sorted(os.listdir(folder), key=lambda n: os.path.getmtime(os.path.join(folder, n))):
        path = os.path.join(folder, name)
        if not name.lower().endswith(".xlsx") or name.startswith(("~$", ".")) or not os.path.isfile(path):
            continue
        mtime = os.path.getmtime(path)
        # Boarding Pass page-la Manual / Automatic: Manual -> anuppa koodaadhu; Automatic -> Settings off-aa
        # irundhaalum anuppum, Set Time irundhaa adhu. Pazhaya Excel (note illa) -> Settings-padi.
        run = automation.file_run(name)
        mode = (run or {}).get("mode")
        if mode == "manual" or (mode != "auto" and (not global_on or mtime < since)):
            continue
        # Step Run toggle (WhatsApp ON): WhatsApp Sender page All files-la Run kudukkura varaikkum anuppaadhu
        if "waas" in ((run or {}).get("gates") or []) and automation.gate_pending((run or {}).get("file_id"), "waas"):
            continue
        delay = automation.run_num(s, run, "waas.delay_min") * 60
        # Download aagi 'delay' minutes aanadhum (min 5 sec - Excel file full-aa save aaga)
        if now - mtime < max(delay, 5):
            continue
        file_time = datetime.fromtimestamp(int(mtime))
        if automation.run("SELECT 1 AS x FROM whatsappsender_automatic_files WHERE FileName = ? AND FileTime = ?",
                          (name, file_time), fetch=True):
            continue
        try:
            _auto_waas_send(name, file_time)
        except Exception as e:  # noqa: BLE001
            _auto_waas_record(name, file_time, "Failed", detail=str(e)[:500])


def _backfill_single_records():
    """Records-la illaadha pazhaya Single Upload sends-ai (Records feature-ku munnaadi) oru dhadava serkkum.
    BatchId 'wa<id>' already irundhaa thodaadhu -> ovvoru start-lum safe.
    Oru dhadava mattum: .records_backfill_done file irundhaa thirumba serkkaadhu (Records clear panna apram thirumba varaadhu)."""
    done = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".records_backfill_done")
    if os.path.exists(done):
        return
    ups = automation.run("SELECT u.Id, u.FileName, u.UploadedDate, u.CompanyId FROM whatsappsender_excel_uploads u "
                         "WHERE u.FileName LIKE 'Single Upload - %' AND NOT EXISTS (SELECT 1 FROM settings_records_files f "
                         "WHERE f.BatchId = CONCAT('wa', u.Id)) ORDER BY u.Id", fetch=True) or []
    for u in ups:
        rows = automation.run("SELECT er.*, bp.FileName AS DocFileName FROM whatsappsender_excel_rows er "
                              "LEFT JOIN whatsappsender_pdfs bp ON bp.Id = er.MatchedBoardingPassId WHERE er.BatchId = ?",
                              (u["Id"],), fetch=True) or []
        pax = []
        for r in rows:
            doc = r.get("DocFileName") or r.get("PdfFileName") or ""
            sec = re.search(r"_([A-Za-z]{3})\.pdf$", doc, re.I)
            pax.append((r["RowNo"], _pnr_of({"SPNR": r.get("SPNR"), "PdfFileName": doc}), r["FirstName"],
                        r["LastName"] or r["FirstName"], sec.group(1).upper() if sec else "", r["PhoneNumber"]))
        automation.register_upload(u["FileName"], "waas", f"wa{u['Id']}", pax, mode="manual",
                                   company=u["CompanyId"], uploaded_at=u["UploadedDate"])
        for r in rows:
            if r.get("Status") not in ("Sent", "Failed"):
                continue
            doc = r.get("DocFileName") or r.get("PdfFileName") or ""
            h = automation.run("SELECT Status, SentDate FROM whatsappsender_history WHERE PdfFileName = ? "
                               "AND PhoneNumber LIKE ? ORDER BY Id DESC LIMIT 1",
                               (doc, "%" + (r["PhoneNumber"] or "")[-10:]), fetch=True)
            _track_waas(r, r["Status"] == "Sent", "Send failed")
            pnr = _pnr_of({"SPNR": r.get("SPNR"), "PdfFileName": doc})
            if h and h[0].get("SentDate") and pnr:   # Records time = unmaiyaa anuppuna time (ippo illa)
                automation.run("UPDATE settings_records_status SET WaasAt = ? WHERE PNR = ? AND LastName = ?",
                               (h[0]["SentDate"], pnr.upper()[:10], (r["LastName"] or r["FirstName"] or "").upper()[:60]))
        print(f"[records] old Single Upload added: {u['FileName']} (#{u['Id']})")
    with open(done, "w", encoding="utf-8") as f:
        f.write("Old Single Upload sends were added to Records once. Delete this file to add them again.\n")


def _auto_waas_loop():
    _time.sleep(10)
    try:
        _backfill_single_records()
    except Exception as e:  # noqa: BLE001 - Records illaama irundhaalum anuppudhal nadakkanum
        print(f"[records] Single Upload backfill skipped ({e})")
    while True:
        try:
            _auto_waas_tick()
        except Exception as e:  # noqa: BLE001 - DB down etc.; try again next round
            print(f"[auto:waas] {e}")
        _time.sleep(AUTO_WAAS_TICK_SECONDS)


def start_auto_waas():
    if automation is not None:
        _threading.Thread(target=_auto_waas_loop, daemon=True, name="auto-waas").start()


if __name__ == "__main__":
    # debug=True reloader: auto-send thread child process-la mattum (illana rendu dhadava anuppum)
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        start_auto_waas()
    sync_boarding_pass_folder()
    # Start the tunnel only in the outer process (not again in Flask's debug
    # reloader child), so code reloads don't change the public URL.
    public_url = ""
    if config.AUTO_TUNNEL and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        print("Starting Cloudflare tunnel (takes ~10-20 seconds)...")
        public_url = tunnel.start(port=config.APP_PORT)   # same port as the app below
    gdrive_folders = config.get_gdrive_local_folders()
    print("=" * 60)
    print(" WhatsApp Sender Tool")
    print(f" Open in browser     : http://localhost:{config.APP_PORT}")
    print(f" Default Product     : {config.DEFAULT_PRODUCT}")
    print(f" Default MapId       : {config.DEFAULT_MAP_ID}")
    print(f" Boarding Pass Folder: {config.BOARDING_PASS_FOLDER}")
    print(f" Google Drive folders: {', '.join(gdrive_folders) if gdrive_folders else 'NOT FOUND - sign in to Google Drive for Desktop'}")
    print(f" DEMO_MODE           : {config.DEMO_MODE}")
    if config.AUTO_TUNNEL and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        print(f" Public URL (PDFs)   : {public_url or 'waiting for tunnel...'}")
    print("=" * 60)
    app.run(debug=True, host="0.0.0.0", port=config.APP_PORT)
