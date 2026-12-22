"""
TeSePr Login + Settings.

  /login     -> Username + Password. Login panna mattum dhaan portal (ellaa tabs-um) theriyum.
  /logout    -> Session clear -> login page.
  /settings  -> 3 sections (left menu):
                  Automatic Time Setup  (?tab=auto)     - ovvoru app-um eppo automatic-aa odanum
                  Records               (?tab=records)  - Flown queue / results, WhatsApp auto-send files
                  Activity              (?tab=activity) - automatic timers enna pannuchu (log)
                  Change Password       (?tab=password) - password maatha + users add / remove

Users: XAMPP MySQL table settings_users (database "aeropass", dbconn.py).
Password plain-text-aa save aagaadhu (hash mattum).
Table kaali-yaa irundhaa default user create aagum: Admin / Password@123
(pazhaya users.json irundhaa, adhula irukkura users table-kku move aagum).
"""
import datetime as dt
import time
import json
import os
import re
import secrets
import requests
import threading

from flask import (abort, g, flash, get_flashed_messages, jsonify, redirect, render_template_string, request, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import automation
from automation import DBError

ROOT = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(ROOT, "users.json")          # pazhaya storage - DB-kku move panna mattum
SECRET_FILE = os.path.join(ROOT, ".portal_secret")

DEFAULT_USER = "Admin"
DEFAULT_PASSWORD = "Password@123"
MIN_PASSWORD = 6
USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{3,40}$")

_LOCK = threading.Lock()
_READY = False
_run = automation.run   # tables: database\automation.sql (automatic-aa create aagum)


def _setup() -> None:
    """Table kaali-yaa irundhaa users.json / default user podum."""
    global _READY
    if _READY:
        return
    if not _run("SELECT 1 AS x FROM settings_users LIMIT 1", fetch=True):
        old = {}
        try:
            with open(USERS_FILE, encoding="utf-8") as f:
                old = json.load(f) or {}
        except (FileNotFoundError, ValueError):
            pass
        for u in old.values():
            _run("INSERT INTO settings_users (UserKey, Username, PasswordHash) VALUES (?, ?, ?)",
                 (_key(u["username"]), u["username"], u["password"]))
        if old:
            os.replace(USERS_FILE, USERS_FILE + ".migrated")
            print(f"Moved {len(old)} portal user(s) from users.json to SQL table settings_users")
        else:
            _run("INSERT INTO settings_users (UserKey, Username, PasswordHash) VALUES (?, ?, ?)",
                 (_key(DEFAULT_USER), DEFAULT_USER, generate_password_hash(DEFAULT_PASSWORD)))
            print(f"Created default portal login: {DEFAULT_USER} / {DEFAULT_PASSWORD}  (change it in Settings)")
    _READY = True


def _key(username: str) -> str:
    return username.strip().lower()   # login-la case paakkaadhu (admin = Admin)


def ensure_default_user() -> None:
    """Startup-la try pannum; DB appo kidaikkalainaa, login-la thirumba try aagum."""
    with _LOCK:
        try:
            _setup()
        except DBError as e:
            print(f"WARNING: portal database not reachable yet ({e}). Login will retry.")


# ------------------------------------------------------------------ Users ----

def get_user(username: str):
    with _LOCK:
        _setup()
    rows = _run("SELECT Username, PasswordHash, CreatedAt FROM settings_users WHERE UserKey = ?",
                (_key(username),), fetch=True)
    return {"username": rows[0]["Username"], "password": rows[0]["PasswordHash"],
            "created": rows[0]["CreatedAt"]} if rows else None


def list_users() -> list:
    with _LOCK:
        _setup()
    rows = _run("SELECT Username, CreatedAt FROM settings_users ORDER BY Username", fetch=True)
    return [{"username": r["Username"], "created": r["CreatedAt"].strftime("%d-%m-%Y %H:%M") if r["CreatedAt"] else ""}
            for r in rows]


def check_login(username: str, password: str):
    user = get_user(username)
    if user and check_password_hash(user["password"], password):
        _edge(lambda e: e.remember(user["username"], password))   # Cloudflare login (PC off) knows it too
        return user
    return None


def _edge(fn) -> None:
    """Keep the Cloudflare login list (edge_login.py) in step; never breaks the PC login."""
    try:
        import edge_login
        fn(edge_login)
    except Exception as e:  # noqa: BLE001
        print(f"[cloud] login list not updated ({e})")


# -------------------------------------------------------------- Flask wiring ----

def _secret() -> str:
    """Session secret file-la save aagum -> restart pannaalum login logout aagaadhu."""
    try:
        with open(SECRET_FILE, encoding="utf-8") as f:
            value = f.read().strip()
        if value:
            return value
    except FileNotFoundError:
        pass
    value = secrets.token_hex(32)
    with open(SECRET_FILE, "w", encoding="utf-8") as f:
        f.write(value)
    return value


def init_app(app) -> None:
    app.secret_key = _secret()
    # Cookie-kku thani peyar: 127.0.0.1-la matha apps (5000/5050/5100) "session" cookie use panna, adhu
    # portal login-ai azhikkaama irukka (cookie port paakkaadhu, host mattum dhaan).
    app.config.update(SESSION_COOKIE_NAME="bp_portal_session", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax")
    ensure_default_user()
    import clients   # Settings -> Client (routes /settings/clients/...)
    clients.init(app)
    import wa_setups   # Settings -> WhatsApp Setup list (routes /settings/wa-setups/...)
    wa_setups.init(app)

    @app.before_request
    def _require_login():
        # PWA files (manifest / service worker / icons) login illaama kidaikkanum - illana phone-la install aagaadhu
        if request.endpoint in ("login", "favicon", "static", "manifest", "service_worker"):
            return None
        # Frontend (Cloudflare Pages / frontend folder) -> api_server.py (this PC) -> here with the login token.
        # Token in a header = not a cross-site form, so no CSRF check needed for these calls.
        api_tok = request.headers.get("X-Ash-Token")
        if api_tok and request.remote_addr in ("127.0.0.1", "::1"):
            import public_access
            api_user = public_access.token_user(api_tok)
            if not api_user:
                return jsonify(error="Please log in.", login=True), 401
            session["user"] = api_user
            session.setdefault("csrf", secrets.token_hex(16))
            g.ash_api = True
            return _settings_denied()
        if not session.get("user"):
            return redirect(url_for("login"))
        import public_access
        if time.time() - float(session.get("login_at") or 0) > public_access.TOKEN_HOURS * 3600:
            session.clear()   # login panni 3 hours aachu -> logout
            return redirect(url_for("login"))
        if request.method == "POST" and (request.form.get("csrf") or request.headers.get("X-CSRF")) != session.get("csrf"):
            abort(400, "Form expired. Reload the page and try again.")
        return _settings_denied()

    # Settings (Client, Records, Users, ...) = TeSePr Admin only. These two stay open for every login:
    #   /settings/ui              theme + logo of the logged-in account (every page asks)
    #   /settings/records/export  the download icon next to "All files" on the pages
    SETTINGS_OPEN = ("/settings/ui", "/settings/records/export",
                     # Records page is for every login: view, live statuses, Excel, Retry, Edit, Delete
                     "/settings/view", "/settings/records/statuses", "/settings/run-defaults", "/settings/retry",
                     "/settings/records/edit", "/settings/records/delete")

    def _my_company() -> str:
        import company
        return company.from_user(session.get("user", ""))

    def _settings_denied():
        if not request.path.startswith("/settings") or request.path in SETTINGS_OPEN:
            return None
        import clients
        if clients.is_settings_admin(session.get("user", "")):
            return None
        return jsonify(error="Only the TeSePr Admin (ID TESEPR) can open Settings."), 403

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error, username = "", ""
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            try:
                user = check_login(username, request.form.get("password", ""))
            except DBError as e:
                print(f"Login DB error: {e}")
                user, error = None, "Cannot reach the user database (XAMPP MySQL). Start MySQL in the XAMPP Control Panel and try again."
            if user:
                session.clear()
                session["user"] = user["username"]
                session["csrf"] = secrets.token_hex(16)
                session["login_at"] = time.time()
                return redirect(url_for("portal"))
            error = error or "Wrong username or password."
        elif session.get("user"):
            return redirect(url_for("portal"))
        return render_template_string(LOGIN_PAGE, css=BASE_CSS, error=error, username=username)

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.errorhandler(DBError)
    def _db_down(e):
        print(f"Portal DB error: {e}")
        return ("<p style='font-family:sans-serif;padding:24px'>Cannot reach the user database (XAMPP MySQL). "
                "Check it is running, then <a href=''>try again</a>.</p>", 503)

    def _act_class(action) -> str:
        """Activity line: good (Success) / bad (Failed) / wait (Waiting)."""
        a = (action or "").lower()
        if "fail" in a or "not " in a or "stopped" in a:
            return "bad"
        if any(w in a for w in ("done", "sent", "saved", "checked", "downloaded")):
            return "good"
        return "wait"

    def _dur(n, unit: str) -> str:
        """5 -> '5 min', 60 -> '1 hour', 90 -> '1 h 30 min', tries -> '24 tries'."""
        try:
            n = int(n)
        except (TypeError, ValueError):
            return str(n)
        if unit == "tries":
            return f"{n} {'try' if n == 1 else 'tries'}"
        h, m = divmod(n, 60)
        if h and not m:
            return f"{h} hour{'s' * (h != 1)}"
        return f"{h} h {m} min" if h else f"{n} min"

    def _times(run_times: dict) -> list:
        """RunTimes -> [(group, main time, ['Start after it opens 5 min', ...]), ...] (Web Checkin, Boarding Pass, ...).
        Page-la group + main time mattum (simple); full details mouse vechaa (tooltip)."""
        groups: dict = {}
        for key, (group, label, unit) in automation.TIME_LABELS.items():
            if key in (run_times or {}):
                groups.setdefault(group, []).append((label, _dur(run_times[key], unit)))
        return [(g, items[0][1], [f"{l} {d}" for l, d in items]) for g, items in groups.items()]

    def _back(tab: str):
        if g.get("ash_api"):   # frontend: JSON (messages shown as a toast), page re-draws itself
            return jsonify(ok=True, tab=tab, messages=get_flashed_messages(with_categories=True))
        return redirect(url_for("settings", tab=tab))

    def _decorate_record_statuses(files: list) -> list:
        order = ["Success", "Flown", "UnFlown", "Mixed", "Failed", "Pending", "Not Processed"]
        for f in files:
            for stage in ("checkin", "bp", "waas", "flown"):
                summary = f["summary"][stage]
                summary["chips"] = sorted(((status, count) for status, count in summary["counts"].items()
                                           if status != "—"),
                                          key=lambda x: order.index(x[0]) if x[0] in order else 99)
                reasons = {}
                for status, _ in summary["chips"]:
                    details = []
                    for passenger in f["passengers"]:
                        state = passenger["st"][stage]
                        if automation._effective(passenger["st"], stage) != status:
                            continue
                        detail = state["remark"]
                        if not detail and status == "Pending":
                            detail = {
                                "checkin": "Web check-in has not completed yet.",
                                "bp": "Boarding pass has not been downloaded yet.",
                                "waas": "Waiting for the boarding pass before sending WhatsApp.",
                                "flown": "Waiting for departure and the Flown status check.",
                            }[stage]
                        if detail and detail not in details:
                            details.append(detail)
                    reasons[status] = " · ".join(details) or status
                summary["reasons"] = reasons
            all_statuses = [status for stage in f["summary"].values() for status in stage["counts"]]
            has = {{"Success": "good", "Flown": "good", "Failed": "bad", "UnFlown": "bad",
                    "Pending": "wait", "Mixed": "wait"}.get(st) for st in all_statuses} - {None}
            f["cls"] = " ".join(k for k in ("good", "bad", "wait") if k in has) or "wait"
        return files

    def _settings_ctx() -> dict:
        """Settings page data (server page /settings and frontend JSON /settings/view use the same)."""
        tab = request.args.get("tab", "auto")
        tab = tab if tab in ("clients", "auto", "records", "activity", "password", "windows", "background", "whatsapp", "theme", "internet", "airlines") else "auto"
        tab = "records" if tab == "activity" else tab   # Records + Activity ippo ore page
        import clients
        is_admin = clients.is_settings_admin(session.get("user", ""))
        if not is_admin:
            tab = "records"   # everyone else: Records only
        ctx = dict(css=BASE_CSS, me=session["user"], csrf=session["csrf"], tab=tab, min_len=MIN_PASSWORD,
                   messages=get_flashed_messages(with_categories=True), modules=automation.MODULES)
        ctx["admin"] = is_admin
        if tab == "password":
            ctx["users"] = list_users()
        elif tab in ("auto", "windows", "background", "whatsapp", "theme", "airlines"):
            values = automation.settings(max_age=0)
            ctx["v"] = values
            if tab == "whatsapp":
                ctx["wa"] = _wa_values(values)
            if tab == "auto":
                ctx["field"] = lambda key: _as_unit(automation.num(values, key))
                ctx["waas_since"] = values.get("waas.enabled_at", "")
        elif tab == "records":
            # Mudhal dhadava: Records varradhukku munnaadi upload aana files-ai folders / history-la irundhu import
            try:
                msg = automation.import_existing(
                    ROOT,   # Boarding Pass app indha folder-laye irukku
                    getattr(automation._cfg(), "WAAS_SENT_SUCCESS_FOLDER", ""),
                    os.path.join(ROOT, "Flown", "master_results.json"))
                if msg:
                    ctx["messages"] = list(ctx["messages"]) + [("ok", msg + ".")]
            except Exception as e:  # import fail aanaalum Records page varum
                print(f"Records import failed: {e}")
            files = _decorate_record_statuses(automation.records(company=_my_company()))
            # WhatsApp Sender upload-la innum Pending (anuppala) passengers Records-la venaam - WhatsApp Sender page-la mattum
            for f in files:
                if f["Kind"] == "waas" and f["passengers"]:
                    f["passengers"] = [p for p in f["passengers"]
                                       if ((p.get("st") or {}).get("waas") or {}).get("status") != "Pending"]
                    f["_drop"] = not f["passengers"]
            files = [f for f in files if not f.pop("_drop", False)]
            stages = [("checkin", "Check-in"), ("bp", "Boarding Pass"), ("waas", "WhatsApp"), ("flown", "Flown")]
            totals = {k: {} for k, _ in stages}
            seen = {k: set() for k, _ in stages}
            for f in files:  # newest file first -> ore passenger pala files-la irundhaa latest status mattum count
                for k, _ in stages:
                    for p in f["passengers"]:
                        who = (p["PNR"], (p["FirstName"] or "").upper(), (p["LastName"] or "").upper())
                        v = automation._effective(p["st"], k)
                        if v in ("—", automation.NOT_USED) or who in seen[k]:
                            continue
                        seen[k].add(who)
                        totals[k][v] = totals[k].get(v, 0) + 1
            ctx["files"] = files
            ctx["stages"] = stages
            ctx["totals"] = totals
            ctx["kind_files"] = {k: sum(1 for f in files if f["Kind"] == k) for k, _ in stages}
            # Activity lines (automatic steps) -> Records list-la uploads kooda serthu kaattum (newest first).
            # App / type / mode / status / search filter browser-laye (m = mudhalla select aana app)
            module = request.args.get("m", "")
            module = module if module in automation.MODULES else ""
            ctx["module"] = module
            rows = automation.run("SELECT Id, LoggedAt, Module, Ref, Action, Detail, RunMode "
                                  "FROM settings_records_activity ORDER BY Id DESC LIMIT 500", fetch=True) or []
            log = [dict(r, cls=_act_class(r.get("Action"))) for r in rows]
            pnr_files: dict = {}
            for f in files:
                for px in f["passengers"]:
                    pnr_files.setdefault(px["PNR"], set()).add(f["FileName"])
            for r in log:  # 'PNR / LAST' -> andha PNR upload aana files (file name search-la indha line-um varum)
                r["files"] = " ".join(sorted(pnr_files.get((r.get("Ref") or "").split(" / ")[0].strip(), ())))
            ctx["act_lines"] = {k: sum(1 for r in log if r["Module"] == k) for k in automation.MODULES}
            entries = []  # Records page: uploaded files mattum (automatic action lines DB-la mattum, page-la illa)
            for f in files:
                f["times"] = _times(f.get("RunTimes"))
                entries.append({"type": "upload", "t": f["UploadedAt"], "f": f})
            entries.sort(key=lambda e: e["t"] or dt.datetime.min, reverse=True)
            ctx["entries"] = entries
            ctx["log"] = log
            ctx["mode_names"] = automation.MODE_NAMES
        return ctx

    @app.get("/settings")
    def settings():
        return render_template_string(SETTINGS_PAGE, **_settings_ctx())

    # ---- Frontend (frontend/settings.html): same data as JSON, page is drawn in the browser (nunjucks) ----
    KNAME = {"checkin": "Web Checkin", "bp": "Boarding Pass", "waas": "WhatsApp", "flown": "Flown", "settings": "Settings"}
    GK = {"Web Checkin": "checkin", "Boarding Pass": "bp", "WhatsApp": "waas", "Flown": "flown"}

    def _json_default(o):
        import decimal
        if isinstance(o, (dt.datetime, dt.date, dt.time)):
            return o.isoformat()
        if isinstance(o, decimal.Decimal):
            return int(o) if o == o.to_integral_value() else float(o)
        if isinstance(o, (set, frozenset)):
            return sorted(o)
        if isinstance(o, bytes):
            return o.decode("utf-8", "replace")
        return str(o)

    @app.get("/settings/view")
    def settings_view():
        """Settings page context as JSON. Things a JSON / nunjucks template cannot do are done here:
        fields = Automatic Time amounts {key: [amount, 'm'|'h']}; per record file: fn (name split), find (search text),
        tm (times per step), failed (failed passengers per step); entries point to files by file_id."""
        import json
        ctx = _settings_ctx()
        out = {k: v for k, v in ctx.items() if k not in ("css", "field", "entries")}
        out["messages"] = [list(m) for m in ctx.get("messages") or []]
        if "field" in ctx:
            out["fields"] = {key: list(ctx["field"](key)) for key in TIME_FIELDS}
        if "entries" in ctx:
            names = ctx.get("mode_names") or {}
            for f in ctx["files"]:
                name = f["FileName"] or ""
                fn = name.split(" (", 1)
                f["fn"] = [fn[0]] + ([fn[1].rstrip(")")] if len(fn) > 1 else [])
                up = f["UploadedAt"]
                pax = f["passengers"]
                f["find"] = ((up.strftime("%d %b %Y %I:%M %p") if up else "") + " " + KNAME.get(f["Kind"], f["Kind"])
                             + " #" + str(f["FileId"]) + " " + name + " uploaded " + names.get(f["RunMode"], "") + " "
                             + " ".join(str(p["PNR"]) for p in pax) + " " + " ".join(str(p["FirstName"]) for p in pax)
                             + " " + " ".join(str(p["LastName"]) for p in pax) + " "
                             + " ".join(" ".join(items) for _g, _s, items in f.get("times") or [])).lower()
                f["tm"] = {GK.get(g, ""): items for g, _s, items in f.get("times") or []}
                f["failed"] = {}
                for key in ("checkin", "bp", "waas", "flown"):
                    f["failed"][key] = [{
                        "who": f"{p['PNR']} · " + f"{p['FirstName']} {p['LastName']}".strip(),
                        "remark": p["st"][key]["remark"] or "No reason saved",
                        "p": {"pnr": p["PNR"] or "", "first_name": p["FirstName"] or "", "last_name": p["LastName"] or "",
                              "sector": p.get("Sector") or "", "phone": p.get("Phone") or "", "email": p.get("Email") or ""}
                             if key in ("checkin", "bp", "waas", "flown") else None,
                    } for p in pax if p["st"][key]["status"] == "Failed"]
            out["entries"] = [{"type": e["type"], "t": e["t"], "file_id": e["f"]["FileId"]} for e in ctx["entries"]]
        return app.response_class(json.dumps(out, default=_json_default), mimetype="application/json")

    @app.get("/settings/ui")
    def settings_ui():
        """Portal shell (frontend index.html): saved theme + who is logged in."""
        t = "dark" if automation.settings(max_age=0).get("ui.theme") == "dark" else "light"
        import clients
        try:
            brand = clients.brand_for_user(session["user"])   # client login -> its logo / colours; TeSePr -> default
        except Exception:  # noqa: BLE001  (DB down -> default colours)
            brand = None
        try:
            airlines = clients.airlines_for_user(session["user"])   # logo dropdown in the portal top bar
        except Exception:  # noqa: BLE001
            airlines = []
        return jsonify(theme=t, user=session["user"], brand=brand, airlines=airlines)

    @app.get("/settings/records/statuses")
    def record_statuses():
        files = _decorate_record_statuses(automation.records(company=_my_company()))
        payload = []
        for f in files:
            stages = {}
            for key, name in (("checkin", "Check-in"), ("bp", "Boarding Pass"),
                              ("waas", "WhatsApp"), ("flown", "Flown")):
                failed = []
                for passenger in f["passengers"]:
                    state = passenger["st"][key]
                    if state["status"] != "Failed":
                        continue
                    failed.append({
                        "who": (passenger["PNR"] or "") + " · " +
                               (f"{passenger['FirstName']} {passenger['LastName']}".strip()),
                        "remark": state["remark"] or "No reason saved",
                        "p": {"pnr": passenger["PNR"] or "", "first_name": passenger["FirstName"] or "",
                              "last_name": passenger["LastName"] or "", "sector": passenger["Sector"] or "",
                              "phone": passenger["Phone"] or "", "email": passenger["Email"] or ""}
                             if key in ("checkin", "bp", "waas", "flown") else None,
                    })
                summary = f["summary"][key]
                stages[key] = {
                    "name": name,
                    "status": summary["status"],
                    "chips": [{"status": status, "count": count, "title": summary["reasons"].get(status, status)}
                              for status, count in summary["chips"]],
                    "failed": failed,
                }
            payload.append({"file_id": f["FileId"], "class": f["cls"], "stages": stages})
        return jsonify(files=payload)

    def _wa_export_status(rows: list) -> None:
        """Export: WhatsApp Sender upload rows -> Waas Status / Date WhatsApp Sender page maadhiri (PNR illaadha
        Single Upload-um; Records page-la irukkura adhe status)."""
        ids = sorted({r.get("File ID") for r in rows if r.get("File ID")})
        if not ids:
            return
        try:
            marks = ",".join("?" * len(ids))
            files = automation.run(f"SELECT FileId, Kind, BatchId, UploadedAt FROM settings_records_files "
                                   f"WHERE Kind = 'waas' AND FileId IN ({marks})", tuple(ids), fetch=True) or []
            if not files:
                return
            wa = automation._wa_rows(files)
            fmarks = ",".join("?" * len(files))
            nos: dict = {}
            for p in automation.run(f"SELECT FileId, RowNo FROM settings_records_passengers WHERE FileId IN ({fmarks}) "
                                    "ORDER BY FileId, RowNo", tuple(f["FileId"] for f in files), fetch=True) or []:
                nos.setdefault(p["FileId"], []).append(p["RowNo"])
            batch = {f["FileId"]: f.get("BatchId") for f in files}
            seen: dict = {}
            for r in rows:
                fid = r.get("File ID")
                if fid not in batch:
                    continue
                n = seen.get(fid, 0)
                seen[fid] = n + 1
                lst = nos.get(fid) or []
                row_no = lst[n] if n < len(lst) else None
                w = wa.get((batch[fid], row_no))
                if w:
                    r["Waas Status"] = w["status"]
                    r["Waas Date & Time"] = w["at"].strftime("%d-%m-%Y %I:%M %p") if w.get("at") else ""
        except Exception as e:  # noqa: BLE001
            print(f"[records] WhatsApp export status skipped ({e})")

    @app.get("/settings/records/export")
    def export_records():
        """Records -> Excel: settings_records_report view (ellaa passengers + 4 status + failed reason).
        ?q=<file name> kuduthaa andha file(s) mattum."""
        import io
        from flask import send_file
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        q = (request.args.get("q") or "").strip()
        file_id = request.args.get("file_id", type=int)
        co = "".join(ch for ch in _my_company() if ch.isalnum())
        sql = f"SELECT * FROM (SELECT * FROM settings_records_report WHERE `Company ID` = '{co}') r"   # login company only
        page = {  # page-la "All files" download: andha page-oda files mattum
            "checkin": "Kind = 'checkin'",
            "bp": "Kind = 'bp' OR (Kind = 'checkin' AND RunMode LIKE 'auto%%')",
            "auto": "Kind IN ('checkin', 'bp') AND RunMode LIKE 'auto%%'",
        }.get(request.args.get("kind") or "")
        if page and not file_id and not q:
            rows = automation.run(sql + f" WHERE `File ID` IN (SELECT FileId FROM settings_records_files WHERE {page})"
                                  " ORDER BY `S.No`", fetch=True) or []
            q = {"checkin": "Web_Checkin", "bp": "Boarding_Pass", "auto": "Automatic"}[request.args.get("kind")]
        elif file_id:  # File dropdown-la select panna file mattum (exact)
            rows = automation.run(sql + " WHERE `File ID` = ? ORDER BY `S.No`", (file_id,), fetch=True) or []
            q = rows[0]["File Name"].rsplit(".", 1)[0] if rows else f"file_{file_id}"
        else:
            rows = automation.run(sql + (" WHERE `File Name` LIKE ?" if q else "") + " ORDER BY `S.No`",
                                  ((f"%{q}%",) if q else ()), fetch=True) or []
        _wa_export_status(rows)
        head = ["S.No", "PNR", "First Name", "Last Name", "Phone Number", "Email", "File Name", "Date", "Time",
                "Checkin Status", "Checkin Date & Time", "Download Boarding Pass Status", "Boarding Pass Date & Time",
                "Waas Status", "Waas Date & Time", "Flown Status", "Flown Date & Time", "Final Status", "Remark"]
        keys = ["S.No", "PNR", "First Name", "Last Name", "Phone Number", "Email", "File Name", "Date", "Time",
                "Checkin Status", "Checkin Date & Time", "Boarding Pass Download Status", "Boarding Pass Date & Time",
                "Waas Status", "Waas Date & Time", "Flown Status", "Flown Date & Time", "Final Status", "Remark"]
        if not any(r.get("Final Status") for r in rows):   # Final Status: Web Checkin Automatic uploads mattum
            i = keys.index("Final Status")
            del head[i], keys[i]
        # Flown Sectors: Flown page maadhiri sector-wise (AMD-HYD: Flown / HYD-VTZ: Flown) - Records View-la irukkuradhu
        pnrs = sorted({r.get("PNR") for r in rows if r.get("PNR")})
        tracks = automation.run(
            "SELECT PNR, FirstName, LastName, FlownRemark, FlownAt FROM settings_records_status WHERE FlownStatus IN ('Flown', 'UnFlown') "
            "AND PNR IN (" + ",".join("?" * len(pnrs)) + ")", tuple(pnrs), fetch=True) if pnrs else []
        for r in rows:
            last, first = str(r.get("Last Name") or "").upper(), str(r.get("First Name") or "").upper()
            mine = [t for t in tracks if t["PNR"] == r.get("PNR") and str(t["LastName"] or "").upper() == last
                    and (str(t["FirstName"] or "").upper() in (first, "") or not first)]
            mine.sort(key=lambda t: (str(t["FirstName"] or "").upper() == first, t["FlownAt"] or dt.datetime.min), reverse=True)
            legs = automation.parse_legs(mine[0]["FlownRemark"]) if mine else []
            r["Flown Sectors"] = "\n".join(f"{l['sector']}: {l['label']}" for l in legs)
        if any(r["Flown Sectors"] for r in rows):
            i = keys.index("Flown Status") + 1
            head.insert(i, "Flown Sectors")
            keys.insert(i, "Flown Sectors")
        wb = Workbook()
        ws = wb.active
        ws.title = "Records"
        ws.append(head)
        # Status / Final Status cells: colour by value (Date & Time cells are left plain)
        fill = {"Success": "D1FAE5", "Completed": "D1FAE5", "Failed": "FEE2E2", "Incomplete": "FFEDD5",
                "Pending": "FEF3C7", "Not Processed": "F1F5F9"}
        color = {"Success": "047857", "Completed": "047857", "Failed": "B91C1C", "Incomplete": "C2410C",
                 "Pending": "B45309", "Not Processed": "64748B"}
        for i, r in enumerate(rows, start=1):
            ws.append([i] + [r.get(k) or "" for k in keys[1:]])
            for col in range(10, len(keys)):
                c = ws.cell(row=i + 1, column=col)
                if c.value in fill:
                    c.fill = PatternFill("solid", fgColor=fill[c.value])
                    c.font = Font(bold=True, color=color[c.value])
                elif keys[col - 1] == "Flown Sectors" and c.value:
                    c.alignment = Alignment(wrap_text=True, vertical="top")
                    c.font = Font(bold=True, color="047857" if "Flown" in str(c.value) and "Un" not in str(c.value) else "334155")
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="4F46E5")
            c.alignment = Alignment(vertical="center")
        widths = ([6, 10, 16, 16, 14, 24, 30, 12, 10, 15, 20, 28, 24, 15, 20, 15] + ([22] if "Flown Sectors" in keys else [])
                  + [20] + ([14] if "Final Status" in keys else []) + [50])
        for col, w in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        tag = "".join(ch if ch.isalnum() else "_" for ch in q)[:40]
        name = f"TeSePr_Records{'_' + tag if tag else ''}_{dt.datetime.now():%d-%m-%Y_%I-%M%p}.xlsx"
        return send_file(buf, as_attachment=True, download_name=name,
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def _activity_back(module: str):
        module = module if module in automation.MODULES else ""
        if g.get("ash_api"):
            return jsonify(ok=True, tab="records", messages=get_flashed_messages(with_categories=True))
        return redirect(url_for("settings", tab="activity", **({"m": module} if module else {})))

    @app.post("/settings/activity/delete")
    def delete_activity():
        """Activity-la oru line delete."""
        try:
            row_id = int(request.form.get("id", ""))
        except ValueError:
            row_id = 0
        if row_id and automation.run("DELETE FROM settings_records_activity WHERE Id = ?", (row_id,)) == 1:
            flash("Activity line deleted.", "ok")
        else:
            flash("That activity line was already deleted.", "err")
        return _activity_back(request.form.get("m", ""))

    @app.post("/settings/activity/clear")
    def clear_activity():
        """Activity clear: filter pottirundhaa andha app mattum, illana ellaam."""
        module = request.form.get("m", "")
        if module in automation.MODULES:
            n = automation.run("DELETE FROM settings_records_activity WHERE Module = ?", (module,))
            flash(f"{automation.MODULES[module]} activity cleared ({n} line{'s' * (n != 1)} deleted).", "ok")
        else:
            n = automation.run("DELETE FROM settings_records_activity")
            flash(f"All activity cleared ({n} line{'s' * (n != 1)} deleted).", "ok")
        return _activity_back(module)

    # ---- Records: failed Web Checkin / Boarding Pass passengers-ai retry (BP app-kku proxy) ----
    BP_DOWN = "The Web Checkin / Boarding Pass app is not running. Start run_all.bat and try again."
    RETRY_KINDS = ("checkin", "bp")
    PAX_KEYS = ("pnr", "first_name", "last_name", "sector", "phone", "email")

    def _bp_url(path: str) -> str:
        return f"http://127.0.0.1:{int(os.environ.get('BP_PORT', '5000'))}{path}"

    def _bp_reply(r):
        """BP app reply -> adhe status + JSON (JSON illana clear error)."""
        try:
            data = r.json()
        except ValueError:
            data = {"error": f"The Web Checkin / Boarding Pass app gave an unexpected reply (HTTP {r.status_code})."}
        if r.status_code >= 400 and not (isinstance(data, dict) and data.get("error")):
            data = {"error": f"Retry failed (HTTP {r.status_code})."}
        return jsonify(data), r.status_code

    @app.get("/settings/run-defaults")
    def run_defaults_proxy():
        """Retry popup: Default Time-la kaatta vendiya times (BP app /api/run-defaults)."""
        kind = request.args.get("kind", "")
        if kind not in RETRY_KINDS:
            return jsonify(error="Unknown step."), 400
        try:
            r = requests.get(_bp_url("/api/run-defaults"), params={"kind": kind}, timeout=5,
                             headers={"X-Ash-Company": _my_company()})   # Set Time of this login's company
        except requests.RequestException:
            return jsonify(error=BP_DOWN, fields=[], available=False), 503
        return _bp_reply(r)

    @app.post("/settings/retry")
    def retry_failed():
        """Failed passengers-ai thirumba Web Checkin / Boarding Pass queue-la podum (BP app /api/retry).
        Flown: Flown app-la pudhu check (Flown page maadhiri)."""
        kind = request.args.get("kind", "")
        if kind == "waas":   # WhatsApp: thirumba anuppum (WhatsApp app /api/retry)
            body = request.get_json(silent=True) or {}
            people = [{k: str(p.get(k) or "").strip() for k in PAX_KEYS}
                      for p in (body.get("passengers") or []) if isinstance(p, dict) and str(p.get("pnr") or "").strip()]
            if not people:
                return jsonify(error="No failed passengers to retry."), 400
            try:
                r = requests.post(f"http://127.0.0.1:{int(os.environ.get('WAAS_PORT', '5050'))}/api/retry",
                                  json={"passengers": people}, headers={"X-Ash-Company": _my_company()}, timeout=120)
            except requests.RequestException:
                return jsonify(error="The WhatsApp app is not running. Try again in a minute."), 503
            return _bp_reply(r)
        if kind == "flown":
            body = request.get_json(silent=True) or {}
            people = [{k: str(p.get(k) or "").strip() for k in PAX_KEYS}
                      for p in (body.get("passengers") or []) if isinstance(p, dict) and str(p.get("pnr") or "").strip()]
            if not people:
                return jsonify(error="No failed passengers to retry."), 400
            try:
                r = requests.post(f"http://127.0.0.1:{int(os.environ.get('FLOWN_PORT', '5100'))}/api/retry",
                                  json={"file": str(body.get("file") or "").strip(), "passengers": people},
                                  headers={"X-Ash-Company": _my_company()}, timeout=15)
            except requests.RequestException:
                return jsonify(error="The Flown app is not running. Try again in a minute."), 503
            return _bp_reply(r)
        if kind not in RETRY_KINDS:
            return jsonify(error="Retry works only for Web Checkin and Boarding Pass."), 400
        body = request.get_json(silent=True) or {}
        people = [{k: str(p.get(k) or "").strip() for k in PAX_KEYS}
                  for p in (body.get("passengers") or []) if isinstance(p, dict) and str(p.get("pnr") or "").strip()]
        if not people:
            return jsonify(error="No failed passengers to retry."), 400
        mode = body.get("mode") if body.get("mode") in ("manual", "auto") else "manual"
        timing = body.get("timing") if body.get("timing") in ("default", "custom", "company") else "default"
        if mode == "auto" and timing == "company":   # All Process: company-oda Time Setup (Set Time illana Default Time)
            import clients
            timing = "custom" if clients.company_times(_my_company()) else "default"
        payload = {"file": str(body.get("file") or "").strip(), "passengers": people, "mode": mode, "timing": timing}
        if mode == "auto" and timing == "custom" and _my_company() == __import__("company").ORG:
            # TeSePr-oda sondha ID: popup-la type panna times (Web Checkin page maadhiri)
            typed = {k: body[k] for k in automation.TIME_LABELS if k in body}
            try:
                payload.update({k: int(v) for k, v in typed.items()})
            except (TypeError, ValueError):
                return jsonify(error="Enter the times as numbers."), 400
        elif mode == "auto" and timing == "custom":
            # Set Time = Settings -> Clients-la indha company-kku set panna times mattum (page-la type panna mudiyaadhu)
            import clients
            saved = clients.company_times(_my_company())
            if not saved:
                return jsonify(error=f"Set Time is not set for {_my_company()} yet. Ask the TeSePr Admin "
                                     "(Settings > Clients > Set Time), or choose Default Time."), 400
            payload.update({k: int(v) for k, v in saved.items() if k in automation.TIME_LABELS})
        try:
            r = requests.post(_bp_url("/api/retry"), params={"kind": kind}, json=payload, timeout=15)
        except requests.RequestException:
            return jsonify(error=BP_DOWN), 503
        return _bp_reply(r)

    def _file_id() -> int:
        try:
            return int(request.form.get("file_id", ""))
        except ValueError:
            return 0

    @app.post("/settings/records/delete")
    def delete_record():
        """Records-la oru file (+ adhoda passengers) delete. Matha steps-oda status (settings_records_status) maaradhu."""
        file_id = _file_id()
        if file_id and automation.run("DELETE FROM settings_records_files WHERE FileId = ? AND CompanyId = ?",
                                      (file_id, _my_company())) == 1:
            try:   # queue-la rows irundhaalum Web Checkin app idha thirumba create pannaadhu
                automation.run("INSERT IGNORE INTO settings_records_deleted (FileId) VALUES (?)", (file_id,))
            except Exception as e:  # noqa: BLE001
                print(f"[records] delete mark not saved ({e})")
            flash(f"Record #{file_id} deleted.", "ok")
        else:
            flash("That record was already deleted.", "err")
        return _back("records")

    @app.post("/settings/records/edit")
    def edit_record():
        """Records Edit: file name + passengers (PNR / First / Last / Sector / Phone) maatha, illa remove."""
        file_id = _file_id()
        name = request.form.get("file_name", "").strip()
        if not file_id or not automation.run("SELECT 1 AS x FROM settings_records_files WHERE FileId = ? AND CompanyId = ?",
                                             (file_id, _my_company()), fetch=True):
            flash("That record no longer exists.", "err")
            return _back("records")
        if not name:
            flash("File Name cannot be empty.", "err")
            return _back("records")
        updates, removes, errors = [], [], []
        for pid in request.form.getlist("pid"):
            if not pid.isdigit():
                continue
            if request.form.get(f"remove_{pid}"):
                removes.append(int(pid))
                continue
            pnr = request.form.get(f"pnr_{pid}", "").strip().upper()
            last = request.form.get(f"last_{pid}", "").strip().upper()
            if not re.fullmatch(r"[A-Z0-9]{6}", pnr):
                errors.append(f"PNR '{pnr}' must be 6 letters / numbers.")
            elif not last:
                errors.append(f"Last Name is missing for PNR {pnr}.")
            updates.append((pnr, request.form.get(f"first_{pid}", "").strip().upper()[:60], last[:60],
                            request.form.get(f"sector_{pid}", "").strip().upper()[:20],
                            request.form.get(f"phone_{pid}", "").strip()[:20], int(pid), file_id))
        if errors:
            for e in errors:
                flash(e, "err")
            return _back("records")
        # Edit-kku munnaadi: indha file-la Failed aana passengers (Web Checkin / Boarding Pass)
        before = {}
        try:
            f_rec = next((f for f in automation.records(limit=100000, company=_my_company()) if f["FileId"] == file_id), None)
        except Exception:
            f_rec = None
        if f_rec and f_rec["Kind"] in RETRY_KINDS:
            for p in f_rec["passengers"]:
                if (p["st"].get(f_rec["Kind"]) or {}).get("status") == "Failed":
                    before[p["Id"]] = p
        for u in updates:
            automation.run("UPDATE settings_records_passengers SET PNR = ?, FirstName = ?, LastName = ?, Sector = ?, Phone = ? "
                           "WHERE Id = ? AND FileId = ?", u)
        for pid in removes:
            automation.run("DELETE FROM settings_records_passengers WHERE Id = ? AND FileId = ?", (pid, file_id))
        automation.run("""UPDATE settings_records_files SET FileName = ?,
                              PaxCount = (SELECT COUNT(*) FROM settings_records_passengers WHERE FileId = ?)
                          WHERE FileId = ?""", (name[:260], file_id, file_id))
        flash(f"Record #{file_id} saved" + (f" ({len(removes)} passenger{'s' * (len(removes) != 1)} removed)." if removes else "."),
              "ok")
        # Failed passenger-oda details maathunaa -> pudhu details-oda thaane thirumba odum (same Manual / Automatic)
        changed, old = [], []
        for pnr, first, last, sector, phone, pid, _f in updates:
            p = before.get(pid)
            if not p or (p["PNR"], (p["FirstName"] or "").upper(), (p["LastName"] or "").upper(),
                         (p.get("Sector") or "").upper(), p.get("Phone") or "") == (pnr, first, last, sector, phone):
                continue
            changed.append({"pnr": pnr, "first_name": first, "last_name": last, "sector": sector, "phone": phone,
                            "email": p.get("Email") or ""})
            old.append({"pnr": p["PNR"], "last_name": (p["LastName"] or "").upper()})
        if changed:
            run_mode = f_rec.get("RunMode") or "manual"
            payload = {"file": name, "passengers": changed, "replace": old,
                       "mode": "manual" if run_mode == "manual" else "auto",
                       "timing": "custom" if run_mode == "auto-set" else "default"}
            if run_mode == "auto-set":
                payload.update({k: int(v) for k, v in (f_rec.get("RunTimes") or {}).items() if k in automation.TIME_LABELS})
            try:
                r = requests.post(_bp_url("/api/retry"), params={"kind": f_rec["Kind"]}, json=payload, timeout=15)
                ok = r.status_code == 200
            except requests.RequestException:
                ok = False
            page = "Web Checkin" if f_rec["Kind"] == "checkin" else "Boarding Pass"
            flash(f"{len(changed)} failed passenger{'s' * (len(changed) != 1)} sent again to {page} with the new details."
                  if ok else f"Saved, but {page} is not running — start TeSePr and press Retry.", "ok" if ok else "err")
        return _back("records")

    @app.post("/settings/auto")
    def save_auto():
        new, errors = {}, []
        for module in automation.MODULES:
            new[f"{module}.enabled"] = "1" if request.form.get(f"{module}.enabled") else "0"
        for key, (label, low, high) in TIME_FIELDS.items():
            try:
                amount = float(request.form.get(key, ""))
                minutes = round(amount * (60 if request.form.get(key + ".unit") == "h" else 1))
            except ValueError:
                errors.append(f"{label}: enter a number.")
                continue
            if not low <= minutes <= high:
                errors.append(f"{label}: must be between {_human(low)} and {_human(high)}.")
                continue
            new[key] = str(minutes)
        for key, (label, low, high) in COUNT_FIELDS.items():
            try:
                count = int(request.form.get(key, ""))
            except ValueError:
                errors.append(f"{label}: enter a whole number.")
                continue
            if not low <= count <= high:
                errors.append(f"{label}: must be between {low} and {high}.")
                continue
            new[key] = str(count)
        # Start on (Web Checkin) / Download on (Boarding Pass): kaali = udane; mudinja time = kaali
        names = {"checkin.start_at": "Web Checkin - Start on", "bp.start_at": "Boarding Pass - Download on"}
        for key in automation.START_KEYS:
            raw = (request.form.get(key) or "").strip()[:16]
            at = automation.start_epoch(raw)
            if raw and not at:
                errors.append(f"{names[key]}: choose a valid date and time.")
                continue
            new[key] = raw if at > time.time() else ""
        ck, bp_at = (automation.start_epoch(new.get(k)) for k in automation.START_KEYS)
        if ck and bp_at and bp_at <= ck:
            errors.append("Boarding Pass - Download on must be later than Web Checkin - Start on.")
        if errors:
            for e in errors:
                flash(e, "err")
            return _back("auto")
        automation.save_settings(new, session["user"])
        changed = ", ".join(n for m, n in automation.MODULES.items() if new[f"{m}.enabled"] == "1") or "none"
        automation.log("settings", session["user"], "Settings Saved", f"Automatic on for: {changed}")
        flash("Automatic Time Setup saved. The apps use the new times within a minute.", "ok")
        return _back("auto")

    @app.post("/settings/windows")
    def save_windows():
        new, errors = {}, []
        for key, (label, low, high) in PARALLEL_FIELDS.items():
            try:
                count = int(request.form.get(key, ""))
            except ValueError:
                errors.append(f"{label} Chrome windows: enter a whole number.")
                continue
            if not low <= count <= high:
                errors.append(f"{label} Chrome windows: choose a value from {low} to {high}.")
                continue
            new[key] = str(count)
        if errors:
            for e in errors:
                flash(e, "err")
            return _back("windows")
        automation.save_settings(new, session["user"])
        automation.log("settings", session["user"], "Chrome Windows Saved",
                       ", ".join(f"{label}: {new[key]}" for key, (label, _, _) in PARALLEL_FIELDS.items()))
        flash("Chrome Windows settings saved. Limits apply to new work.", "ok")
        return _back("windows")

    def _wa_values(values):
        """Settings -> 6. WhatsApp Setup: saved value, else the WhatsApp app's built-in default."""
        cfg = automation._cfg()
        cfg.apply_settings(force=True)
        d = cfg.ENV_DEFAULTS
        drive = cfg.get_gdrive_local_folders()

        def get(key):
            return str(values.get(key) or "").strip()
        return {"product": get("wa.product") or d["product"], "map_id": get("wa.map_id") or d["map_id"],
                "bp_folder": get("wa.bp_folder") or d["bp_folder"],
                "drive_folder": get("wa.drive_folder") or (drive[0] if drive else ""),
                "demo": (get("wa.demo") == "1") if get("wa.demo") else bool(d["demo"]),
                "d_product": d["product"], "d_map_id": d["map_id"], "d_bp_folder": d["bp_folder"],
                "d_drive_folder": drive[0] if drive else "", "drive_list": drive}

    @app.post("/settings/airline")
    def save_airline():
        key = request.form.get("airline", "")
        if key != "indigo":   # only IndiGo works for now
            return jsonify(ok=False, error="Coming soon"), 400
        automation.save_settings({"airline": key}, session["user"])
        automation.log("settings", session["user"], "Airline Saved", "IndiGo")
        return jsonify(ok=True, airline=key)

    @app.get("/settings/internet/url")
    def internet_url():
        import public_access
        url = public_access.urls().get("portal", "")
        return jsonify(url=url, running=bool(public_access.find_cloudflared()) and os.path.isfile(public_access.URLS_FILE))

    @app.post("/settings/theme")
    def save_theme():
        t = "dark" if request.form.get("theme") == "dark" else "light"
        automation.save_settings({"ui.theme": t}, session["user"])
        automation.log("settings", session["user"], "Theme Saved", "Dark Mode" if t == "dark" else "Light Mode")
        return jsonify(ok=True, theme=t)

    @app.post("/settings/whatsapp")
    def save_whatsapp():
        new = {k: request.form.get(k, "").strip() for k in ("wa.product", "wa.map_id", "wa.bp_folder", "wa.drive_folder")}
        if new["wa.map_id"] and not new["wa.map_id"].isdigit():
            flash("Mapping ID must be numbers only.", "err")
            return _back("whatsapp")
        if new["wa.drive_folder"] and not os.path.isdir(new["wa.drive_folder"]):
            flash("Google Drive Folder not found: " + new["wa.drive_folder"], "err")
            return _back("whatsapp")
        if new["wa.bp_folder"]:
            try:
                os.makedirs(new["wa.bp_folder"], exist_ok=True)
            except OSError:
                flash("Boarding Pass Folder cannot be created: " + new["wa.bp_folder"], "err")
                return _back("whatsapp")
        automation.save_settings(new, session["user"])
        import wa_setups
        wa_setups.sync_in_use(new, session["user"])   # list-la "In use" setup-um same values
        automation.log("settings", session["user"], "WhatsApp Setup Saved",
                       f"Product: {new['wa.product']}, MapId: {new['wa.map_id']}")
        flash("WhatsApp Setup saved. Next messages use the new Mapping ID.", "ok")
        return _back("whatsapp")

    @app.post("/settings/background")
    def save_background():
        on = "1" if request.form.get("chrome.hidden") else "0"
        automation.save_settings({"chrome.hidden": on}, session["user"])
        automation.log("settings", session["user"], "Background Mode Saved", "ON" if on == "1" else "OFF")
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=True, message="Background Mode " + ("ON — Chrome will run hidden." if on == "1"
                                                                    else "OFF — Chrome windows will be shown."))
        flash("Background Mode " + ("ON — Chrome will run hidden." if on == "1" else "OFF — Chrome windows will be shown.")
              + " Applies to the next Chrome window.", "ok")
        return _back("background")

    @app.post("/settings/password")
    def change_password():
        cur, new, again = (request.form.get(k, "") for k in ("current", "new", "confirm"))
        me = get_user(session["user"])
        if not me or not check_password_hash(me["password"], cur):
            flash("Current password is wrong.", "err")
        elif len(new) < MIN_PASSWORD:
            flash(f"New password must be at least {MIN_PASSWORD} characters.", "err")
        elif new != again:
            flash("New password and Confirm password do not match.", "err")
        else:
            _run("UPDATE settings_users SET PasswordHash = ?, UpdatedAt = NOW() WHERE UserKey = ?",
                 (generate_password_hash(new), _key(session["user"])))
            _edge(lambda e: e.remember(me["username"], new))
            flash("Password changed.", "ok")
        return _back("password")

    @app.post("/settings/users/add")
    def add_user():
        name, pw = request.form.get("username", "").strip(), request.form.get("password", "")
        if not USERNAME_RE.match(name):
            flash("Username: 3-40 letters / numbers (. _ @ - allowed, no spaces).", "err")
        elif len(pw) < MIN_PASSWORD:
            flash(f"Password must be at least {MIN_PASSWORD} characters.", "err")
        else:
            added = _run("INSERT IGNORE INTO settings_users (UserKey, Username, PasswordHash) VALUES (?, ?, ?)",
                         (_key(name), name, generate_password_hash(pw)))
            if added == 1:
                _edge(lambda e: e.remember(name, pw))
                flash(f"User '{name}' added.", "ok")
            else:
                flash(f"User '{name}' already exists.", "err")
        return _back("password")

    @app.post("/settings/users/delete")
    def delete_user():
        name = request.form.get("username", "")
        if _key(name) == _key(session["user"]):
            flash("You cannot remove the user you are logged in as.", "err")
        elif _run("DELETE FROM settings_users WHERE UserKey = ?", (_key(name),)) == 1:
            _edge(lambda e: e.forget(name))
            flash(f"User '{name}' removed.", "ok")
        else:
            flash("User not found.", "err")
        return _back("password")


# Automatic Time Setup form: key -> (label, min minutes, max minutes)
TIME_FIELDS = {
    "checkin.after_open_min": ("Web Checkin - start after check-in opens", 0, 24 * 60),
    "checkin.retry_min": ("Web Checkin - check again every", 5, 24 * 60),
    "bp.after_checkin_min": ("Boarding Pass - download after check-in", 0, 24 * 60),
    "bp.interval_min": ("Boarding Pass - check again every", 5, 24 * 60),
    "waas.delay_min": ("WhatsApp - send after download", 0, 7 * 24 * 60),
    "flown.after_dep_min": ("Flown - check after departure", 0, 7 * 24 * 60),
    "flown.retry_min": ("Flown - try again after", 5, 24 * 60),
}
COUNT_FIELDS = {
    "bp.max_checks": ("Boarding Pass - stop after", 1, 500),
    "flown.max_checks": ("Flown - stop after", 1, 50),
}
PARALLEL_FIELDS = {
    "checkin.parallel": ("Web Checkin", 1, 15),
    "bp.parallel": ("Boarding Pass", 1, 15),
    "flown.parallel": ("Flown", 1, 15),
}


def _as_unit(minutes: int) -> tuple:
    """90 -> (90, 'm'); 120 -> (2, 'h') - form-la hours / minutes-aa kaatta."""
    return (minutes // 60, "h") if minutes and minutes % 60 == 0 else (minutes, "m")


def _human(minutes: int) -> str:
    if minutes and minutes % 60 == 0:
        h = minutes // 60
        return f"{h} hour{'s' * (h != 1)}"
    return f"{minutes} min"


# ------------------------------------------------------------------- Pages ----
# Theme = Boarding Pass app-oda theme

BASE_CSS = """
  :root {
    --bg: var(--c-f4f6fb, #f4f6fb); --card: #ffffff; --soft: var(--c-f8f9fd, #f8f9fd); --line: var(--c-e5e8f1, #e5e8f1); --line-strong: var(--c-d3d8e6, #d3d8e6);
    --text: var(--c-0f172a, #0f172a); --text-2: var(--c-334155, #334155); --muted: var(--c-64748b, #64748b); --faint: var(--c-94a3b8, #94a3b8);
    --accent: #4f46e5; --accent-soft: var(--c-eef0ff, #eef0ff);
    --ok: var(--c-047857, #047857); --ok-soft: var(--c-ecfdf5, #ecfdf5); --ok-line: var(--c-a7f3d0, #a7f3d0);
    --err: var(--c-be123c, #be123c); --err-soft: var(--c-fff1f3, #fff1f3); --err-line: var(--c-fecdd3, #fecdd3);
    --grad: linear-gradient(135deg, #4f46e5 0%, #6366f1 45%, #0ea5e9 100%);
    --shadow: 0 1px 2px rgba(15, 23, 42, .04), 0 8px 24px rgba(15, 23, 42, .06);
    --radius: 16px;
    --font: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    color-scheme: light;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; }
  body {
    font-family: var(--font); color: var(--text); min-height: 100vh;
    background:
      radial-gradient(700px 400px at 0% 0%, rgba(99, 102, 241, .10), transparent 60%),
      radial-gradient(700px 420px at 100% 100%, rgba(14, 165, 233, .10), transparent 60%),
      var(--bg);
  }
  .card { background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); padding: 22px; box-shadow: var(--shadow); }
  .card h2 { font-size: 1rem; font-weight: 800; margin: 0 0 4px; }
  .sub { color: var(--muted); font-size: .84rem; margin: 0 0 16px; line-height: 1.5; }
  .logo { width: 52px; height: 52px; border-radius: 15px; display: grid; place-items: center; background: var(--grad);
          box-shadow: 0 8px 20px rgba(79, 70, 229, .3); flex: none; }
  .logo svg { width: 28px; height: 28px; color: #fff; transform: rotate(45deg); }
  label { display: block; font-size: .72rem; color: var(--muted); margin: 14px 0 6px; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; }
  input[type=text], input[type=password] {
    width: 100%; padding: 12px 14px; border-radius: 11px; border: 1px solid var(--line-strong); background: var(--card, #fff);
    color: var(--text); font: 600 .94rem var(--font); outline: none; transition: .2s;
  }
  input::placeholder { color: var(--c-b6bdcc, #b6bdcc); font-weight: 500; }
  input:focus { border-color: var(--accent); box-shadow: 0 0 0 4px rgba(79, 70, 229, .12); }
  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 8px; padding: 12px 18px; margin-top: 18px;
    border: 0; border-radius: 12px; cursor: pointer; font: 700 .94rem var(--font); color: #fff; text-decoration: none;
    background: var(--grad); box-shadow: 0 6px 16px rgba(79, 70, 229, .28); transition: .2s ease;
  }
  .btn:hover { transform: translateY(-1px); box-shadow: 0 10px 22px rgba(79, 70, 229, .35); }
  .btn.block { width: 100%; }
  .btn.ghost { background: var(--card, #fff); color: var(--text-2); border: 1px solid var(--line-strong); box-shadow: none; }
  .btn.ghost:hover { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .btn.danger { background: var(--card, #fff); color: var(--err); border: 1px solid var(--err-line); box-shadow: none; padding: 7px 12px; margin: 0; font-size: .8rem; }
  .btn.danger:hover { background: var(--err-soft); }
  .msg { padding: 11px 14px; border-radius: 11px; font-size: .86rem; font-weight: 600; margin-bottom: 14px; }
  .msg.err { background: var(--err-soft); color: var(--err); border: 1px solid var(--err-line); }
  .msg.ok { background: var(--ok-soft); color: var(--ok); border: 1px solid var(--ok-line); }
"""

PLANE = ('<svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19'
         'l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg>')

# Phone-la app-aa install panna (PWA): portal page + login page rendu-layum podurom
PWA_HEAD = """  <link rel="manifest" href="/manifest.webmanifest">
  <meta name="theme-color" content="#4f46e5">
  <meta name="mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-capable" content="yes">
  <meta name="apple-mobile-web-app-title" content="TeSePr">
  <meta name="apple-mobile-web-app-status-bar-style" content="default">
  <link rel="apple-touch-icon" href="/static/icons/apple-180.png?v=7">"""

LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="color-scheme" content="light">
  <title>Login · TeSePr</title>
  <link rel="icon" type="image/png" sizes="64x64" href="/static/icons/favicon-64.png?v=7">
""" + PWA_HEAD + """
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <script>
    // Settings frame-kulla session mudinjaa, login page full window-la varanum
    try { if (window.top !== window.self) window.top.location.href = "/login"; } catch (e) {}
  </script>
  <style>
    {{ css|safe }}
    body { display: grid; place-items: center; padding: 24px 16px; min-height: 100vh; box-sizing: border-box; }
    .lg { width: 100%; max-width: 900px; display: grid; grid-template-columns: 1fr 1fr; border-radius: 24px; overflow: hidden;
          background: var(--card); border: 1px solid var(--line); box-shadow: 0 24px 60px rgba(15, 23, 42, .12); }
    .lg-brand { position: relative; padding: 40px 36px; color: #fff; background: #0f1226; overflow: hidden;
                display: flex; flex-direction: column; gap: 26px; }
    .lg-brand::before { content: ""; position: absolute; width: 380px; height: 380px; right: -150px; top: -150px; border-radius: 50%;
                        background: radial-gradient(circle, rgba(99, 102, 241, .55), transparent 65%); }
    .lg-brand::after { content: ""; position: absolute; width: 320px; height: 320px; left: -120px; bottom: -140px; border-radius: 50%;
                       background: radial-gradient(circle, rgba(14, 165, 233, .4), transparent 65%); }
    .lg-brand > * { position: relative; }
    .lg-brand img { height: 58px; width: auto; align-self: flex-start; }
    .lg-brand h2 { margin: 6px 0 0; font-size: 1.55rem; line-height: 1.25; font-weight: 800; letter-spacing: -.02em; }
    .lg-brand h2 span { background: linear-gradient(90deg, #a5b4fc, #38bdf8); -webkit-background-clip: text; background-clip: text; color: transparent; }
    .lg-feat { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; }
    .lg-feat li { display: flex; align-items: center; gap: 12px; font-weight: 600; font-size: .92rem; color: #dbe0f0; }
    .lg-feat i { width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center; flex: none;
                 background: rgba(255, 255, 255, .08); border: 1px solid rgba(255, 255, 255, .12); font-style: normal; }
    .lg-feat svg { width: 17px; height: 17px; color: #a5b4fc; }
    .lg-form { padding: 44px 40px; display: flex; flex-direction: column; justify-content: center; }
    .lg-form .mlogo { display: none; }
    .lg-form h1 { margin: 0; font-size: 1.55rem; font-weight: 800; letter-spacing: -.02em; color: var(--text); }
    .lg-form .sub { margin: 6px 0 22px; color: var(--muted); font-size: .9rem; }
    .fld { position: relative; }
    .fld > svg { position: absolute; left: 14px; top: 50%; transform: translateY(-50%); width: 18px; height: 18px; color: var(--faint);
                 pointer-events: none; transition: color .2s; }
    .fld:focus-within > svg { color: var(--accent); }
    .fld input { padding-left: 44px !important; }
    input:-webkit-autofill, input:-webkit-autofill:hover, input:-webkit-autofill:focus {
      -webkit-box-shadow: 0 0 0 40px var(--card) inset !important; -webkit-text-fill-color: var(--text) !important;
      caret-color: var(--text); transition: background-color 9999s; }
    .pw input { padding-right: 48px; }
    .pw input::-ms-reveal, .pw input::-ms-clear { display: none; }
    .pw button { position: absolute; right: 6px; top: 50%; transform: translateY(-50%); border: 0; background: none;
                 color: var(--muted); cursor: pointer; padding: 8px; border-radius: 8px; display: grid; place-items: center; }
    .pw button:hover { color: var(--accent); background: var(--accent-soft); }
    .pw button svg { width: 20px; height: 20px; }
    .pw button .eye-off, .pw button.on .eye { display: none; }
    .pw button.on .eye-off { display: block; }
    .lg-form .btn.block { margin-top: 22px; min-height: 48px; font-size: 1rem; }
    .lg-form .btn.block svg { width: 18px; height: 18px; }
    .lg-foot { margin-top: 18px; text-align: center; color: var(--faint); font-size: .76rem; font-weight: 600; }
    @media (max-width: 820px) {
      .lg { grid-template-columns: 1fr; max-width: 420px; }
      .lg-brand { display: none; }
      .lg-form { padding: 30px 24px; }
      .lg-form .mlogo { display: block; height: 52px; width: auto; margin: 0 auto 18px; }
      .lg-form h1, .lg-form .sub { text-align: center; }
    }
    @media (max-width: 480px) {
      body { padding: 16px 12px; align-content: center; }
      input[type=text], input[type=password] { font-size: 16px; padding: 13px 14px; }   /* iPhone zoom aagaadhu */
      .pw input { padding-right: 52px; }
      .pw button { padding: 10px; }
    }
  </style>
</head>
<body>
  <main class="lg">
    <section class="lg-brand" aria-hidden="true">
      <img src="/static/brand/tesepr-logo-dark.png?v=3" alt="">
      <h2>Every passenger, <span>check-in to flown</span> — in one place.</h2>
      <ul class="lg-feat">
        <li><i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg></i>Web Checkin</li>
        <li><i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg></i>Boarding Pass Download</li>
        <li><i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.1-5.6A8.4 8.4 0 1 1 21 11.5z"/></svg></i>WhatsApp Sender</li>
        <li><i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 22h20"/><path d="M6.4 17.5 3 12l2-1 3 2 4-2-5-7 2.5-1 7.5 5.5 3.6-1.6a1.8 1.8 0 0 1 1.5 3.3L7.6 17.4a1 1 0 0 1-1.2.1z"/></svg></i>Flown / Un-Flown Check</li>
      </ul>
    </section>
    <form class="lg-form" method="post" autocomplete="on">
      <img class="mlogo brandimg" src="/static/brand/tesepr-logo.png?v=3" alt="TeSePr">
      <h1>Welcome 👋</h1>
      <p class="sub">Log in to your TeSePr account</p>
      {% if error %}<div class="msg err">{{ error }}</div>{% endif %}
      <label for="username" style="margin-top:0">Username</label>
      <div class="fld">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>
        <input id="username" name="username" type="text" value="{{ username }}" placeholder="Enter your username"
               autocomplete="username" required {% if not username %}autofocus{% endif %}>
      </div>
      <label for="password">Password</label>
      <div class="fld pw">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
        <input id="password" name="password" type="password" placeholder="Enter your password" autocomplete="current-password"
               required {% if username %}autofocus{% endif %}>
        <button type="button" id="showPw" title="Show password" aria-label="Show password">
          <svg class="eye" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>
          <svg class="eye-off" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.9 17.9A10.4 10.4 0 0 1 12 19c-6.5 0-10-7-10-7a18.5 18.5 0 0 1 5.1-5.9M9.9 5.2A9.4 9.4 0 0 1 12 5c6.5 0 10 7 10 7a18.6 18.6 0 0 1-2.2 3.2M14.1 14.1a3 3 0 1 1-4.2-4.2"/><path d="M2 2l20 20"/></svg>
        </button>
      </div>
      <button class="btn block" type="submit">Log in <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg></button>
      <p class="lg-foot">TeSePr · Travel automation</p>
    </form>
  </main>
  <script>
    const pw = document.getElementById("password"), sb = document.getElementById("showPw");
    sb.addEventListener("click", () => {
      const show = pw.type === "password";
      pw.type = show ? "text" : "password";
      sb.classList.toggle("on", show);   // on = password theriyudhu -> eye-off icon
      sb.title = show ? "Hide password" : "Show password";
      sb.setAttribute("aria-label", sb.title);
      pw.focus();
    });
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  </script>
</body>
</html>"""

SETTINGS_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="color-scheme" content="light">
  <title>Settings · TeSePr</title>
  <link rel="icon" type="image/png" sizes="64x64" href="/static/icons/favicon-64.png?v=7">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    {{ css|safe }}
    .wrap { padding: 18px 24px 28px; display: flex; flex-direction: column; gap: 16px; }
    header { display: flex; align-items: center; gap: 12px; }
    header .logo { width: 46px; height: 46px; border-radius: 13px; }
    header h1 { margin: 0; font-size: 1.35rem; font-weight: 800; letter-spacing: -.02em; }
    header p { margin: 2px 0 0; color: var(--muted); font-size: .84rem; }
    .layout { display: grid; grid-template-columns: 272px minmax(0, 1fr); gap: 16px; align-items: start; }

    /* Left menu */
    .side { padding: 8px; display: flex; flex-direction: column; gap: 4px; position: sticky; top: 12px; }
    .side a { display: flex; align-items: center; gap: 10px; padding: 11px 12px; border-radius: 11px; text-decoration: none;
              color: var(--text-2); font-weight: 700; font-size: .9rem; transition: .15s ease; }
    .side a svg { width: 18px; height: 18px; flex: none; color: var(--muted); }
    .side a:hover { background: var(--soft); color: var(--accent); }
    .side a:hover svg { color: var(--accent); }
    .side a.active { background: var(--grad); color: #fff; box-shadow: 0 6px 16px rgba(79, 70, 229, .25); }
    .side a.active svg { color: #fff; }
    .side .n { width: 22px; height: 22px; border-radius: 7px; display: grid; place-items: center; font-size: .72rem;
               background: var(--accent-soft); color: var(--accent); flex: none; }
    .side a.active .n { background: rgba(255, 255, 255, .22); color: #fff; }

    .grid { display: grid; grid-template-columns: minmax(0, 380px) minmax(0, 1fr); gap: 16px; align-items: start; }
    .row2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    table { width: 100%; border-collapse: collapse; font-size: .86rem; }
    th, td { padding: 10px 12px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
    tr:last-child td { border-bottom: 0; }
    th { background: var(--soft); font-size: .68rem; font-weight: 800; color: var(--muted); text-transform: uppercase; letter-spacing: .07em; white-space: nowrap; }
    td { font-weight: 600; color: var(--text-2); }
    td.when { color: var(--muted); font-weight: 500; white-space: nowrap; }
    td.detail { font-weight: 500; color: var(--muted); line-height: 1.45; overflow-wrap: anywhere; }
    .tw { border: 1px solid var(--line); border-radius: 12px; overflow: auto; }
    .you { font-size: .7rem; font-weight: 700; color: var(--accent); background: var(--accent-soft); border: 1px solid var(--c-dcdfff, #dcdfff);
           padding: 2px 8px; border-radius: 99px; margin-left: 6px; }
    .add { margin-top: 18px; padding-top: 16px; border-top: 1px dashed var(--line); }
    .add .row2 { align-items: end; }

    /* Automatic Time Setup */
    .auto-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
    .ac { display: flex; flex-direction: column; gap: 0; transition: .2s ease; }
    .ac.off .fields { opacity: .45; pointer-events: none; }
    .ac-head { display: flex; align-items: center; gap: 12px; }
    .ac-icon { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; flex: none;
               background: var(--accent-soft); color: var(--accent); }
    .ac-icon svg { width: 20px; height: 20px; }
    .ac-head h2 { margin: 0; flex: 1; }
    .ac-head small { display: block; font-size: .76rem; color: var(--muted); font-weight: 600; margin-top: 2px; }
    .how { margin: 14px 0 4px; padding: 10px 12px; background: var(--soft); border: 1px solid var(--line); border-radius: 11px;
           font-size: .8rem; color: var(--text-2); line-height: 1.5; }
    .field { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 12px 0;
             border-bottom: 1px dashed var(--line); }
    .field:last-child { border-bottom: 0; padding-bottom: 0; }
    .field .t { font-size: .86rem; font-weight: 700; color: var(--text); }
    .field .t span { display: block; font-size: .76rem; color: var(--muted); font-weight: 500; margin-top: 2px; }
    .amt { display: flex; align-items: center; border: 1px solid var(--line-strong); border-radius: 11px; overflow: hidden; background: var(--card, #fff); }
    .amt:focus-within { border-color: var(--accent); box-shadow: 0 0 0 4px rgba(79, 70, 229, .12); }
    .amt input { width: 78px; border: 0 !important; box-shadow: none !important; border-radius: 0; padding: 9px 10px; text-align: right; }
    .amt select, .amt .unit { border: 0; border-left: 1px solid var(--line); background: var(--soft); font: 700 .82rem var(--font);
                              color: var(--text-2); padding: 9px 10px; outline: none; cursor: pointer; }
    .amt .unit { cursor: default; }
    input[type=number] { font: 700 .94rem var(--font); color: var(--text); outline: none; }
    .switch { position: relative; width: 46px; height: 26px; flex: none; }
    .switch input { position: absolute; opacity: 0; inset: 0; margin: 0; cursor: pointer; z-index: 1; }
    .switch span { position: absolute; inset: 0; border-radius: 99px; background: var(--c-cbd5e1, #cbd5e1); transition: .2s ease; }
    .switch span::after { content: ""; position: absolute; top: 3px; left: 3px; width: 20px; height: 20px; border-radius: 50%;
                          background: var(--card, #fff); box-shadow: 0 1px 3px rgba(15, 23, 42, .25); transition: .2s ease; }
    .switch input:checked + span { background: var(--grad); }
    .switch input:checked + span::after { transform: translateX(20px); }
    .switch input:focus-visible + span { box-shadow: 0 0 0 4px rgba(79, 70, 229, .2); }
    .state { font-size: .72rem; font-weight: 800; min-width: 26px; color: var(--muted); }
    .ac:not(.off) .state { color: var(--ok); }
    .inbar { display: flex; justify-content: flex-end; margin-top: 16px; }
    .inbar .btn { margin: 0; min-width: 120px; }
    .inbar.outside { margin-top: 14px; padding-right: 84px; }   /* right-bottom robot button-ku idam */
    @media (max-width: 760px) { .inbar .btn { width: 100%; min-height: 46px; } .inbar.outside { padding-right: 64px; } }
    .savebar { position: sticky; bottom: 0; margin-top: 16px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
               padding: 12px 16px; background: var(--glass, rgba(255, 255, 255, .92)); backdrop-filter: blur(6px); }
    .savebar p { margin: 0; font-size: .8rem; color: var(--muted); }
    .savebar .btn { margin: 0; }
    /* Right-bottom robot (TeSePr Assistant) button-ku idam: Save konjam left-la */
    .savebar { padding-right: 96px; }

    /* Records */
    .chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
    .chip { padding: 7px 13px; border-radius: 99px; border: 1px solid var(--line-strong); background: var(--card, #fff); color: var(--text-2);
            text-decoration: none; font-size: .8rem; font-weight: 700; }
    .chip:hover { border-color: var(--accent); color: var(--accent); }
    .chip.active { background: var(--grad); background-origin: border-box; color: #fff; border-color: transparent; }
    .tag { display: inline-block; font-size: .7rem; font-weight: 800; padding: 3px 9px; border-radius: 99px; white-space: nowrap;
           background: var(--accent-soft); color: var(--accent); }
    .tag.checkin { background: var(--c-eef0ff, #eef0ff); color: #4338ca; }
    .tag.bp { background: var(--c-e0f2fe, #e0f2fe); color: #0369a1; }
    .tag.waas { background: var(--c-dcfce7, #dcfce7); color: var(--c-15803d, #15803d); }
    .tag.flown { background: var(--c-fef3c7, #fef3c7); color: var(--c-b45309, #b45309); }
    .tag.settings { background: var(--c-f1f5f9, #f1f5f9); color: var(--c-475569, #475569); }
    /* Records: page-wise summary cards + filter */
    /* Page colours (same as the .tag colours) */
    .k-checkin { --c: #4f46e5; --cs: var(--c-eef0ff, #eef0ff); }
    .k-bp { --c: #0284c7; --cs: var(--c-e0f2fe, #e0f2fe); }
    .k-waas { --c: #16a34a; --cs: var(--c-dcfce7, #dcfce7); }
    .k-flown { --c: var(--c-d97706, #d97706); --cs: var(--c-fef3c7, #fef3c7); }
    .k-settings { --c: var(--c-475569, #475569); --cs: var(--c-f1f5f9, #f1f5f9); }
    .rsum { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin: 4px 0 16px; }
    .rcard { position: relative; overflow: hidden; text-align: left;
             padding: 15px 15px 14px; border-radius: 14px; border: 1px solid var(--line); background: var(--card, #fff);
             cursor: pointer; font: inherit; color: var(--text); transition: .15s ease; display: flex; flex-direction: column; gap: 12px;
             box-shadow: 0 1px 2px rgba(15, 23, 42, .04); background: linear-gradient(180deg, var(--cs) -70%, #fff 55%); }
    .rcard::before { content: ""; position: absolute; inset: 0 0 auto 0; height: 3px; background: var(--c); opacity: .85; }
    .rcard:hover { border-color: var(--c); transform: translateY(-1px); box-shadow: 0 8px 20px rgba(15, 23, 42, .07); }
    .rcard.on { border-color: var(--c); box-shadow: 0 0 0 3px var(--cs), 0 8px 20px rgba(15, 23, 42, .07); }
    .rcard .rh { display: flex; align-items: center; gap: 11px; position: relative; z-index: 1; min-width: 0; }
    .ricon { width: 38px; height: 38px; border-radius: 11px; display: grid; place-items: center; flex: none;
             background: var(--cs); color: var(--c); }
    .ricon svg { width: 19px; height: 19px; }
    .rcard .rt { min-width: 0; }
    .rcard .rt b { display: block; font-size: .95rem; font-weight: 800; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .rcard .rt small { display: block; font-size: .74rem; color: var(--muted); font-weight: 600; margin-top: 1px; white-space: nowrap; }
    .rnums { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; position: relative; z-index: 1; }
    .rnum { border-radius: 10px; padding: 8px 4px 7px; text-align: center; min-width: 0; }
    .rnum b { display: block; font-size: 1.3rem; font-weight: 800; line-height: 1.1; }
    .rnum span { display: block; font-size: .6rem; font-weight: 800; text-transform: uppercase; letter-spacing: .04em;
                 white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px; }
    .rnum.ok { background: var(--ok-soft); color: var(--ok); }
    .rnum.bad { background: var(--err-soft); color: var(--err); }
    .rnum.wait { background: var(--c-fffbeb, #fffbeb); color: var(--c-b45309, #b45309); }
    .rnum.un { background: var(--c-f5f3ff, #f5f3ff); color: #7c3aed; }
    /* Toolbar: filter chips (left) + search (right) */
    .toolbar { display: flex; align-items: center; gap: 10px 14px; flex-wrap: wrap; margin-bottom: 12px; }
    .rfilter { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    .rfilter button { display: inline-flex; align-items: center; gap: 7px; border: 1px solid var(--line-strong); background: var(--card, #fff);
                      color: var(--text-2); border-radius: 999px; padding: 6px 7px 6px 13px; font: 700 .8rem var(--font);
                      cursor: pointer; transition: .15s ease; white-space: nowrap; }
    .rfilter button i { font-style: normal; min-width: 22px; padding: 1px 6px; border-radius: 99px; background: var(--soft);
                        border: 1px solid var(--line); color: var(--muted); font-size: .7rem; font-weight: 800; text-align: center; }
    .rfilter button:hover { border-color: var(--accent); color: var(--accent); }
    .rfilter button.on { background: var(--grad); background-origin: border-box; color: #fff; border-color: transparent; box-shadow: 0 4px 12px rgba(79, 70, 229, .25); }
    .rfilter button.on i { background: rgba(255, 255, 255, .22); border-color: transparent; color: #fff; }
    .rfilter .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c); margin-left: -3px; }
    .rfilter button.on .dot { background: var(--card, #fff); }
    /* App filter = dropdown (All 30 -> Web Checkin 14, Boarding Pass 3, ...) */
    .appdd { position: relative; flex: none; }
    /* App / Status dropdown button = All files / All dates maadhiri (white, border); count pill + select aana dot */
    .appbtn { padding: 0 11px 0 13px; }
    .appbtn i { font-style: normal; min-width: 22px; padding: 1px 6px; border-radius: 99px; background: var(--soft);
                border: 1px solid var(--line); color: var(--muted); font-size: .7rem; font-weight: 800; text-align: center; }
    .appbtn .dot { display: none; width: 8px; height: 8px; border-radius: 50%; background: var(--c); flex: none; }
    .appbtn.picked .dot { display: inline-block; }
    .appbtn.on i { background: var(--card, #fff); border-color: var(--accent); color: var(--accent); }
    .appdd .appmenu { position: absolute; top: calc(100% + 6px); left: 0; z-index: 60; flex-direction: column; flex-wrap: nowrap; align-items: stretch;
                      gap: 2px; min-width: 220px; padding: 6px; background: var(--card, #fff); border: 1px solid var(--line-strong);
                      border-radius: 14px; box-shadow: 0 18px 40px rgba(15, 23, 42, .16); }
    .appdd .appmenu[hidden] { display: none; }
    .appdd .appmenu button { width: 100%; justify-content: flex-start; border-color: transparent; border-radius: 10px; padding: 8px 8px 8px 12px; box-shadow: none; }
    .appdd .appmenu button i { margin-left: auto; }
    .appdd .appmenu button:not(.on):hover { background: var(--soft); }
    .st-good { --c: #10b981; } .st-bad { --c: #f43f5e; } .st-wait { --c: #f59e0b; }   /* Status dropdown dots */
    .appdd + .appdd { margin-left: 2px; }
    .fbar .toolbar { gap: 10px; }   /* App, Status, Files, Dates, Search: ore line */
    /* Status filter (Activity): one grouped control */
    .seg { display: inline-flex; flex-wrap: wrap; max-width: 100%; padding: 3px; gap: 2px; border-radius: 11px; background: var(--soft); border: 1px solid var(--line); }
    .seg button { display: inline-flex; align-items: center; gap: 6px; border: 0; background: none; border-radius: 8px; padding: 6px 11px;
                  font: 700 .78rem var(--font); color: var(--muted); cursor: pointer; white-space: nowrap; transition: .15s ease; }
    .seg button i { font-style: normal; font-size: .7rem; font-weight: 800; opacity: .75; }
    .seg button:hover { color: var(--text); }
    .seg button.on { background: var(--card, #fff); color: var(--text); box-shadow: 0 1px 3px rgba(15, 23, 42, .12); }
    /* Status filter: Success / Failed / Pending select panna andha chips mattum */
    body[data-fs="good"] .steps .st:not(.ok):not(.none),
    body[data-fs="bad"] .steps .st:not(.bad):not(.un):not(.none),
    body[data-fs="wait"] .steps .st:not(.wait):not(.none) { display: none; }
    body[data-fs="good"] .steps .sc:not(:has(.st.ok, .st.none))::after,
    body[data-fs="bad"] .steps .sc:not(:has(.st.bad, .st.un, .st.none))::after,
    body[data-fs="wait"] .steps .sc:not(:has(.st.wait, .st.none))::after { content: "—"; color: var(--faint); font-weight: 700; }
    .seg button[data-s=good].on { color: var(--ok); }
    .seg button[data-s=bad].on { color: var(--err); }
    .seg button[data-s=wait].on { color: var(--c-b45309, #b45309); }
    .toolbar.two .rfilter { flex: 1 1 100%; }
    .fbar { display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; padding: 12px; border-radius: 14px;
            background: var(--soft); border: 1px solid var(--line); }
    .fbar .toolbar { margin: 0; }
    .fbar .seg { background: var(--card, #fff); }
    .fbar .seg button.on { background: var(--accent-soft); box-shadow: none; }
    /* Date: custom calendar popover */
    .dpick { position: relative; }
    .dbtn { display: inline-flex; align-items: center; gap: 8px; height: 38px; padding: 0 11px; border-radius: 11px;
            border: 1px solid var(--line-strong); background: var(--card, #fff); font: 700 .8rem var(--font); color: var(--text-2);
            cursor: pointer; white-space: nowrap; transition: .15s ease; }
    .dbtn svg { width: 15px; height: 15px; color: var(--muted); flex: none; }
    .dbtn .chev { width: 14px; height: 14px; transition: transform .15s ease; }
    .dbtn:hover { border-color: var(--accent); }
    .dbtn:focus-visible { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px rgba(79, 70, 229, .18); }
    .dbtn[aria-expanded="true"] { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(79, 70, 229, .12); }
    .dbtn[aria-expanded="true"] .chev { transform: rotate(180deg); }
    .dbtn.on { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); }
    .dbtn.on svg { color: var(--accent); }
    .dpop { position: absolute; top: calc(100% + 8px); left: 0; z-index: 40; width: 520px; max-width: calc(100vw - 24px);
            display: grid; grid-template-columns: 150px minmax(0, 1fr); background: var(--card, #fff); border: 1px solid var(--line);
            border-radius: 16px; box-shadow: 0 24px 60px rgba(15, 23, 42, .18), 0 2px 6px rgba(15, 23, 42, .06);
            animation: rm-in .15s ease; overflow: hidden; }
    .dpop[hidden] { display: none; }
    .dp-presets { display: flex; flex-direction: column; gap: 2px; padding: 12px 8px; background: var(--soft); border-right: 1px solid var(--line); }
    .dp-presets button { text-align: left; border: 0; background: none; padding: 9px 12px; border-radius: 9px; cursor: pointer;
                         font: 700 .82rem var(--font); color: var(--text-2); transition: .12s ease; }
    .dp-presets button:hover { background: var(--card, #fff); color: var(--accent); }
    .dp-presets button.on { background: var(--accent-soft); color: var(--accent); }
    .dp-cal { padding: 14px 16px 10px; }
    .dp-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
    .dp-head b { font-size: .95rem; font-weight: 800; color: var(--text); }
    .dp-nav { width: 32px; height: 32px; border-radius: 9px; border: 1px solid var(--line); background: var(--card, #fff); color: var(--text-2);
              font: 700 1.2rem/1 var(--font); cursor: pointer; display: grid; place-items: center; padding-bottom: 3px; }
    .dp-nav:hover { border-color: var(--accent); color: var(--accent); }
    .dp-week, .dp-days { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); }
    .dp-week span { text-align: center; font-size: .66rem; font-weight: 800; color: var(--faint); text-transform: uppercase;
                    letter-spacing: .04em; padding-bottom: 6px; }
    .dp-days { row-gap: 3px; }
    .dp-d { position: relative; height: 36px; border: 0; background: none; cursor: pointer; font: 700 .82rem var(--font);
            color: var(--text); border-radius: 10px; }
    .dp-d:hover { background: var(--soft); box-shadow: inset 0 0 0 1px var(--line-strong); }
    .dp-d.out { color: var(--c-cbd5e1, #cbd5e1); }
    .dp-d.fut { color: var(--c-94a3b8, #94a3b8); }
    .dp-d.out.fut { color: var(--c-dbe1ea, #dbe1ea); }
    .dp-d.now { box-shadow: inset 0 0 0 2px var(--accent); color: var(--accent); }
    .dp-d.in { background: var(--accent-soft); border-radius: 0; color: var(--accent); }
    .dp-d.in:hover { background: var(--c-e0e4ff, #e0e4ff); box-shadow: none; }
    .dp-d.s, .dp-d.e { background: var(--accent); color: #fff; box-shadow: 0 4px 10px rgba(79, 70, 229, .3); }
    .dp-d.s { border-radius: 10px 0 0 10px; }
    .dp-d.e { border-radius: 0 10px 10px 0; }
    .dp-d.s.e { border-radius: 10px; }
    .dp-d.s:hover, .dp-d.e:hover { background: #4338ca; }
    .dp-foot { grid-column: 1 / -1; display: flex; align-items: center; gap: 8px; padding: 12px 14px; border-top: 1px solid var(--line);
               background: var(--c-fbfbfe, #fbfbfe); }
    .dp-sel { flex: 1; min-width: 0; font-size: .8rem; font-weight: 700; color: var(--text-2); white-space: nowrap; overflow: hidden;
              text-overflow: ellipsis; }
    .dp-foot .btn { margin: 0; padding: 8px 16px; font-size: .84rem; border-radius: 10px; }
    /* Clear / Apply left-la (right-bottom robot button maraikka koodaadhu); date range right-la */
    .dp-foot .btn { order: -1; }
    .dp-foot .dp-sel { text-align: right; padding-right: 56px; }
    @media (max-width: 600px) {
      .dpop { grid-template-columns: minmax(0, 1fr); width: calc(100vw - 24px); }
      .dp-presets { flex-direction: row; flex-wrap: wrap; gap: 4px; border-right: 0; border-bottom: 1px solid var(--line); padding: 10px; }
      .dp-presets button { padding: 6px 10px; border: 1px solid var(--line); background: var(--card, #fff); border-radius: 99px; font-size: .76rem; }
      .dp-cal { padding: 12px; }
      .dp-d { height: 34px; }
    }
    .freset { display: inline-flex; align-items: center; gap: 5px; border: 0; background: none; color: var(--err); cursor: pointer;
              font: 800 .8rem var(--font); padding: 6px 8px; border-radius: 8px; }
    .freset[hidden] { display: none; }
    .freset svg { width: 14px; height: 14px; }
    .freset:hover { background: var(--err-soft); }
    .fcount { margin-left: auto; font-size: .8rem; color: var(--muted); font-weight: 600; white-space: nowrap; }
    .fcount b { color: var(--text); font-weight: 800; }
    .sbox { position: relative; margin: 0 0 0 auto; text-transform: none; letter-spacing: 0; flex: 0 1 300px; min-width: 210px; }
    .sbox svg { position: absolute; left: 12px; top: 50%; width: 16px; height: 16px; transform: translateY(-50%); color: var(--faint);
                pointer-events: none; }
    .sbox input[type=text] { padding: 9px 12px 9px 36px; font-size: .86rem; border-radius: 11px; }
    .cnts { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
    .cnts .st { white-space: nowrap; }
    @media (max-width: 980px) { .rsum { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    @media (max-width: 600px) { .rsum { grid-template-columns: minmax(0, 1fr); } .sbox { flex: 1 1 100%; margin-left: 0; } }
    .act { font-weight: 800; display: inline-flex; align-items: baseline; gap: 7px; }
    .act::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; flex: none; transform: translateY(-1px); }
    .act.good { color: var(--ok); }
    .act.bad { color: var(--err); }
    .act.wait { color: var(--c-b45309, #b45309); }
    /* Clean tables (Records + Activity): sticky header, row hover */
    .tw.scroll { max-height: calc(100vh - 150px); }
    table.nice > thead th { position: sticky; top: 0; z-index: 2; box-shadow: inset 0 -1px 0 var(--line); border-bottom: 0;
                            background: var(--c-f3f5fa, #f3f5fa); }
    table.nice > tbody > tr:not(.none-row) { transition: background .12s ease; }
    table.nice > tbody > tr:not(.none-row):hover > td { background: var(--c-f8f9ff, #f8f9ff); }
    .dt b { display: block; color: var(--text); font-weight: 700; white-space: nowrap; }
    .dt small { display: block; color: var(--muted); font-weight: 600; font-size: .74rem; margin-top: 2px; white-space: nowrap; }
    /* Compact icon buttons with tooltip */
    .ib { position: relative; width: 32px; height: 32px; display: inline-grid; place-items: center; border-radius: 9px; cursor: pointer;
          background: var(--card, #fff); border: 1px solid var(--line-strong); color: var(--muted); transition: .15s ease; padding: 0; }
    .ib svg { width: 15px; height: 15px; }
    .ib.view:hover { color: var(--accent); border-color: var(--accent); background: var(--accent-soft); }
    .ib.edit:hover { color: var(--c-b45309, #b45309); border-color: #f59e0b; background: var(--c-fffbeb, #fffbeb); }
    .ib.delete:hover { color: var(--err); border-color: var(--err); background: var(--err-soft); }
    .ib[data-tip]::after { content: attr(data-tip); position: absolute; right: calc(100% + 8px); top: 50%; transform: translate(4px, -50%);
                           background: var(--c-0f172a, #0f172a); color: #fff; font: 700 .72rem var(--font); padding: 5px 9px; border-radius: 7px;
                           white-space: nowrap; opacity: 0; pointer-events: none; transition: .15s ease; z-index: 5; }
    .ib[data-tip]:hover::after, .ib[data-tip]:focus-visible::after { opacity: 1; transform: translate(0, -50%); }
    /* Records: S.No | ID | ... | Action */
    table.rec td { vertical-align: middle; padding: 10px 7px; }
    table.rec .st { padding: 3px 8px; font-size: .7rem; }
    table.rec .sno { color: var(--muted); font-weight: 700; }
    td.actions > div { display: flex; gap: 4px; align-items: center; white-space: nowrap; }
    .ab { display: inline-flex; align-items: center; gap: 4px; padding: 5px 7px; border-radius: 8px; cursor: pointer;
          font: 700 .72rem var(--font); background: var(--card, #fff); border: 1px solid var(--line-strong); color: var(--text-2); transition: .15s ease; }
    .ab svg { width: 13px; height: 13px; }
    .ab.view:hover { color: var(--accent); border-color: var(--accent); background: var(--accent-soft); }
    .ab.edit:hover { color: var(--c-b45309, #b45309); border-color: var(--c-fde68a, #fde68a); background: var(--c-fffbeb, #fffbeb); }
    .ab.delete { color: var(--err); border-color: var(--err-line); }
    .ab.delete:hover { background: var(--err-soft); }
    dialog#popBox { border: 0; border-radius: 16px; padding: 18px 20px 20px; width: min(1040px, calc(100vw - 32px));
                    box-shadow: 0 24px 60px rgba(15, 23, 42, .25); font-family: var(--font); color: var(--text); }
    dialog#popBox::backdrop { background: rgba(15, 23, 42, .35); }
    .rb-head h2.plain { color: var(--text); }
    table.pax.edit td { padding: 6px; }
    table.pax.edit input[type=text] { padding: 8px 10px; font-size: .84rem; border-radius: 9px; }
    table.pax.edit input[type=checkbox] { width: 18px; height: 18px; accent-color: var(--err); cursor: pointer; }
    /* Records: file -> passengers status */
    .rec-tools { margin-bottom: 12px; }
    .rec-tools input { max-width: 380px; }
    table.rec > thead th { white-space: normal; line-height: 1.35; padding: 9px 8px; vertical-align: bottom; }
    table.rec .fhead td { padding: 10px 8px; }
    table.rec .fhead { cursor: pointer; transition: background .15s ease; }
    table.rec .fhead:hover td { background: var(--soft); }
    table.rec .fhead td { vertical-align: middle; border-bottom: 1px solid var(--line); }
    table.rec .fid { font-weight: 800; color: var(--accent); }
    table.rec .ffrom { display: block; font-size: .7rem; color: var(--muted); font-weight: 600; margin-top: 2px; }
    table.rec .fname { display: block; white-space: nowrap; max-width: 165px; overflow: hidden; text-overflow: ellipsis; color: var(--text); }
    table.rec .fname + .tag { margin-top: 4px; }
    table.rec .cnt { display: block; margin-top: 4px; max-width: 96px; font-size: .7rem; color: var(--muted); font-weight: 600; }
    table.rec .chev svg { width: 16px; height: 16px; color: var(--muted); transition: transform .2s ease; }
    table.rec td { padding: 11px 6px; }
    table.rec > thead th { padding: 9px 6px; letter-spacing: .05em; }
    table.rec td:first-child, table.rec th:first-child, table.alog td:first-child, table.alog th:first-child { padding-left: 14px; }
    table.rec td:last-child, table.rec th:last-child, table.alog td:last-child, table.alog th:last-child { padding-right: 14px; }
    table.rec .fcell { min-width: 150px; }
    table.rec .fcell .fname { max-width: 180px; font-weight: 700; }
    table.rec .fmeta { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 7px; margin-top: 5px; }
    table.rec .fmeta .ffrom { display: inline; margin: 0; }
    table.rec .fmeta .tag { font-size: .66rem; padding: 2px 8px; }
    table.rec .pc { display: inline-grid; place-items: center; min-width: 30px; height: 26px; padding: 0 8px; border-radius: 8px;
                    background: var(--soft); border: 1px solid var(--line); color: var(--text); font-weight: 800; }
    table.rec th.c, table.rec td.c { text-align: center; }
    table.rec td.actions > div { gap: 4px; justify-content: flex-end; }
    table.rec .ib { width: 30px; height: 30px; }
    table.rec .st.none { color: var(--c-cbd5e1, #cbd5e1); }
    table.alog td { vertical-align: middle; padding: 11px 10px; }
    table.alog .ref { font-family: ui-monospace, Consolas, monospace; font-weight: 700; color: var(--text); letter-spacing: .02em; white-space: nowrap; }
    table.alog td.detail { min-width: 200px; }
    .sec-title .btn.danger svg { width: 14px; height: 14px; }
    /* Records (uploads + actions in one list) */
    .toolbar.segs { gap: 8px 10px; margin-top: -2px; }
    .badges { display: flex; flex-direction: column; align-items: flex-start; gap: 5px; }
    .mode { display: inline-flex; align-items: center; font: 800 .66rem var(--font); padding: 3px 8px; border-radius: 7px;
            border: 1px solid; white-space: nowrap; letter-spacing: .01em; }
    .mode.m-man { color: #4338ca; background: var(--c-eef0ff, #eef0ff); border-color: var(--c-c7d2fe, #c7d2fe); }
    .mode.m-def { color: var(--ok); background: var(--ok-soft); border-color: var(--ok-line); }
    .mode.m-set { color: var(--c-b45309, #b45309); background: var(--c-fffbeb, #fffbeb); border-color: var(--c-fde68a, #fde68a); }
    .mdot { width: 7px; height: 7px; border-radius: 50%; }
    .mdot.m-man { background: #6366f1; } .mdot.m-def { background: #10b981; } .mdot.m-set { background: #f59e0b; }
    .upb { display: inline-flex; align-items: center; gap: 5px; font: 800 .74rem var(--font); color: var(--text);
           background: var(--soft); border: 1px solid var(--line-strong); padding: 3px 9px 3px 7px; border-radius: 99px; white-space: nowrap; }
    .upb svg { width: 13px; height: 13px; color: var(--accent); }
    table.alog .fcell { min-width: 140px; }
    table.alog > thead th:nth-child(1) { width: 108px; } table.alog > thead th:nth-child(2) { width: 118px; }
    table.alog > thead th:nth-child(3) { width: 185px; } table.alog > thead th:nth-child(4) { width: 165px; }
    table.alog > thead th:nth-child(6) { width: 118px; }
    table.alog .fcell .fname { display: block; max-width: 170px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
                               color: var(--text); font-weight: 700; }
    table.alog .fsub { display: block; margin-top: 3px; font-size: .72rem; color: var(--muted); font-weight: 600; }
    table.alog .st { padding: 2px 8px; font-size: .68rem; }
    table.alog td.actions > div { display: flex; gap: 4px; justify-content: flex-end; }
    table.alog .ib { width: 30px; height: 30px; }
    table.alog > tbody.xrow { border-bottom: 1px solid var(--line); }
    table.alog > tbody.xrow > tr > td { border-bottom: 0; }
    table.alog > tbody.xrow:hover > tr > td { background: var(--c-f8f9ff, #f8f9ff); }
    table.alog > tbody.has2 > tr:first-child > td { padding-bottom: 6px; }
    table.alog tr.sub > td { padding-top: 0; padding-bottom: 12px; }
    .subbox { display: flex; flex-direction: column; gap: 8px; padding: 9px 12px; border-radius: 11px; background: var(--card, #fff);
              border: 1px solid var(--line); }
    .steps { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px 14px; }
    .step { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
    .step .sl { font-size: .6rem; font-weight: 800; color: var(--faint); text-transform: uppercase; letter-spacing: .06em; white-space: nowrap; }
    .step .sc { display: flex; flex-wrap: wrap; gap: 3px 4px; }
    .step .sl { font-size: .66rem; color: var(--text-2); }
    .airgrid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-top: 16px; }
    .air { position: relative; display: flex; flex-direction: column; gap: 10px; padding: 10px; border-radius: 16px; cursor: pointer;
           background: var(--card); border: 2px solid var(--line); text-align: left; font: inherit; color: var(--text); transition: .18s; }
    .air:hover { border-color: var(--c-c7d2fe, #c7d2fe); transform: translateY(-2px); box-shadow: var(--shadow); }
    .air.on { border-color: var(--accent); box-shadow: 0 0 0 4px rgba(79, 70, 229, .14); }
    .air.on::after { content: "✓"; position: absolute; top: -9px; right: -9px; width: 26px; height: 26px; border-radius: 50%;
                     display: grid; place-items: center; background: var(--grad); color: #fff; font-size: .8rem; font-weight: 800;
                     box-shadow: 0 4px 10px rgba(79, 70, 229, .35); }
    .air-logo { display: block; aspect-ratio: 16 / 9; border-radius: 11px; overflow: hidden; border: 1px solid var(--line); }
    .air-logo img { width: 100%; height: 100%; display: block; }
    .air .air-logo img[style*="contain"] { padding: 14px 16px; box-sizing: border-box; }
    .air-name { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-weight: 800; font-size: .92rem; padding: 0 4px 2px; }
    .air-name em { font-style: normal; font-size: .66rem; font-weight: 800; color: var(--muted); background: var(--soft);
                   border: 1px solid var(--line); padding: 3px 8px; border-radius: 999px; white-space: nowrap; }
    .toast { position: fixed; left: 50%; bottom: 28px; transform: translate(-50%, 20px); opacity: 0; pointer-events: none; z-index: 90;
             padding: 12px 20px; border-radius: 12px; font-weight: 700; font-size: .9rem; color: #fff; background: #0f172a;
             box-shadow: 0 12px 30px rgba(15, 23, 42, .3); transition: .25s ease; display: flex; align-items: center; gap: 8px; }
    .toast.show { opacity: 1; transform: translate(-50%, 0); }
    .toast.ok { background: #047857; } .toast.ok::before { content: "✓"; }
    .toast.soon { background: #b45309; } .toast.soon::before { content: "⏳"; }
    .toast.err { background: #be123c; }
    @media (max-width: 900px) { .airgrid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    .netbox { display: flex; gap: 10px; align-items: center; margin-top: 16px; flex-wrap: wrap; }
    .netbox code { flex: 1 1 280px; min-width: 0; padding: 13px 14px; border-radius: 12px; background: var(--soft);
                   border: 1px solid var(--line); font: 700 .95rem ui-monospace, Consolas, monospace; color: var(--accent);
                   overflow-wrap: anywhere; }
    .netbox .btn { margin: 0; min-width: 110px; }
    .netbox .btn:disabled { opacity: .5; cursor: default; transform: none; }
    .netnotes { margin: 14px 0 0; padding-left: 18px; color: var(--muted); font-size: .84rem; line-height: 1.7; }
    .themes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-top: 16px; }
    .thm { display: flex; flex-direction: column; gap: 12px; padding: 12px; border-radius: 16px; cursor: pointer; text-align: left;
           background: var(--card); border: 2px solid var(--line); font: 700 .92rem var(--font); color: var(--text); transition: .2s; }
    .thm:hover { border-color: var(--c-c7d2fe, #c7d2fe); }
    .thm.on { border-color: var(--accent); box-shadow: 0 0 0 4px rgba(79, 70, 229, .14); }
    .thm .tn { display: flex; align-items: center; gap: 8px; }
    .thm .tn svg { width: 18px; height: 18px; color: var(--accent); }
    .thm.on .tn::after { content: "✓"; margin-left: auto; width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center;
                         background: var(--grad); color: #fff; font-size: .75rem; }
    .pv { display: grid; grid-template-columns: 26% 1fr; grid-template-rows: 18px 1fr 1fr; gap: 6px; height: 110px; padding: 8px;
          border-radius: 11px; }
    .pv i { grid-column: 1 / -1; border-radius: 5px; }
    .pv b { border-radius: 6px; } .pv b:nth-of-type(1) { grid-row: 2 / 4; }
    .pv.light { background: #f4f6fb; border: 1px solid #e5e8f1; } .pv.light i, .pv.light b { background: #fff; border: 1px solid #e5e8f1; }
    .pv.dark { background: #090c1a; border: 1px solid #232a4d; } .pv.dark i, .pv.dark b { background: #0f1226; border: 1px solid #232a4d; }
    .pv i { background-image: linear-gradient(90deg, #4f46e5 0 18%, transparent 18%) !important; }
    @media (max-width: 560px) { .themes { grid-template-columns: 1fr; } }
    .stime { list-style: none; margin: 4px 0 0; padding: 6px 0 0; border-top: 1px dashed var(--line); display: flex; flex-direction: column; gap: 3px; }
    .stime li { display: grid; grid-template-columns: 12px minmax(0, 1fr) auto; align-items: center; gap: 6px; font-size: .74rem;
                color: var(--muted); font-weight: 600; line-height: 1.35; min-height: 19px; padding-right: 10px; }
    .stime li span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .stime li svg { width: 12px; height: 12px; flex: none; color: var(--accent); }
    .stime li b { color: var(--text); font-weight: 800; white-space: nowrap; }
    @media (max-width: 760px) { .steps { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    .times { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: .75rem; color: var(--text-2); line-height: 1.4; }
    .times .tl { font-size: .62rem; font-weight: 800; color: var(--faint); text-transform: uppercase; letter-spacing: .06em; margin-right: 2px; }
    .tg { display: inline-flex; align-items: center; gap: 6px; padding: 4px 11px; border-radius: 999px; white-space: nowrap;
          background: var(--card, #fff); border: 1px solid var(--line); font-weight: 600; color: var(--text-2); cursor: default; }
    .tg i { width: 7px; height: 7px; border-radius: 50%; background: var(--c, var(--line-strong)); flex: none; }
    .tg b { color: var(--text); font-weight: 800; }
    .times.once .tg { color: var(--muted); }
    .btn.danger:disabled { opacity: .45; cursor: not-allowed; transform: none; }
    .fsel { height: 38px; max-width: 320px; padding: 0 32px 0 12px; border-radius: 10px; border: 1px solid var(--line);
            background: var(--card, #fff) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2.4' stroke-linecap='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E") no-repeat right 10px center / 14px;
            -webkit-appearance: none; appearance: none; font: 600 .82rem var(--font); color: var(--text); cursor: pointer;
            text-overflow: ellipsis; }
    .fsel.on { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(79, 70, 229, .14); color: var(--accent); }
    .sec-title .xbtn { width: auto; margin: 0; padding: 8px 14px; font-size: .82rem; display: inline-flex; align-items: center;
                       gap: 6px; text-decoration: none; white-space: nowrap; }
    @media (max-width: 1400px) { table.rec .sno-col { display: none; } table.rec .fcell .fname { max-width: 160px; } }
    tbody.frow.open .chev svg { transform: rotate(180deg); }
    tbody.frow.open .fhead td { background: var(--accent-soft); }
    .fpax { display: none; }
    tbody.frow.open .fpax { display: table-row; }
    .fpax > td { padding: 0 12px 14px; background: var(--accent-soft); border-bottom: 1px solid var(--line); }
    table.pax { background: var(--card, #fff); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; border-collapse: separate; border-spacing: 0; }
    table.pax th { font-size: .64rem; padding: 8px 10px; }
    table.pax td { padding: 8px 10px; font-size: .82rem; vertical-align: middle; }
    .mono { font-family: ui-monospace, Consolas, monospace; letter-spacing: .04em; }
    .st { display: inline-flex; align-items: center; gap: 5px; font: 800 .72rem var(--font); padding: 4px 10px; border-radius: 99px;
          border: 1px solid transparent; white-space: nowrap; }
    .st::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
    .st.ok { color: var(--ok); background: var(--ok-soft); border-color: var(--ok-line); }
    .st.wait { color: var(--c-b45309, #b45309); background: var(--c-fffbeb, #fffbeb); border-color: var(--c-fde68a, #fde68a); }
    .st.bad { color: var(--err); background: var(--err-soft); border-color: var(--err-line); cursor: pointer; }
    button.st.bad:hover { box-shadow: 0 0 0 3px rgba(190, 18, 60, .15); }
    button.st.bad::after { content: "ⓘ"; font-weight: 700; }
    .st.un { color: #7c3aed; background: var(--c-f5f3ff, #f5f3ff); border-color: var(--c-ddd6fe, #ddd6fe); }
    .st.none { color: var(--faint); background: none; padding-left: 4px; }
    .st.na { color: var(--muted, #64748b); background: var(--soft, #f1f5f9); border-color: var(--line, #e2e8f0); }   /* Not Processed */
    .st.none::before { display: none; }
    dialog#remarkBox { border: 0; border-radius: 16px; padding: 18px 20px 20px; width: min(560px, calc(100vw - 32px));
                       box-shadow: 0 24px 60px rgba(15, 23, 42, .25); font-family: var(--font); color: var(--text); }
    dialog#remarkBox::backdrop { background: rgba(15, 23, 42, .35); }
    .rb-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
    .rb-head h2 { margin: 0; font-size: 1rem; color: var(--err); }
    #rbList { display: flex; flex-direction: column; gap: 8px; max-height: 60vh; overflow: auto; }
    .rb-item { border: 1px solid var(--err-line); background: var(--err-soft); border-radius: 10px; padding: 10px 12px; }
    .rb-item b { font-size: .84rem; }
    .rb-item p { margin: 4px 0 0; font-size: .84rem; color: var(--text-2); line-height: 1.5; }
    .del { border: 1px solid transparent; background: none; color: var(--faint); cursor: pointer; padding: 6px; border-radius: 8px;
           display: inline-grid; place-items: center; transition: .15s ease; }
    .del svg { width: 15px; height: 15px; }
    .del:hover { color: var(--err); background: var(--err-soft); border-color: var(--err-line); }
    .empty { padding: 26px; text-align: center; color: var(--muted); font-size: .86rem; }
    /* Retry: reason popup + View table */
    .fbad { display: inline-flex; align-items: center; gap: 4px; }
    .rtry { display: inline-flex; align-items: center; gap: 4px; padding: 3px 9px 3px 7px; border-radius: 99px; cursor: pointer;
            font: 800 .7rem var(--font); color: var(--accent); background: var(--accent-soft); border: 1px solid var(--c-c7d2fe, #c7d2fe);
            white-space: nowrap; transition: .15s ease; }
    .rtry svg { width: 12px; height: 12px; }
    .rtry:hover { background: var(--accent); color: #fff; border-color: var(--accent); }
    .rb-item.has-retry { display: grid; grid-template-columns: minmax(0, 1fr) auto; column-gap: 12px; align-items: center; }
    .rb-item.has-retry > p { grid-column: 1; }
    .rb-item.has-retry > .rtry { grid-column: 2; grid-row: 1 / span 2; padding: 6px 12px 6px 10px; font-size: .76rem; }
    .rb-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 14px; padding-top: 14px;
               border-top: 1px solid var(--line); }
    .rb-foot[hidden] { display: none; }
    .rb-foot > span { font-size: .82rem; color: var(--muted); font-weight: 600; }
    .rb-foot .btn { margin: 0; padding: 10px 16px; font-size: .86rem; }
    .rb-foot .btn svg { width: 15px; height: 15px; }
    /* Retry -> Manual / Automatic popup (Web Checkin page maadhiriye) */
    dialog#runBox { border: 0; padding: 0; background: transparent; max-width: calc(100vw - 32px); max-height: calc(100vh - 32px);
                    overflow: visible; font-family: var(--font); color: var(--text); }
    dialog#runBox::backdrop { background: rgba(15, 23, 42, .5); backdrop-filter: blur(4px); }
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
                                        font-size: 1.5rem; font-weight: 700; color: var(--faint); box-shadow: none; }
    .rm-opt .ri { width: 46px; height: 46px; border-radius: 14px; display: grid; place-items: center; flex: none; }
    .rm-opt .ri svg { width: 22px; height: 22px; }
    .rm-opt.m .ri { background: var(--accent-soft); color: var(--accent); }
    .rm-opt.a .ri { background: var(--ok-soft); color: var(--ok); }
    .rm-opt.d .ri { background: var(--c-fffbeb, #fffbeb); color: var(--c-b45309, #b45309); }
    .rm-opt b { display: block; font-size: 1rem; font-weight: 800; margin-bottom: 3px; }
    .rm-opt small { color: var(--muted); font-size: .82rem; line-height: 1.45; display: block; }
    .rt-title { display: flex; align-items: center; gap: 8px; margin: 20px 0 10px; font-size: .78rem; font-weight: 800;
                color: var(--text-2); text-transform: uppercase; letter-spacing: .06em; }
    .rt-title::after { content: ""; flex: 1; height: 1px; background: var(--line); }
    .rt { display: grid; gap: 10px; }
    .rt-wait { padding: 18px; text-align: center; color: var(--muted); font-size: .84rem; font-weight: 600; border: 1px dashed var(--line-strong);
               border-radius: 14px; }
    .rt-wait.err { color: var(--err); border-color: var(--err-line); background: var(--err-soft); }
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
    .rt-f label { display: block; margin: 0 0 6px; font-size: .74rem; font-weight: 700; color: var(--muted); text-transform: none;
                  letter-spacing: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .ig { display: inline-flex; align-items: stretch; height: 40px; border: 1.5px solid var(--line-strong); border-radius: 11px;
          background: var(--card, #fff); overflow: hidden; transition: .15s ease; }
    .ig:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(79, 70, 229, .14); }
    .ig input { width: 64px; border: 0; outline: none; padding: 0 10px; font: 800 .98rem var(--font); color: var(--text);
                background: transparent; text-align: center; -moz-appearance: textfield; }
    .ig input::-webkit-outer-spin-button, .ig input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }
    .ig select, .ig .unit { border: 0; border-left: 1.5px solid var(--line); outline: none; padding: 0 10px; background: var(--soft);
                            font: 700 .82rem var(--font); color: var(--text-2); cursor: pointer; }
    .ig .unit { display: flex; align-items: center; cursor: default; }
    .rt.ro .ig { border-color: transparent; background: var(--soft); }
    .rt.ro .ig input, .rt.ro .ig select { pointer-events: none; color: var(--text-2); opacity: 1; }
    .rt.ro .ig select { -webkit-appearance: none; appearance: none; border-left-color: var(--c-e2e5ef, #e2e5ef); padding-right: 12px; }
    .rm-err { display: none; margin-top: 14px; padding: 10px 14px; border-radius: 12px; background: var(--err-soft); border: 1px solid var(--err-line);
              color: var(--err); font-size: .84rem; font-weight: 700; }
    .rm-err:not(:empty) { display: block; }
    .rm-foot { display: flex; align-items: center; gap: 12px; padding: 16px 24px; border-top: 1px solid var(--line); background: var(--c-fbfbfe, #fbfbfe); }
    .rm-foot .flow { flex: 1; min-width: 0; font-size: .8rem; color: var(--muted); font-weight: 600; text-align: center;
                     white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .rm-foot .btn { width: auto; margin: 0; padding: 11px 20px; }
    .rm-foot #rmGo { padding: 11px 26px; margin-left: auto; }
    .rm-foot #rmGo:disabled { opacity: .6; cursor: wait; }
    .rm-foot [hidden] { display: none !important; }
    @media (max-width: 860px) {
      .rm-opts.two { grid-template-columns: 1fr; }
      .rt-row { grid-template-columns: 1fr; }
      .rt-row + .rt-row::before { display: none; }
      .rt-fields { grid-template-columns: 1fr 1fr; padding: 0 16px 14px; }
      .rm-foot .flow { display: none; }
    }
    .rtoast { position: fixed; left: 50%; bottom: 24px; z-index: 90; transform: translate(-50%, 20px); opacity: 0; pointer-events: none;
              max-width: min(640px, calc(100vw - 32px)); padding: 13px 18px; border-radius: 14px; font: 700 .9rem var(--font);
              box-shadow: 0 16px 40px rgba(15, 23, 42, .2); transition: .25s ease; }
    .rtoast.show { opacity: 1; transform: translate(-50%, 0); pointer-events: auto; }
    .rtoast.ok { background: var(--ok-soft); color: var(--ok); border: 1px solid var(--ok-line); }
    .rtoast.err { background: var(--err-soft); color: var(--err); border: 1px solid var(--err-line); }
    .sec-title { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; margin-bottom: 4px; }

    @media (max-width: 1100px) { .auto-grid { grid-template-columns: minmax(0, 1fr); } }
    @media (max-width: 1500px) { .layout { grid-template-columns: 256px minmax(0, 1fr); } .side a { padding: 11px 10px; gap: 9px; } }
    @media (max-width: 1360px) {
      /* Menu on top -> Records / Activity table gets the full width */
      .layout { grid-template-columns: minmax(0, 1fr); }
      .side { position: static; flex-direction: row; flex-wrap: wrap; }
      .side a { flex: 1 1 auto; justify-content: center; white-space: nowrap; padding: 10px; }
    }
    @media (max-width: 900px) { .grid { grid-template-columns: minmax(0, 1fr); } }
    @media (max-width: 600px) {
      .wrap { padding: 12px 16px; } .row2 { grid-template-columns: 1fr; }
      .side .n { display: none; }
      .field { grid-template-columns: minmax(0, 1fr); }
      .savebar { flex-direction: column; align-items: stretch; }
    }

    /* ---------- Phone (360-430px) + tablet ---------- */
    @media (max-width: 900px) {
      /* Records list -> stacked cards (table is too wide below 900px) */
      .tw.scroll { max-height: none; overflow: visible; border: 0; border-radius: 0; }
      table.alog, table.alog > tbody, table.alog > tbody > tr, table.alog > tbody > tr > td { display: block; }
      table.alog > thead { display: none; }
      table.alog > tbody.xrow { position: relative; margin-bottom: 10px; padding: 12px; border: 1px solid var(--line); border-radius: 14px;
                                background: var(--card, #fff); box-shadow: 0 1px 2px rgba(15, 23, 42, .04); }
      table.alog > tbody.xrow:hover > tr > td { background: none; }
      table.alog > tbody.xrow > tr:first-child { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 10px; align-items: center; }
      table.alog > tbody.xrow > tr > td { padding: 0 !important; border: 0; min-width: 0; width: auto; }
      table.alog > tbody.xrow > tr:first-child > td:nth-child(1) { grid-column: 1; grid-row: 1; display: flex; align-items: baseline; gap: 8px; }
      table.alog > tbody.xrow > tr:first-child > td:nth-child(2) { grid-column: 2; grid-row: 1; justify-self: end; }
      table.alog > tbody.xrow > tr:first-child > td:nth-child(3) { grid-column: 1 / -1; grid-row: 2; }
      table.alog > tbody.xrow > tr:first-child > td:nth-child(4) { grid-column: 1; grid-row: 3; }
      table.alog > tbody.xrow > tr:first-child > td:nth-child(5) { grid-column: 1 / -1; grid-row: 4; }
      table.alog > tbody.xrow > tr:first-child > td:nth-child(5):empty { display: none; }
      table.alog > tbody.xrow > tr:first-child > td.actions { grid-column: 2; grid-row: 3; align-self: center; }
      table.alog .dt small { margin: 0; }
      table.alog .fcell .fname { max-width: 100%; white-space: normal; overflow-wrap: anywhere; font-size: .92rem; }
      table.alog .badges { flex-direction: row; flex-wrap: wrap; align-items: center; }
      table.alog td.detail { min-width: 0; font-size: .82rem; }
      table.alog .ib { width: 38px; height: 38px; border-radius: 10px; }
      table.alog .ib svg { width: 17px; height: 17px; }
      table.alog td.actions > div { gap: 6px; }
      .ib[data-tip]::after { display: none; }   /* touch-la tooltip thevai illai (aria-label irukku) */
      table.alog tr.sub > td:first-child { display: none; }
      table.alog > tbody.xrow > tr.sub > td { padding-top: 10px !important; }
      .subbox { padding: 10px; }
      .steps { gap: 10px 12px; }
      table.alog .st, table.alog .rtry { padding: 4px 9px; font-size: .72rem; }
      table.alog > tbody:not(.xrow) .empty { border: 1px dashed var(--line-strong); border-radius: 14px; background: var(--card, #fff); }
      .times .tg { white-space: normal; }

      /* View / Edit / reason popups: almost full screen */
      dialog#popBox, dialog#remarkBox { width: calc(100vw - 16px); max-width: none; max-height: calc(100% - 16px); padding: 14px 14px 16px;
                                        border-radius: 16px; }
      dialog#popBox .rb-head h2 { font-size: .95rem; overflow-wrap: anywhere; }
      #rbList { max-height: calc(100vh - 220px); }
      .rb-item.has-retry { grid-template-columns: minmax(0, 1fr); row-gap: 8px; }
      .rb-item.has-retry > .rtry { grid-column: 1; grid-row: auto; justify-self: start; padding: 8px 14px 8px 12px; }
      .rb-foot { flex-direction: column; align-items: stretch; }
      .rb-foot .btn { justify-content: center; min-height: 44px; }
      table.pax.edit input[type=text] { min-width: 110px; font-size: 16px; }
      table.pax.edit td:first-child input[type=text] { min-width: 92px; }
      dialog#popBox form > div:last-child { flex-wrap: wrap; }
      dialog#popBox form > div:last-child .btn { flex: 1 1 140px; }

      /* Retry run-options popup */
      dialog#runBox { max-width: calc(100vw - 16px); max-height: calc(100% - 16px); }
      .rm { max-height: calc(100vh - 16px); border-radius: 18px; }
      .rm-head { padding: 14px 16px; gap: 12px; }
      .rm-head .hi { width: 38px; height: 38px; border-radius: 11px; }
      .rm-head h3 { font-size: 1.02rem; }
      .rm-body { padding: 14px 16px; }
      .rm-opt { padding: 14px 40px 14px 14px; gap: 12px; }
      .rm-opt .ri { width: 40px; height: 40px; }
      .rt-fields { grid-template-columns: minmax(0, 1fr); gap: 12px; }
      .ig { display: flex; width: 100%; }
      .ig input { flex: 1; min-width: 0; font-size: 16px; }
      .rm-foot { padding: 12px 16px; }
      .rm-foot .btn { min-height: 44px; }
    }

    @media (max-width: 600px) {
      .wrap { padding: 12px 12px 24px; gap: 12px; }
      header .logo { width: 40px; height: 40px; }
      header h1 { font-size: 1.2rem; }
      .card { padding: 16px; }

      /* Left menu -> 2 x 2 grid of big buttons */
      .side { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; padding: 6px; }
      .side a { flex: none; white-space: normal; justify-content: flex-start; min-height: 48px; padding: 8px 10px; gap: 8px;
                font-size: .82rem; line-height: 1.25; border-radius: 10px; }
      .side a:not(.active) { background: var(--soft); }

      /* Inputs: full width, big enough to tap, 16px so iPhone does not zoom */
      input[type=text], input[type=password], input[type=number], select { font-size: 16px; }
      .field { gap: 8px; }
      .amt { width: 100%; }
      .amt input { flex: 1; min-width: 0; width: auto; padding: 11px 12px; text-align: left; }
      .amt select, .amt .unit { padding: 11px 12px; font-size: .9rem; min-width: 108px; }
      .switch { width: 52px; height: 30px; }
      .switch span::after { width: 24px; height: 24px; }
      .switch input:checked + span::after { transform: translateX(22px); }
      .ac-head { gap: 10px; }
      .savebar { padding: 12px 14px; gap: 10px; }
      .savebar .btn { min-height: 46px; margin-right: 58px; }   /* chinna robot button-ku idam */
      .btn { min-height: 44px; }
      .btn.danger { min-height: 36px; }

      /* Records header + filter bar */
      .sec-title { flex-wrap: wrap; align-items: center; }
      .sec-title .xbtn { padding: 10px 14px; }
      .fbar { padding: 10px; gap: 8px; }
      .toolbar { gap: 8px; }
      .rfilter { gap: 6px; }
      .rfilter button { min-height: 38px; padding: 6px 8px 6px 12px; }
      .seg { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); width: 100%; }
      .seg button { justify-content: center; min-height: 38px; }
      .fsel { flex: 1 1 100%; max-width: none; width: 100%; height: 42px; }
      .dbtn { height: 42px; }
      .sbox input[type=text] { padding: 11px 12px 11px 36px; font-size: 16px; }
      .fcount { align-self: center; }

      /* Calendar popover: full width of the filter box */
      .dpick { position: static; }
      .fbar .toolbar { position: relative; }
      .dpop { left: 0 !important; right: 0; width: auto; max-width: none; }
      .dp-presets button { min-height: 34px; }
      .dp-foot { flex-wrap: wrap; }
      .dp-foot .dp-sel { flex: 1 1 100%; order: -2; text-align: left; padding-right: 0; }
      .dp-foot .btn { flex: 1; min-height: 42px; }
      .dp-d { height: 38px; }
    }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>Settings</h1>
      </div>
    </header>

    <div class="layout">
      <nav class="card side">
        <a href="?tab=auto" class="{{ 'active' if tab == 'auto' }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg>
          Automatic Time Setup</a>
        <a href="?tab=airlines" class="{{ 'active' if tab == 'airlines' }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"/></svg>
          Airlines</a>
        <a href="?tab=password" class="{{ 'active' if tab == 'password' }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
          Change Password</a>
        <a href="?tab=windows" class="{{ 'active' if tab in ['windows', 'background'] }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4M7 8h10M7 12h6"/></svg>
          Chrome Windows</a>
        <a href="?tab=whatsapp" class="{{ 'active' if tab == 'whatsapp' }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.4 8.4 0 0 1-12.4 7.4L3 21l2.1-5.4A8.4 8.4 0 1 1 21 11.5z"/></svg>
          WhatsApp Setup</a>
        <a href="?tab=theme" class="{{ 'active' if tab == 'theme' }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>
          Theme</a>
        <a href="?tab=internet" class="{{ 'active' if tab == 'internet' }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>
          Internet Access</a>
      </nav>

      <main>
        {% for cat, text in messages %}<div class="msg {{ cat }}">{{ text }}</div>{% endfor %}
        {% set SV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' %}
        {% set ICON = {
          'checkin': SV ~ '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>',
          'bp': SV ~ '<path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>',
          'waas': SV ~ '<path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.1-5.6A8.4 8.4 0 1 1 21 11.5z"/></svg>',
          'flown': SV ~ '<path d="M2 22h20"/><path d="M6.4 17.4 3 14l2-1 4 1.5L15.5 8 6 4l2.5-1.5 11 3 2.4-2.1a1.5 1.5 0 0 1 2.1 2.1L20 9l-1 9-2 1-2.5-6.5-5 4.5"/></svg>',
          'search': SV ~ '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
          'upload': SV ~ '<path d="M12 15V3m0 0-4 4m4-4 4 4M5 21h14"/></svg>',
          'retry': SV ~ '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>',
          'cal': SV ~ '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>',
          'x': SV ~ '<path d="M18 6 6 18M6 6l12 12"/></svg>',
          'trash': SV ~ '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/></svg>'} %}

        {% if tab == 'auto' %}
        {% macro amount(key) %}{% set a, u = field(key) %}
          <div class="amt">
            <input type="number" name="{{ key }}" value="{{ a }}" min="0" step="any" required aria-label="{{ key }}">
            <select name="{{ key }}.unit" aria-label="unit">
              <option value="m" {{ 'selected' if u == 'm' }}>Minutes</option>
              <option value="h" {{ 'selected' if u == 'h' }}>Hours</option>
            </select>
          </div>{% endmacro %}
        {% macro count(key) %}
          <div class="amt"><input type="number" name="{{ key }}" value="{{ v[key] }}" min="1" step="1" required aria-label="{{ key }}"><span class="unit">times</span></div>{% endmacro %}
        {% macro head(mod, title, sub, icon) %}
          <div class="ac-head">
            <div class="ac-icon">{{ icon|safe }}</div>
            <h2>{{ title }}<small>{{ sub }}</small></h2>
            <span class="state">{{ 'ON' if v[mod ~ '.enabled'] == '1' else 'OFF' }}</span>
            <label class="switch" title="Automatic on / off" style="margin:0"><input type="checkbox" name="{{ mod }}.enabled" value="1"
              {{ 'checked' if v[mod ~ '.enabled'] == '1' }} onchange="toggle(this)"><span></span></label>
          </div>{% endmacro %}

        <form method="post" action="/settings/auto">
          <input type="hidden" name="csrf" value="{{ csrf }}">
          <div class="auto-grid">
            <section class="card ac {{ '' if v['checkin.enabled'] == '1' else 'off' }}">
              {{ head('checkin', 'Web Checkin', 'Checkin timer',
                 '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>') }}
              <div class="fields">
                <div class="field"><div class="t">Start check-in<span>after web check-in opens</span></div>{{ amount('checkin.after_open_min') }}</div>
                <div class="field"><div class="t">Check again every<span>if it is still not open (or the opening time is not shown)</span></div>{{ amount('checkin.retry_min') }}</div>
                <div class="field"><div class="t">Start on<span>date &amp; time automatic uploads start (empty = right away)</span></div>
                  <div class="amt"><input type="datetime-local" name="checkin.start_at" value="{{ v['checkin.start_at'] or '' }}" style="width:auto"></div></div>
              </div>
            </section>

            <section class="card ac {{ '' if v['bp.enabled'] == '1' else 'off' }}">
              {{ head('bp', 'Boarding Pass', 'Availability check',
                 '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>') }}
              <div class="fields">
                <div class="field"><div class="t">Download boarding pass<span>after web check-in is done (Automatic uploads)</span></div>{{ amount('bp.after_checkin_min') }}</div>
                <div class="field"><div class="t">Check again every<span>for boarding passes that are not available yet</span></div>{{ amount('bp.interval_min') }}</div>
                <div class="field"><div class="t">Stop after<span>automatic checks per passenger</span></div>{{ count('bp.max_checks') }}</div>
                <div class="field"><div class="t">Download on<span>date &amp; time the boarding pass download starts (empty = after check-in)</span></div>
                  <div class="amt"><input type="datetime-local" name="bp.start_at" value="{{ v['bp.start_at'] or '' }}" style="width:auto"></div></div>
              </div>
            </section>

            <section class="card ac {{ '' if v['waas.enabled'] == '1' else 'off' }}">
              {{ head('waas', 'WhatsApp (WaaS)', 'Send timer',
                 '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.1-5.6A8.4 8.4 0 1 1 21 11.5z"/></svg>') }}
              <div class="fields">
                <div class="field"><div class="t">Send WhatsApp<span>after the boarding pass is downloaded</span></div>{{ amount('waas.delay_min') }}</div>
              </div>
            </section>

            <section class="card ac {{ '' if v['flown.enabled'] == '1' else 'off' }}">
              {{ head('flown', 'Flown', 'After departure',
                 '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 22h20"/><path d="M6.4 17.4 3 14l2-1 4 1.5L15.5 8 6 4l2.5-1.5 11 3 2.4-2.1a1.5 1.5 0 0 1 2.1 2.1L20 9l-1 9-2 1-2.5-6.5-5 4.5"/></svg>') }}
              <div class="fields">
                <div class="field"><div class="t">Check status<span>after the flight departure time</span></div>{{ amount('flown.after_dep_min') }}</div>
                <div class="field"><div class="t">If the check fails, try again after</div>{{ amount('flown.retry_min') }}</div>
                <div class="field"><div class="t">Stop after<span>tries per passenger</span></div>{{ count('flown.max_checks') }}</div>
              </div>
            </section>
          </div>
          <div class="inbar outside"><button class="btn" type="submit">Save</button></div>
        </form>
        <script>
          function toggle(box) {
            const card = box.closest(".ac");
            card.classList.toggle("off", !box.checked);
            card.querySelector(".state").textContent = box.checked ? "ON" : "OFF";
          }
        </script>

        {% elif tab in ['windows', 'background'] %}
        <form method="post" action="/settings/windows">
          <input type="hidden" name="csrf" value="{{ csrf }}">
          <section class="card">
            <h2>Chrome Windows</h2>
            <div class="auto-grid">
              <div class="field"><div class="t">Web Checkin<span>simultaneous booking windows (1–15)</span></div>
                <div class="amt"><input type="number" name="checkin.parallel" value="{{ v['checkin.parallel'] }}" min="1" max="15" step="1" required aria-label="Web Checkin windows"><span class="unit">windows</span></div>
              </div>
              <div class="field"><div class="t">Boarding Pass<span>simultaneous booking windows (1–15)</span></div>
                <div class="amt"><input type="number" name="bp.parallel" value="{{ v['bp.parallel'] }}" min="1" max="15" step="1" required aria-label="Boarding Pass windows"><span class="unit">windows</span></div>
              </div>
              <div class="field"><div class="t">Flown<span>simultaneous booking windows (1–15)</span></div>
                <div class="amt"><input type="number" name="flown.parallel" value="{{ v['flown.parallel'] }}" min="1" max="15" step="1" required aria-label="Flown windows"><span class="unit">windows</span></div>
              </div>
            </div>
            <div class="inbar"><button class="btn" type="submit">Save</button></div>
          </section>
        </form>

        <!-- Background Mode: Chrome Windows page-laye (keezha) -->
        <form method="post" action="/settings/background" id="bgForm" style="margin-top:18px">
          <input type="hidden" name="csrf" value="{{ csrf }}">
          <section class="card ac {{ '' if v['chrome.hidden'] == '1' else 'off' }}">
            <div class="ac-head">
              <div class="ac-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/></svg></div>
              <h2>Run Chrome in the background<small>Chrome windows stay hidden — only your TeSePr page is shown</small></h2>
              <span class="state">{{ 'ON' if v['chrome.hidden'] == '1' else 'OFF' }}</span>
              <label class="switch" title="Background Mode on / off" style="margin:0"><input type="checkbox" name="chrome.hidden" value="1"
                {{ 'checked' if v['chrome.hidden'] == '1' }} onchange="bgSave(this)"><span></span></label>
            </div>
          </section>
          <div class="msg ok" id="bgMsg" hidden></div>
        </form>
        <script>
          async function bgSave(cb) {
            const card = cb.closest('.ac'), msg = document.getElementById('bgMsg');
            card.classList.toggle('off', !cb.checked);
            card.querySelector('.state').textContent = cb.checked ? 'ON' : 'OFF';
            const fd = new FormData(document.getElementById('bgForm'));
            try {
              const r = await fetch('/settings/background', {method: 'POST', body: fd, headers: {'X-Requested-With': 'fetch'}});
              const j = await r.json();
              if (!r.ok || !j.ok) throw new Error(j.error || 'Not saved');
              msg.className = 'msg ok'; msg.textContent = j.message;
            } catch (e) {
              cb.checked = !cb.checked;
              card.classList.toggle('off', !cb.checked);
              card.querySelector('.state').textContent = cb.checked ? 'ON' : 'OFF';
              msg.className = 'msg err'; msg.textContent = 'Not saved — please try again.';
            }
            msg.hidden = false;
          }
        </script>

        {% elif tab == 'airlines' %}
        {% set AIRLINES = [('indigo', 'IndiGo', 'contain', '#28369c', true), ('spicejet', 'SpiceJet', 'contain', '#ffffff', false),
                           ('akasa', 'Akasa Air', 'contain', '#ffffff', false), ('airasia', 'AirAsia', 'contain', '#df1d25', false),
                           ('airindiaexpress', 'Air India Express', 'contain', '#ffffff', false)] %}
        {% set cur = v['airline'] or 'indigo' %}
        <section class="card">
          <div class="ac-head">
            <div class="ac-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"/></svg></div>
            <h2>Airlines<small>Choose the airline for Web Checkin, Boarding Pass and Flown</small></h2>
          </div>
          <div class="airgrid">
            {% for key, name, fit, bg, live in AIRLINES %}
            <button type="button" class="air {{ 'on' if key == cur }} {{ '' if live else 'soon' }}" data-key="{{ key }}" data-name="{{ name }}"
                    data-live="{{ '1' if live else '0' }}" aria-pressed="{{ 'true' if key == cur else 'false' }}">
              <span class="air-logo" style="background:{{ bg }}"><img src="/static/airlines/{{ key }}.png?v=3" alt="{{ name }}" style="object-fit:{{ fit }}"></span>
              <span class="air-name">{{ name }}{% if not live %}<em>Coming soon</em>{% endif %}</span>
            </button>
            {% endfor %}
          </div>
        </section>
        <div class="toast" id="airToast" role="status" aria-live="polite"></div>
        <script>
          (function () {
            const toast = document.getElementById('airToast');
            let tm = null;
            function say(text, kind) {
              toast.textContent = text; toast.className = 'toast show ' + kind;
              clearTimeout(tm); tm = setTimeout(() => toast.className = 'toast', 2400);
            }
            document.querySelectorAll('.air').forEach(card => card.addEventListener('click', async () => {
              if (card.dataset.live !== '1') return say(card.dataset.name + ' — Coming Soon', 'soon');
              const fd = new FormData(); fd.append('csrf', '{{ csrf }}'); fd.append('airline', card.dataset.key);
              try {
                const r = await fetch('/settings/airline', {method: 'POST', body: fd});
                const j = await r.json();
                if (!r.ok || !j.ok) throw new Error();
                document.querySelectorAll('.air').forEach(c => { c.classList.toggle('on', c === card); c.setAttribute('aria-pressed', c === card); });
                say('Saved Successfully', 'ok');
              } catch (e) { say('Not saved — please try again', 'err'); }
            }));
          })();
        </script>

        {% elif tab == 'internet' %}
        <section class="card">
          <div class="ac-head">
            <div class="ac-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg></div>
            <h2>Internet Access<small>Open TeSePr on any phone or computer with this address</small></h2>
          </div>
          <div class="netbox" id="netbox">
            <code id="netUrl">Loading…</code>
            <button type="button" class="btn" id="netCopy" disabled>Copy</button>
          </div>
          <ul class="netnotes">
            <li>Log in with your TeSePr username and password.</li>
            <li>The address changes when TeSePr restarts. Copy it again after a restart.</li>
            <li>This computer must stay on.</li>
          </ul>
        </section>
        <script>
          (function () {
            const box = document.getElementById('netUrl'), btn = document.getElementById('netCopy');
            async function load() {
              try {
                const j = await (await fetch('/settings/internet/url', {cache: 'no-store'})).json();
                if (j.url) { box.textContent = j.url; btn.disabled = false; return; }
                box.textContent = j.running ? 'Starting… please wait' : 'Not running. Restart TeSePr (run_all.bat).';
              } catch (e) { box.textContent = 'Could not load the address.'; }
              setTimeout(load, 4000);
            }
            btn.onclick = async () => {
              try { await navigator.clipboard.writeText(box.textContent); }
              catch (e) { const r = document.createRange(); r.selectNodeContents(box); getSelection().removeAllRanges(); getSelection().addRange(r); document.execCommand('copy'); }
              btn.textContent = 'Copied ✓'; setTimeout(() => btn.textContent = 'Copy', 1800);
            };
            load();
          })();
        </script>

        {% elif tab == 'theme' %}
        {% set cur = 'dark' if v['ui.theme'] == 'dark' else 'light' %}
        <section class="card">
          <div class="ac-head">
            <div class="ac-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg></div>
            <h2>Theme<small>Changes every page at once</small></h2>
          </div>
          <div class="themes" id="themes">
            <button type="button" class="thm {{ 'on' if cur == 'light' }}" data-t="light" onclick="setTheme('light')">
              <span class="pv light"><i></i><b></b><b></b><b></b></span>
              <span class="tn"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>Light Mode</span>
            </button>
            <button type="button" class="thm {{ 'on' if cur == 'dark' }}" data-t="dark" onclick="setTheme('dark')">
              <span class="pv dark"><i></i><b></b><b></b><b></b></span>
              <span class="tn"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>Dark Mode</span>
            </button>
          </div>
          <div class="msg err" id="thMsg" hidden style="margin:14px 0 0"></div>
        </section>
        <script>
          async function setTheme(t) {
            const btns = document.querySelectorAll('#themes .thm'), msg = document.getElementById('thMsg');
            const old = document.querySelector('#themes .thm.on')?.dataset.t;
            if (old === t) return;
            btns.forEach(b => b.classList.toggle('on', b.dataset.t === t));
            const fd = new FormData(); fd.append('csrf', '{{ csrf }}'); fd.append('theme', t);
            try {
              const r = await fetch('/settings/theme', {method: 'POST', body: fd});
              const j = await r.json();
              if (!r.ok || !j.ok) throw new Error();
              msg.hidden = true;
              (window.top || window).postMessage({ashTheme: t}, '*');
              if (window.top !== window) window.postMessage({ashTheme: t}, '*');
            } catch (e) {
              btns.forEach(b => b.classList.toggle('on', b.dataset.t === old));
              msg.textContent = 'Not saved — please try again.'; msg.hidden = false;
            }
          }
        </script>

        {% elif tab == 'whatsapp' %}
        <form method="post" action="/settings/whatsapp">
          <input type="hidden" name="csrf" value="{{ csrf }}">
          <section class="card">
            <div class="ac-head">
              <div class="ac-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.4 8.4 0 0 1-12.4 7.4L3 21l2.1-5.4A8.4 8.4 0 1 1 21 11.5z"/></svg></div>
              <h2>WhatsApp Setup</h2>
            </div>
            <div class="row2">
              <div><label>Product</label><input type="text" name="wa.product" value="{{ wa.product }}" placeholder="{{ wa.d_product }}"></div>
              <div><label>Mapping ID</label><input type="text" name="wa.map_id" value="{{ wa.map_id }}" placeholder="{{ wa.d_map_id }}"></div>
            </div>
            <label>Boarding Pass Folder</label><input type="text" name="wa.bp_folder" value="{{ wa.bp_folder }}" placeholder="{{ wa.d_bp_folder }}">
            <label>Google Drive Folder</label><input type="text" name="wa.drive_folder" value="{{ wa.drive_folder }}" placeholder="{{ wa.d_drive_folder or 'Found automatically' }}">
            {% if wa.drive_list|length > 1 %}<p class="sub" style="margin:6px 0 0">Also used: {{ wa.drive_list[1:] | join(', ') }}</p>{% endif %}
            <div style="display:flex;justify-content:flex-end"><button class="btn" type="submit">Save</button></div>
          </section>
        </form>

        {% elif tab == 'records' %}
        {% set CLS = {'Success': 'ok', 'Flown': 'ok', 'Pending': 'wait', 'Mixed': 'wait', 'Failed': 'bad', 'UnFlown': 'un', 'Not Processed': 'na'} %}
        {% macro closeBtn() %}<button type="button" class="del" onclick="this.closest('dialog').close()" aria-label="Close"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg></button>{% endmacro %}
        {% macro badge(st, title, who, p=None, key='', fname='') %}
          {% if st.status == 'Failed' %}
          {% set can = key in ('checkin', 'bp', 'waas', 'flown') and p %}
          {% set pd = {"pnr": p.PNR or '', "first_name": p.FirstName or '', "last_name": p.LastName or '', "sector": p.Sector or '',
                       "phone": p.Phone or '', "email": p.Email or ''} if can else None %}
          <span class="fbad"><button type="button" class="st bad" data-title="{{ title }}"{% if can %} data-kind="{{ key }}" data-file="{{ fname }}"{% endif %}
                  data-r='{{ [{"who": who, "remark": st.remark or "No reason saved", "p": pd}]|tojson }}'>Failed</button>
          {% if can %}<button type="button" class="rtry" data-kind="{{ key }}" data-file="{{ fname }}" data-p='{{ [pd]|tojson }}'
                  title="Retry this passenger">{{ ICON.retry|safe }}Retry</button>{% endif %}</span>
          {% elif st.status == '—' %}<span class="st none">—</span>
          {% else %}<span class="st {{ CLS.get(st.status, 'wait') }}" title="{{ st.remark }}">{{ st.status }}</span>{% endif %}
        {% endmacro %}
        {% set KNAME = {'checkin': 'Web Checkin', 'bp': 'Boarding Pass', 'waas': 'WhatsApp', 'flown': 'Flown', 'settings': 'Settings'} %}
        {% set MCLS = {'manual': 'm-man', 'auto-default': 'm-def', 'auto-set': 'm-set'} %}
        {% macro modeBadge(code) %}{% if code in mode_names %}<span class="mode {{ MCLS[code] }}">{{ mode_names[code] }}</span>{% endif %}{% endmacro %}
        {% set n_up = files|length %}{% set n_act = log|length %}
        <section class="card">
          <div class="sec-title">
            <h2>Records</h2>
            <div style="display:flex;align-items:center;gap:8px;margin-left:auto">
            <a class="btn xbtn" id="expBtn" href="/settings/records/export" title="Download every passenger with all statuses and the failed reason">
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>
              <span id="expLbl">Export Excel</span></a>
            {# Clear actions: Records-la ippo uploads mattum - action lines page-la kaattuvadhillai #}
            </div>
          </div>
          <span id="recordsSync" class="sub" role="status" aria-live="polite"></span>
          {% if entries %}
          <div class="fbar">
            <div class="toolbar">
              {# App filter: veliya selected onnu mattum (All 30); click -> Web Checkin / Boarding Pass / ... with count #}
              <div class="appdd" id="fAppDd">
                <button type="button" class="dbtn appbtn" id="fAppBtn" aria-haspopup="listbox" aria-expanded="false" aria-controls="fApp" title="Show one app">
                  <span class="dot"></span><span id="fAppTxt">All</span> <i id="fAppN"></i>
                  <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
                <div class="rfilter appmenu" id="fApp" role="listbox" aria-label="App" hidden>
                  <button type="button" data-v="">All <i></i></button>
                  {% for key, name in stages %}<button type="button" class="k-{{ key }}" data-v="{{ key }}"><span class="dot"></span>{{ KNAME[key] }} <i></i></button>{% endfor %}
                </div>
              </div>
              {# Status filter: App maadhiri dropdown (Any status 30 -> Success / Failed / Pending with count) #}
              <div class="appdd" id="fStatusDd">
                <button type="button" class="dbtn appbtn" id="fStatusBtn" aria-haspopup="listbox" aria-expanded="false" aria-controls="fStatus" title="Show one status">
                  <span class="dot"></span><span id="fStatusTxt">Any status</span> <i id="fStatusN"></i>
                  <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
                <div class="rfilter appmenu" id="fStatus" role="listbox" aria-label="Status" hidden>
                  <button type="button" class="on" data-v="">Any status <i></i></button>
                  <button type="button" class="st-good" data-v="good"><span class="dot"></span>Success <i></i></button>
                  <button type="button" class="st-bad" data-v="bad"><span class="dot"></span>Failed <i></i></button>
                  <button type="button" class="st-wait" data-v="wait"><span class="dot"></span>Pending <i></i></button>
                </div>
              </div>
              <select id="fFile" class="fsel" aria-label="Show one uploaded file" title="Show only one uploaded Excel">
                <option value="">All files</option>
                {% for f in files %}<option value="{{ f.FileId }}">{{ f.FileName }} — {{ f.UploadedAt.strftime('%d %b, %I:%M %p') }} (#{{ f.FileId }})</option>{% endfor %}
              </select>
              <div class="dpick" id="fDateBox">
                <button type="button" class="dbtn" id="fDateBtn" aria-haspopup="dialog" aria-expanded="false" aria-controls="fDatePop">
                  {{ ICON.cal|safe }}<span id="fDateTxt">All dates</span><svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
                <div class="dpop" id="fDatePop" role="dialog" aria-label="Choose dates" hidden>
                  <div class="dp-presets" id="dpPresets">
                    <button type="button" data-p="">All dates</button>
                    <button type="button" data-p="today">Today</button>
                    <button type="button" data-p="yesterday">Yesterday</button>
                    <button type="button" data-p="7d">Last 7 days</button>
                    <button type="button" data-p="month">This month</button>
                    <button type="button" data-p="lastmonth">Last month</button>
                  </div>
                  <div class="dp-cal">
                    <div class="dp-head">
                      <button type="button" class="dp-nav" data-nav="-1" aria-label="Previous month">‹</button>
                      <b id="dpMonth"></b>
                      <button type="button" class="dp-nav" data-nav="1" aria-label="Next month">›</button>
                    </div>
                    <div class="dp-week"><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span><span>Su</span></div>
                    <div class="dp-days" id="dpDays"></div>
                  </div>
                  <div class="dp-foot">
                    <span class="dp-sel" id="dpSel"></span>
                    <button type="button" class="btn ghost" id="dpClear">Clear</button>
                    <button type="button" class="btn" id="dpApply">Apply</button>
                  </div>
                </div>
              </div>
              <button type="button" class="freset" id="fReset" hidden>{{ ICON.x|safe }}Reset filters</button>
              <span class="fcount" id="fCount"></span>
              <label class="sbox">{{ ICON.search|safe }}
                <input type="text" id="fFind" placeholder="Search file name, PNR or passenger name…" autocomplete="off" aria-label="Search records"></label>
            </div>
          </div>
          <div class="tw scroll"><table class="alog nice">
            <thead><tr><th>Time</th><th>App</th><th>PNR / File</th><th>Action</th><th>Detail</th><th></th></tr></thead>
            {% for e in entries %}
            {% if e.type == 'upload' %}{% set f = e.f %}
            {% set fn = f.FileName.split(' (', 1) %}
            {% set find = (f.UploadedAt.strftime('%d %b %Y %I:%M %p') ~ ' ' ~ KNAME.get(f.Kind, f.Kind) ~ ' #' ~ f.FileId ~ ' ' ~ f.FileName
                           ~ ' uploaded ' ~ mode_names.get(f.RunMode, '') ~ ' ' ~ (f.passengers|map(attribute='PNR')|join(' ')) ~ ' '
                           ~ (f.passengers|map(attribute='FirstName')|join(' ')) ~ ' ' ~ (f.passengers|map(attribute='LastName')|join(' '))
                           ~ ' ' ~ (f.times|map('last')|map('join', ' ')|join(' ')))|lower %}
            <tbody class="xrow up has2" data-type="upload" data-file-id="{{ f.FileId }}" data-d="{{ f.UploadedAt.strftime('%Y-%m-%d') }}" data-m="{{ f.Kind }}" data-mode="{{ f.RunMode or '' }}" data-s="{{ f.cls }}" data-find="{{ find }}">
              <tr>
                <td class="dt"><b>{{ f.UploadedAt.strftime('%d %b %Y') }}</b><small>{{ f.UploadedAt.strftime('%I:%M %p') }}</small></td>
                <td><span class="tag {{ f.Kind }}">{{ KNAME.get(f.Kind, f.Kind) }}</span></td>
                <td class="fcell"><b class="fname" title="{{ f.FileName }}">{{ fn[0] }}</b>
                  <small class="fsub">#{{ f.FileId }} · {{ f.PaxCount }} passenger{{ '' if f.PaxCount == 1 else 's' }}{% if fn|length > 1 %} · {{ fn[1].rstrip(')') }}{% endif %}</small></td>
                <td><span class="badges"><span class="upb">{{ ICON.upload|safe }}Uploaded</span>{{ modeBadge(f.RunMode) }}</span></td>
                <td class="detail">{% if f.RunMode == 'manual' %}Runs once — no automatic steps after it.
                  {% elif f.RunMode in mode_names %}Runs automatically with the times below.
                  {% else %}Older upload — run mode was not saved.{% endif %}</td>
                <td class="actions"><div>
                  <button type="button" class="ib view" onclick="openTpl('view-{{ f.FileId }}')" data-tip="View passengers" aria-label="View passengers">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button>
                  <button type="button" class="ib edit" onclick="openTpl('edit-{{ f.FileId }}')" data-tip="Edit file" aria-label="Edit file">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg></button>
                  <form method="post" action="/settings/records/delete" style="margin:0;display:contents"
                        data-ask="Record #{{ f.FileId }} ({{ f.FileName }}) and its {{ f.PaxCount }} passenger(s) will be deleted for good. This cannot be undone." onsubmit="return askPermDelete(this)">
                    <input type="hidden" name="csrf" value="{{ csrf }}">
                    <input type="hidden" name="file_id" value="{{ f.FileId }}">
                    <button type="submit" class="ib delete" data-tip="Delete record" aria-label="Delete record">{{ ICON.trash|safe }}</button>
                  </form>
                </div></td>
              </tr>
              {% set GK = {'Web Checkin': 'checkin', 'Boarding Pass': 'bp', 'WhatsApp': 'waas', 'Flown': 'flown'} %}
              {% set TM = {} %}{% for g, short, items in f.times %}{% set _ = TM.update({GK.get(g, ''): items}) %}{% endfor %}
              <tr class="sub"><td></td><td colspan="5"><div class="subbox">
                  <div class="steps">
                  {% for key, name in stages %}{% set s = f.summary[key] %}
                    <div class="step"><span class="sl">{{ name }}</span><span class="sc" data-file-id="{{ f.FileId }}" data-stage="{{ key }}">
                    {% if s.status == '—' %}<span class="st none">—</span>
                    {% else %}{% for v, n in s.chips %}
                      {% if v == 'Failed' %}
                      {% set failed = [] %}
                      {% for p in f.passengers if p.st[key].status == 'Failed' %}
                        {% set _ = failed.append({"who": p.PNR ~ ' · ' ~ ((p.FirstName ~ ' ' ~ p.LastName)|trim), "remark": p.st[key].remark or "No reason saved",
                                                  "p": {"pnr": p.PNR or '', "first_name": p.FirstName or '', "last_name": p.LastName or '',
                                                        "sector": p.Sector or '', "phone": p.Phone or '', "email": p.Email or ''} if key in ('checkin', 'bp', 'waas', 'flown') else None}) %}
                      {% endfor %}
                      <button type="button" class="st bad" data-title="{{ name }} failed — {{ f.FileName }}"{% if key in ('checkin', 'bp', 'waas', 'flown') %}
                              data-kind="{{ key }}" data-file="{{ f.FileName }}"{% endif %}
                              data-r='{{ failed|tojson }}'>{{ n }} Failed</button>
                      {% else %}<span class="st {{ CLS.get(v, 'wait') }}" title="{{ s.reasons.get(v, v) }}">{{ n }} {{ 'Un-Flown' if v == 'UnFlown' else v }}</span>{% endif %}
                    {% endfor %}{% endif %}</span>
                    {% if TM.get(key) %}{% set SHORT = {'Start after it opens': 'Start after open', 'If not open, try again every': 'Retry every',
                       'If not available, try again every': 'Retry every', 'If it fails, try again after': 'Retry after'} %}<ul class="stime">{% for it in TM[key] %}{% set w = it.rsplit(' ', 2) %}
                      <li><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg><span title="{{ w[0] }}">{{ SHORT.get(w[0], w[0]) }}</span><b>{{ w[1] }} {{ w[2] }}</b></li>{% endfor %}</ul>{% endif %}
                    </div>
                  {% endfor %}
                  </div>
                {% if f.RunMode == 'manual' %}<div class="times once"><span class="tl">Times</span><span class="tg">Runs once — no automatic steps after it</span></div>
                {% elif f.times %}
                {% elif f.RunMode %}<div class="times once"><span class="tl">Times</span><span class="tg">Uses the times in Automatic Time Setup</span></div>{% endif %}
              </div></td></tr>
            </tbody>
            {% else %}{% set r = e.r %}
              {% set app = KNAME.get(r.Module, modules.get(r.Module, r.Module|title)) %}
              {% set find = (r.LoggedAt.strftime('%d %b %Y %I:%M %p') ~ ' ' ~ app ~ ' ' ~ (r.Ref or '') ~ ' ' ~ (r.Action or '') ~ ' '
                             ~ (r.Detail or '') ~ ' ' ~ mode_names.get(r.RunMode, '') ~ ' ' ~ (r.files or ''))|lower %}
            <tbody class="xrow" data-type="action" data-d="{{ r.LoggedAt.strftime('%Y-%m-%d') }}" data-m="{{ r.Module }}" data-mode="{{ r.RunMode or '' }}" data-s="{{ r.cls }}" data-find="{{ find }}">
              <tr>
                <td class="dt"><b>{{ r.LoggedAt.strftime('%d %b %Y') }}</b><small>{{ r.LoggedAt.strftime('%I:%M %p') }}</small></td>
                <td><span class="tag {{ r.Module }}">{{ app }}</span></td>
                <td class="ref">{{ r.Ref or '—' }}</td>
                <td><span class="badges"><span class="act {{ r.cls }}">{{ r.Action }}</span>{{ modeBadge(r.RunMode) }}</span></td>
                <td class="detail">{{ r.Detail or '' }}</td>
                <td class="actions"><div>
                  <form method="post" action="/settings/activity/delete" style="margin:0"
                        data-ask="This action line will be deleted for good. This cannot be undone." onsubmit="return askPermDelete(this)">
                    <input type="hidden" name="csrf" value="{{ csrf }}">
                    <input type="hidden" name="id" value="{{ r.Id }}">
                    <input type="hidden" name="m" value="{{ module }}">
                    <button class="ib delete" type="submit" data-tip="Delete this line" aria-label="Delete this line">{{ ICON.trash|safe }}</button>
                  </form>
                </div></td>
              </tr>
            </tbody>
            {% endif %}
            {% endfor %}
            <tbody><tr id="xNone" class="none-row" style="display:none"><td colspan="6" class="empty">Nothing matches your filter.</td></tr></tbody>
          </table></div>
          {% else %}<div class="tw"><div class="empty">Nothing yet. Upload an Excel in Web Checkin, Boarding Pass, WhatsApp or Flown.</div></div>{% endif %}
        </section>

        {# View / Edit content for each file (opened in a pop-up) #}
        {% for f in files %}
        <template id="view-{{ f.FileId }}">
          <div class="rb-head"><h2 class="plain">#{{ f.FileId }} · {{ f.FileName }}</h2>{{ closeBtn() }}</div>
          <p class="sub" style="margin:0 0 12px">{{ {'checkin': 'Web Checkin', 'bp': 'Boarding Pass', 'waas': 'WhatsApp', 'flown': 'Flown'}.get(f.Kind, f.Kind) }} ·
            uploaded {{ f.UploadedAt.strftime('%d %b %Y, %I:%M %p') }} · {{ f.PaxCount }} passenger{{ '' if f.PaxCount == 1 else 's' }}</p>
          <div class="tw"><table class="pax">
            <thead><tr><th>#</th><th>PNR</th><th>Passenger</th><th>Sector</th><th>Phone</th>
              {% for key, name in stages %}<th>{{ name }}</th>{% endfor %}</tr></thead>
            <tbody>{% for p in f.passengers %}
              {% set who = p.PNR ~ ' · ' ~ ((p.FirstName ~ ' ' ~ p.LastName)|trim) %}
              <tr><td class="when">{{ loop.index }}</td><td class="mono">{{ p.PNR }}</td>
                <td>{{ (p.FirstName ~ ' ' ~ p.LastName)|trim }}</td><td>{{ p.Sector or '—' }}</td><td>{{ p.Phone or '—' }}</td>
                {% for key, name in stages %}<td>{{ badge(p.st[key], name ~ ' failed', who, p, key, f.FileName) }}</td>{% endfor %}</tr>
            {% else %}<tr><td colspan="9" class="empty">No passengers.</td></tr>{% endfor %}</tbody>
          </table></div>
        </template>

        <template id="edit-{{ f.FileId }}">
          <form method="post" action="/settings/records/edit" autocomplete="off">
            <div class="rb-head"><h2 class="plain">Edit record #{{ f.FileId }}</h2>{{ closeBtn() }}</div>
            <input type="hidden" name="csrf" value="{{ csrf }}">
            <input type="hidden" name="file_id" value="{{ f.FileId }}">
            <label style="margin-top:0">File Name</label>
            <input type="text" name="file_name" value="{{ f.FileName }}" maxlength="260" required>
            <label>Passengers</label>
            <div class="tw"><table class="pax edit">
              <thead><tr><th>PNR</th><th>First Name</th><th>Last Name</th><th>Sector</th><th>Phone</th><th>Remove</th></tr></thead>
              <tbody>{% for p in f.passengers %}
                <tr><td><input type="hidden" name="pid" value="{{ p.Id }}">
                        <input type="text" name="pnr_{{ p.Id }}" value="{{ p.PNR }}" maxlength="6" pattern="[A-Za-z0-9]{6}" title="6 letters / numbers" required></td>
                  <td><input type="text" name="first_{{ p.Id }}" value="{{ p.FirstName }}" maxlength="60"></td>
                  <td><input type="text" name="last_{{ p.Id }}" value="{{ p.LastName }}" maxlength="60" required></td>
                  <td><input type="text" name="sector_{{ p.Id }}" value="{{ p.Sector or '' }}" maxlength="20" placeholder="MAA-AMD"></td>
                  <td><input type="text" name="phone_{{ p.Id }}" value="{{ p.Phone or '' }}" maxlength="20"></td>
                  <td style="text-align:center"><input type="checkbox" name="remove_{{ p.Id }}" value="1" title="Remove this passenger"></td></tr>
              {% endfor %}</tbody>
            </table></div>

            <div style="display:flex;gap:10px;justify-content:flex-end">
              <button type="button" class="btn ghost" onclick="this.closest('dialog').close()">Cancel</button>
              <button type="submit" class="btn">Save changes</button>
            </div>
          </form>
        </template>
        {% endfor %}

        <dialog id="popBox"></dialog>
        <dialog id="remarkBox">
          <div class="rb-head"><h2 id="rbTitle">Remark</h2>{{ closeBtn() }}</div>
          <div id="rbList"></div>
          <div class="rb-foot" id="rbFoot" hidden>
            <span id="rbFootTxt"></span>
            <button type="button" class="btn" id="rbRetryAll">{{ ICON.retry|safe }}<span></span></button>
          </div>
        </dialog>

        {# Retry -> Manual / Automatic (Default Time / Set Time): Web Checkin page popup maadhiriye #}
        <dialog id="runBox" aria-labelledby="rmTitle">
          <div class="rm">
            <div class="rm-head">
              <div class="hi">{{ ICON.retry|safe }}</div>
              <div><h3 id="rmTitle">How do you want to retry?</h3><p id="rmSubTxt">Choose one, then press Confirm.</p></div>
              <button type="button" class="rm-x" id="rmX" title="Close" aria-label="Close"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
            </div>
            <div class="rm-body">
              <div class="rm-file"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg><span id="rmCount"></span></div>
              <div id="rmStep1">
                <div class="rm-opts two">
                  <button type="button" class="rm-opt m" data-rmode="manual">
                    <span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M8 5v14l11-7z"/></svg></span>
                    <span><b id="rmManName">Manual</b><small id="rmManTxt"></small></span></button>
                  <button type="button" class="rm-opt a" data-rmode="auto">
                    <span class="ri"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg></span>
                    <span><b id="rmAutoName">All Process</b><small id="rmAutoTxt"></small></span></button>
                </div>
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
                <div class="rt ro" id="rmTimes"><div class="rt-wait">Loading the saved times…</div></div>
              </div>
              <div class="rm-err" id="rmErr"></div>
            </div>
            <div class="rm-foot">
              <button type="button" class="btn ghost" id="rmBack">Cancel</button>
              <span class="flow" id="rmFlow"></span>
              <button type="button" class="btn" id="rmGo" disabled style="opacity:var(--go-op,1)">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>Confirm</button>
            </div>
          </div>
        </dialog>
        <div class="rtoast" id="rtToast" role="status" aria-live="polite"></div>
        <script>
          // ---- Retry failed Web Checkin / Boarding Pass passengers ----
          (function () {
            const $ = id => document.getElementById(id);
            const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
            const STEP = { checkin: "Check-in", bp: "Boarding Pass", waas: "WhatsApp", flown: "Flown" };
            const PAGE = { checkin: "Web Checkin", bp: "Boarding Pass", waas: "WhatsApp Sender", flown: "Flown" };
            const MODE_TXT = { manual: "Manual", default: "Automatic · Default Time", custom: "Automatic · Set Time" };
            const fmtMin = m => m >= 60 && m % 60 === 0 ? `${m / 60} hour${m === 60 ? "" : "s"}` : `${m} min`;
            const STEP_ICON = {{ {'Web Checkin': ['checkin', ICON.checkin], 'Boarding Pass': ['bp', ICON.bp], 'WhatsApp': ['waas', ICON.waas], 'Flown': ['flown', ICON.flown]}|tojson }};
            let job = null, fields = [], timing = "default", busy = false, hasSet = false, coName = "", pick = "", org = false;
            // TeSePr-oda sondha ID (TESEPR): Web Checkin page maadhiri Manual / Automatic (one below the other, ›) ->
            // Manual udane; Automatic -> Default Time / Set Time (times type pannalaam) -> Start.  Client ID: Only / All Process -> Confirm.
            const GO_ICO = { start: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>',
                             ok: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>' };
            function look(kind) {
              // Ellaa ID-kkum TESEPR format: Manual / Automatic (one below the other, ›)
              document.querySelector("#runBox #rmStep1 .rm-opts").classList.toggle("two", false);
              $("rmManName").textContent = "Manual";
              $("rmAutoName").textContent = "Automatic";
              $("rmAutoTxt").textContent = (kind === "checkin" ? "Check-in → boarding pass download → WhatsApp → Flown" : "Download → WhatsApp → Flown")
                + (org ? ", all by itself at the set times." : ", all by itself at your company's times.");
              $("rmGo").innerHTML = GO_ICO.start + "Start";
            }
            const ONLY = { checkin: "Web Checkin Only", bp: "Boarding Pass Only", waas: "WhatsApp send", flown: "Flown check" };
            function paint() {   // Only / All Process choose pannina dhaan Confirm
              return;   // ellaa ID-um: click = next step, Confirm illa
              document.querySelectorAll("#runBox [data-rmode]").forEach(b => b.classList.toggle("on", b.dataset.rmode === pick));
              $("rmGo").hidden = false; $("rmGo").disabled = !pick; $("rmGo").style.setProperty("--go-op", pick ? "1" : ".45");
              $("rmFlow").textContent = !job || !pick ? "" : pick === "manual" ? `Runs: ${PAGE[job.kind]} only`
                : job.kind === "checkin" ? "Runs: Check-in → Boarding Pass → WhatsApp → Flown" : "Runs: Boarding Pass → WhatsApp → Flown";
            }

            function toast(text, kind) {
              const t = $("rtToast");
              t.textContent = text; t.className = "rtoast show " + kind;
              clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), kind === "err" ? 9000 : 4000);   // success: konja neram mattum
            }
            function show(step) {
              $("rmStep1").hidden = step !== 1; $("rmStep2").hidden = step !== 2;
              document.querySelector("#runBox .rm").classList.toggle("wide", step === 2);
              $("rmTitle").textContent = step === 1 ? "How do you want to retry?" : "Automatic — choose the times";
              $("rmSubTxt").textContent = step === 1 ? "Choose Manual or Automatic."
                : org ? "Use the saved times, or set your own for this retry only." : "Default Time or your company's Set Time. These times cannot be changed here.";
              $("rmFlow").textContent = step === 2 ? (job.kind === "checkin" ? "Runs: Check-in → Boarding Pass → WhatsApp → Flown"
                                                                            : "Runs: Boarding Pass → WhatsApp → Flown") : "";
              $("rmGo").hidden = step !== 2; $("rmGo").disabled = false; $("rmGo").style.setProperty("--go-op", "1");
              $("rmBack").textContent = step === 1 ? "Cancel" : "Back";
              $("rmErr").textContent = "";
            }
            function renderTimes() {
              const groups = [...new Set(fields.map(f => f.group))];
              if (!groups.length) { $("rmTimes").innerHTML = '<div class="rt-wait">No times to show.</div>'; return; }
              $("rmTimes").innerHTML = groups.map((g, gi) => {
                const [cls, icon] = STEP_ICON[g] || ["checkin", ""];
                return `<div class="rt-row g-${cls}">
                  <div class="rt-step"><span class="si">${icon}</span><span><small>Step ${gi + 1}</small><b>${esc(g)}</b></span></div>
                  <div class="rt-fields">${fields.filter(f => f.group === g).map(f => {
                    const val = !org && timing === "custom" && f.set != null ? f.set : f.value;
                    const hrs = f.unit === "min" && val >= 60 && val % 60 === 0;
                    return `<div class="rt-f"><label for="rt-${f.key}" title="${esc(f.label)}">${esc(f.label)}</label><div class="ig">
                      <input type="number" id="rt-${f.key}" min="0" step="1" value="${hrs ? val / 60 : val}">
                      ${f.unit === "min"
                        ? `<select id="ru-${f.key}"><option value="m"${hrs ? "" : " selected"}>Minutes</option><option value="h"${hrs ? " selected" : ""}>Hours</option></select>`
                        : `<span class="unit">tries</span>`}</div></div>`;
                  }).join("")}</div></div>`;
              }).join("");
              editable(org && timing === "custom");
            }
            function editable(on) {
              $("rmTimes").classList.toggle("ro", !on);
              $("rmTimes").querySelectorAll("input, select").forEach(el => { el.disabled = !on; });
              $("rtTitle").textContent = org ? (on ? "Type your times — used only for this retry" : "These times will be used — saved in Settings")
                : timing === "custom"
                ? `These times will be used — Set Time of ${coName || "your company"} (cannot be changed here)`
                : "These times will be used — Default Time (cannot be changed here)";
            }
            async function openRetry(kind, file, people) {
              if (!people.length) return;
              if (kind === "flown" || kind === "waas") {   // Flown / WhatsApp: Manual / Automatic illa - udane thirumba
                job = { kind, file, people };
                start({ mode: "manual", timing: "default" });
                return;
              }
              job = { kind, file, people }; timing = "default"; fields = []; pick = "";
              const n = people.length;
              $("rmCount").textContent = `Retry ${STEP[kind]} · ${n} passenger${n === 1 ? "" : "s"} · ${file}`;
              $("rmManTxt").textContent = kind === "checkin"
                ? "Web check-in only, one time. No boarding pass download, WhatsApp or Flown after it."
                : "Download the boarding pass only, one time. No WhatsApp or Flown after it.";
              look(kind);
              $("rmDefTxt").textContent = "Use the times saved in Settings.";
              $("rmTimes").innerHTML = '<div class="rt-wait">Loading the saved times…</div>';
              document.querySelectorAll("#runBox [data-timing]").forEach(b => b.classList.toggle("on", b.dataset.timing === "default"));
              let j = null, err = "";
              try {   // times + TESEPR-aa nu munnaadiye theriyanum (popup format adhai vachu)
                const r = await fetch("/settings/run-defaults?kind=" + kind);
                j = await r.json();
                if (!r.ok) throw new Error(j.error || "Could not load the saved times.");
              } catch (e) { err = e.message || "Could not load the saved times."; }
              org = !!(j && j.org);
              look(kind);
              show(1); paint();
              $("runBox").showModal();
              try {
                if (err) throw new Error(err);
                fields = j.fields || [];
                hasSet = !!j.has_set; coName = j.company || "";
                $("rmSetTxt").textContent = org ? "Type your own times. Used only for this retry."
                  : hasSet ? `Times set for ${coName} by TeSePr.` : "Not set for your company yet.";
                document.querySelector('#runBox [data-timing="custom"]').style.opacity = org || hasSet ? "" : ".5";
                if (!j.available) $("rmDefTxt").textContent = "Automatic is not available (database not connected).";
                renderTimes();
              } catch (e) {
                $("rmTimes").innerHTML = `<div class="rt-wait err">${esc(e.message || "Could not load the saved times.")}</div>`;
              }
            }
            async function start(opts) {
              if (busy || !job) return;
              busy = true; $("rmGo").disabled = true;
              const body = { file: job.file, passengers: job.people, ...opts };
              try {
                const r = await fetch("/settings/retry?kind=" + job.kind, {
                  method: "POST", headers: { "Content-Type": "application/json", "X-CSRF": {{ csrf|tojson }} },
                  body: JSON.stringify(body) });
                let j = {};
                try { j = await r.json(); } catch (e) { j = { error: "Retry failed (" + r.status + ")." }; }
                if (!r.ok) throw new Error(j.error || "Retry failed.");
                document.querySelectorAll("dialog[open]").forEach(d => d.close());
                const n = j.queued ?? job.people.length;
                toast(`${n} passenger${n === 1 ? "" : "s"} sent for retry · ${opts.mode === "manual" ? ONLY[job.kind] : "All Process"}`
                      + ` — see the ${PAGE[job.kind]} page`, "ok");
                setTimeout(() => location.reload(), 1500);
              } catch (e) {
                if ($("runBox").open) $("rmErr").textContent = e.message;
                else toast(e.message, "err");
              } finally { busy = false; $("rmGo").disabled = false; }
            }
            document.querySelectorAll("#runBox [data-rmode]").forEach(b => b.addEventListener("click", () => {
              {   // Manual = udane retry, Automatic = times step (ellaa ID-um)
                if (b.dataset.rmode === "manual") start({ mode: "manual", timing: "default" });
                else show(2);
                return;
              }
              pick = b.dataset.rmode; $("rmErr").textContent = ""; paint();
            }));
            document.querySelectorAll("#runBox [data-timing]").forEach(b => b.addEventListener("click", () => {
              if (b.dataset.timing === "custom" && !hasSet && !org) {
                $("rmErr").textContent = "Set Time is not set for your company yet. Ask the TeSePr Admin (Settings > Clients > Set Time), or use Default Time.";
                return;
              }
              timing = b.dataset.timing;
              document.querySelectorAll("#runBox [data-timing]").forEach(x => x.classList.toggle("on", x === b));
              renderTimes();
              $("rmErr").textContent = "";
            }));
            $("rmBack").addEventListener("click", () => { if ($("rmStep1").hidden) show(1); else $("runBox").close(); });
            $("rmX").addEventListener("click", () => $("runBox").close());
            $("rmGo").addEventListener("click", () => {
              {   // Start: Default Time / Set Time (TESEPR: type panna times; client: company-oda Set Time)
                const opts = { mode: "auto", timing };
                if (org && timing === "custom") {
                  for (const f of fields) {
                    const raw = $("rt-" + f.key).value.trim(), n = Number(raw);
                    const v = Math.round(n * (f.unit === "min" && $("ru-" + f.key).value === "h" ? 60 : 1));
                    if (raw === "" || !isFinite(n) || v < f.low || v > f.high) {
                      $("rmErr").textContent = `${f.group} - ${f.label}: enter ` +
                        (f.unit === "min" ? `${fmtMin(f.low)} to ${fmtMin(f.high)}.` : `${f.low} to ${f.high} tries.`);
                      $("rt-" + f.key).focus();
                      return;
                    }
                    opts[f.key] = v;
                  }
                }
                start(opts);
                return;
              }
              if (!pick) return;   // Confirm
              start(pick === "manual" ? { mode: "manual", timing: "default" } : { mode: "auto", timing: "company" });
            });

            // Retry buttons: View table-la ovvoru failed passenger, reason popup-la ovvoru item + "Retry all"
            let rb = null;  // reason popup-la irukkura failed list
            document.addEventListener("click", e => {
              const one = e.target.closest(".rtry");
              if (one) { e.stopPropagation(); openRetry(one.dataset.kind, one.dataset.file, JSON.parse(one.dataset.p || "[]")); return; }
              const b = e.target.closest("button.st.bad");
              if (!b) return;
              // Reason popup open aana pinnaadi: Check-in / Boarding Pass-na Retry buttons serkkum
              setTimeout(() => {
                const kind = b.dataset.kind, items = JSON.parse(b.dataset.r || "[]");
                const people = kind ? items.filter(it => it.p).map(it => it.p) : [];
                rb = people.length ? { kind, file: b.dataset.file, people } : null;
                $("rbFoot").hidden = !rb || people.length < 2;   // oru passenger-na row-la Retry mattum podhum (rendu Retry venaam)
                if (!rb) return;
                document.querySelectorAll("#rbList .rb-item").forEach((d, i) => {
                  if (!items[i] || !items[i].p) return;
                  d.classList.add("has-retry");
                  const btn = document.createElement("button");
                  btn.type = "button"; btn.className = "rtry"; btn.innerHTML = {{ ICON.retry|tojson }} + "Retry";
                  btn.dataset.kind = kind; btn.dataset.file = b.dataset.file; btn.dataset.p = JSON.stringify([items[i].p]);
                  btn.title = "Retry this passenger";
                  d.append(btn);
                });
                $("rbFootTxt").textContent = `${STEP[kind]} failed — try again?`;
                $("rbRetryAll").querySelector("span").textContent =
                  people.length === 1 ? "Retry 1 failed" : `Retry all ${people.length} failed`;
              }, 0);
            });
            $("rbRetryAll").addEventListener("click", () => { if (rb) openRetry(rb.kind, rb.file, rb.people); });
          })();
        </script>
        <script>
          function openTpl(id) {
            const box = document.getElementById("popBox");
            box.innerHTML = "";
            box.append(document.getElementById(id).content.cloneNode(true));
            box.showModal();
          }
          // Failed (table-la / View pop-up-la) -> reason
          document.addEventListener("click", e => {
            const b = e.target.closest("button.st.bad");
            if (!b) return;
            const items = JSON.parse(b.dataset.r || "[]");
            document.getElementById("rbTitle").textContent = b.dataset.title || "Failed — reason";
            const list = document.getElementById("rbList");
            list.innerHTML = "";
            items.forEach(it => {
              const d = document.createElement("div"); d.className = "rb-item";
              const w = document.createElement("b"); w.textContent = it.who;
              const r = document.createElement("p"); r.textContent = it.remark;
              d.append(w, r); list.append(d);
            });
            document.getElementById("remarkBox").showModal();
          });
          document.querySelectorAll("dialog").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));

          // Filters: App + Status + Date + Search (ellaam serndhu). App / Status count matha filters-ai follow pannum.
          (function () {
            const rows = [...document.querySelectorAll("tbody.xrow")];
            if (!rows.length) return;
            const $ = id => document.getElementById(id);
            const NAMES = {{ KNAME|tojson }};
            const find = $("fFind");
            const F = { app: {{ module|tojson }}, status: "" };
            const groups = { app: ["fApp", "m"], status: ["fStatus", "s"] };
            const iso = d => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
            // Date: custom calendar (From - To). D = applied, draft = popup-la select panra range
            const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
            const MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
            const D = { from: "", to: "" };
            let draft = { from: "", to: "" }, view = new Date();
            const pd = v => new Date(+v.slice(0, 4), +v.slice(5, 7) - 1, +v.slice(8, 10));
            const shortTxt = (v, year) => { const d = pd(v); return d.getDate() + " " + MON[d.getMonth()] + (year ? " " + d.getFullYear() : ""); };
            function rangeTxt(r) {
              if (!r.from) return "All dates";
              const to = r.to || r.from;
              if (to === r.from) return shortTxt(r.from, true);
              return shortTxt(r.from, r.from.slice(0, 4) !== to.slice(0, 4)) + " – " + shortTxt(to, true);
            }
            function preset(p) {
              const n = new Date(), y = n.getFullYear(), m = n.getMonth(), d = n.getDate();
              if (p === "today") return { from: iso(n), to: iso(n) };
              if (p === "yesterday") { const t = iso(new Date(y, m, d - 1)); return { from: t, to: t }; }
              if (p === "7d") return { from: iso(new Date(y, m, d - 6)), to: iso(n) };
              if (p === "month") return { from: iso(new Date(y, m, 1)), to: iso(new Date(y, m + 1, 0)) };
              if (p === "lastmonth") return { from: iso(new Date(y, m - 1, 1)), to: iso(new Date(y, m, 0)) };
              return { from: "", to: "" };
            }
            function dateOk(d) {  // d = 'YYYY-MM-DD' (row time)
              return (!D.from || d >= D.from) && (!D.to || d <= D.to);
            }
            function drawCal() {
              const y = view.getFullYear(), m = view.getMonth(), today = iso(new Date());
              $("dpMonth").textContent = MONTH[m] + " " + y;
              const first = new Date(y, m, 1), start = new Date(y, m, 1 - ((first.getDay() + 6) % 7));
              const lo = draft.from, hi = draft.to || draft.from;
              let html = "";
              for (let i = 0; i < 42; i++) {
                const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i), v = iso(day);
                const c = ["dp-d"];
                if (day.getMonth() !== m) c.push("out");
                if (v > today) c.push("fut");
                if (v === today) c.push("now");
                if (lo && v >= lo && v <= hi) c.push("in");
                if (v === lo) c.push("s");
                if (v === hi && lo) c.push("e");
                html += `<button type="button" class="${c.join(" ")}" data-d="${v}" aria-label="${shortTxt(v, true)}"`
                      + `${lo && v >= lo && v <= hi ? ' aria-pressed="true"' : ""}>${day.getDate()}</button>`;
              }
              $("dpDays").innerHTML = html;
              $("dpSel").textContent = !draft.from ? "Pick a start day"
                : !draft.to ? rangeTxt(draft) + " · now pick the end day" : rangeTxt(draft);
              const cur = JSON.stringify(draft);
              document.querySelectorAll("#dpPresets button").forEach(b =>
                b.classList.toggle("on", JSON.stringify(preset(b.dataset.p)) === cur));
            }
            function placePop() {  // screen-kulla irukkura maadhiri
              const pop = $("fDatePop");
              pop.style.left = "0px";
              const r = pop.getBoundingClientRect(), max = document.documentElement.clientWidth - 12;
              if (r.right > max) pop.style.left = Math.max(12 - pop.parentElement.getBoundingClientRect().left, max - r.right) + "px";
            }
            function openCal() {
              draft = { ...D };
              view = draft.from ? pd(draft.from) : new Date();
              view.setDate(1);
              $("fDatePop").hidden = false; $("fDateBtn").setAttribute("aria-expanded", "true");
              drawCal(); placePop();
            }
            function closeCal() { $("fDatePop").hidden = true; $("fDateBtn").setAttribute("aria-expanded", "false"); }
            $("fDateBtn").addEventListener("click", () => ($("fDatePop").hidden ? openCal() : closeCal()));
            document.querySelectorAll("#dpPresets button").forEach(b => b.addEventListener("click", () => {
              draft = preset(b.dataset.p);
              if (draft.from) { view = pd(draft.from); view.setDate(1); }
              drawCal();
            }));
            document.querySelectorAll(".dp-nav").forEach(b => b.addEventListener("click", () => {
              view = new Date(view.getFullYear(), view.getMonth() + +b.dataset.nav, 1); drawCal();
            }));
            $("dpDays").addEventListener("click", e => {
              const b = e.target.closest("button[data-d]");
              if (!b) return;
              const v = b.dataset.d;
              if (!draft.from || draft.to) draft = { from: v, to: "" };  // first click = From
              else if (v < draft.from) draft = { from: v, to: draft.from };  // second click = To
              else draft = { from: draft.from, to: v };
              drawCal();
            });
            $("dpClear").addEventListener("click", () => { draft = { from: "", to: "" }; drawCal(); });
            $("dpApply").addEventListener("click", () => {
              D.from = draft.from; D.to = draft.from ? (draft.to || draft.from) : "";
              closeCal(); apply(); $("fDateBtn").focus();
            });
            document.addEventListener("click", e => { if (!$("fDatePop").hidden && !e.composedPath().includes($("fDateBox"))) closeCal(); });
            document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("fDatePop").hidden) { closeCal(); $("fDateBtn").focus(); } });
            window.addEventListener("resize", () => { if (!$("fDatePop").hidden) placePop(); });
            function hit(tr, skip) {
              const q = find.value.trim().toLowerCase();
              const fileSel = $("fFile") ? $("fFile").value : "";
              if (fileSel && tr.dataset.fileId !== fileSel) return false;   // File dropdown: andha file mattum
              if (q && !tr.dataset.find.includes(q)) return false;
              if (!dateOk(tr.dataset.d)) return false;
              return Object.keys(groups).every(k => k === skip || !F[k] ||
                (k === "status" ? (tr.dataset.s || "").split(" ").includes(F[k]) : tr.dataset[groups[k][1]] === F[k]));
            }
            function apply() {
              let shown = 0;
              rows.forEach(tr => { const ok = hit(tr); tr.style.display = ok ? "" : "none"; shown += ok; });
              $("xNone").style.display = shown ? "none" : "";
              Object.keys(groups).forEach(k => {
                const [id, attr] = groups[k];
                const cnt = {}; let all = 0;
                rows.forEach(tr => {
                  if (!hit(tr, k)) return;
                  all++;
                  (k === "status" ? (tr.dataset[attr] || "").split(" ") : [tr.dataset[attr]])
                    .forEach(v => { cnt[v] = (cnt[v] || 0) + 1; });
                });
                document.querySelectorAll("#" + id + " button").forEach(b => {
                  b.classList.toggle("on", b.dataset.v === F[k]);
                  b.querySelector("i").textContent = b.dataset.v ? (cnt[b.dataset.v] || 0) : all;
                });
              });
              [["app", "fApp", "k-"], ["status", "fStatus", "st-"]].forEach(([k, id, pre]) => {   // dropdown button: select aanadhu + count
                const on = document.querySelector("#" + id + " button.on") || document.querySelector("#" + id + " button");
                if (!on || !$(id + "Btn")) return;
                $(id + "Txt").textContent = [...on.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim();
                $(id + "N").textContent = on.querySelector("i").textContent;
                $(id + "Btn").className = "dbtn appbtn" + (F[k] ? " on picked " + pre + F[k] : "");
              });
              document.body.dataset.fs = F.status || "";   // chips-la select aana status mattum
              const dv = !!D.from;
              $("fDateTxt").textContent = rangeTxt(D);
              $("fDateBtn").classList.toggle("on", dv);
              const active = !!(F.app || F.status || dv || find.value.trim() || ($("fFile") && $("fFile").value));
              if ($("fFile")) $("fFile").classList.toggle("on", !!$("fFile").value);
              $("fReset").hidden = !active;
              $("fCount").innerHTML = active ? `Showing <b>${shown}</b> of ${rows.length}` : `<b>${rows.length}</b> file${rows.length === 1 ? "" : "s"}`;
              // Clear button: select aana app-oda action lines mattum (uploads delete aagaadhu)
              const form = $("actClear");
              if (form) {
                const app = F.app, name = app ? NAMES[app] + " " : "";
                const lines = rows.filter(tr => tr.dataset.type === "action" && (!app || tr.dataset.m === app)).length;
                form.elements.m.value = app;
                $("actClearLbl").textContent = "Clear " + name + "actions";
                form.dataset.ask = "Delete all " + (app ? name : "") + "action lines (" + lines + ")? "
                  + "Uploaded files (records) are NOT deleted. This cannot be undone.";
                form.querySelector("button").disabled = !lines;
              }
              document.querySelectorAll("tbody.xrow input[name=m]").forEach(i => i.value = F.app);
              try { history.replaceState(null, "", "?tab=records" + (F.app ? "&m=" + F.app : "")); } catch (e) {}
            }
            find.addEventListener("input", apply);
            // App / Status dropdowns: open / close (item click, outside click, Esc -> close; onnu open-na matradhu close)
            const DDS = ["fApp", "fStatus"];
            const ddSet = (id, open) => { const m = document.getElementById(id), b = document.getElementById(id + "Btn");
                                          if (m && b) { m.hidden = !open; b.setAttribute("aria-expanded", String(open)); } };
            DDS.forEach(id => {
              if (!$(id + "Btn")) return;
              $(id + "Btn").addEventListener("click", () => { const open = $(id).hidden; DDS.forEach(x => ddSet(x, false)); ddSet(id, open); });
              $(id).addEventListener("click", e => { if (e.target.closest("button")) { ddSet(id, false); $(id + "Btn").focus(); } });
            });
            document.addEventListener("mousedown", e => DDS.forEach(id => {
              const box = document.getElementById(id + "Dd");
              if (box && !box.contains(e.target)) ddSet(id, false);
            }));
            document.addEventListener("keydown", e => {
              if (e.key === "Escape") DDS.forEach(id => { const m = document.getElementById(id);
                if (m && !m.hidden) { ddSet(id, false); document.getElementById(id + "Btn").focus(); } });
            });
            Object.keys(groups).forEach(k => document.querySelectorAll("#" + groups[k][0] + " button").forEach(b =>
              b.addEventListener("click", () => { F[k] = b.dataset.v; apply(); })));
            $("fReset").addEventListener("click", () => {
              F.app = ""; F.status = ""; find.value = ""; D.from = ""; D.to = ""; closeCal();
              if ($("fFile")) { $("fFile").value = ""; $("fFile").dispatchEvent(new Event("change")); }
              apply();
            });
            if ($("fFile")) $("fFile").addEventListener("change", apply);
            window.refreshRecordFilters = apply;
            apply();
          })();
          (function () {
            const sync = document.getElementById("recordsSync");
            if (!sync) return;
            const classes = {Success: "ok", Pending: "wait", Failed: "bad", Flown: "ok",
                             UnFlown: "un", Mixed: "wait", "Not Processed": "na"};
            async function refreshStatuses() {
              try {
                const response = await fetch("/settings/records/statuses", {cache: "no-store"});
                if (!response.ok) throw new Error(`Status refresh failed (${response.status}).`);
                const data = await response.json();
                for (const file of data.files || []) {
                  const row = document.querySelector(`tbody.xrow.up[data-file-id="${file.file_id}"]`);
                  if (!row) continue;
                  row.dataset.s = file.class;
                  const fileName = row.querySelector(".fname")?.title || "";
                  for (const [stage, result] of Object.entries(file.stages)) {
                    const cell = document.querySelector(`.sc[data-file-id="${file.file_id}"][data-stage="${stage}"]`);
                    if (!cell) continue;
                    cell.replaceChildren();
                    if (result.status === "—") {
                      const empty = document.createElement("span");
                      empty.className = "st none";
                      empty.textContent = "—";
                      cell.append(empty);
                      continue;
                    }
                    for (const chip of result.chips) {
                      if (chip.status === "Failed") {
                        const button = document.createElement("button");
                        button.type = "button";
                        button.className = "st bad";
                        button.dataset.title = `${result.name} failed — ${fileName}`;
                        button.dataset.r = JSON.stringify(result.failed);
                        if (["checkin", "bp", "waas", "flown"].includes(stage)) {
                          button.dataset.kind = stage;
                          button.dataset.file = fileName;
                        }
                        button.textContent = `${chip.count} Failed`;
                        cell.append(button);
                      } else {
                        const badge = document.createElement("span");
                        badge.className = `st ${classes[chip.status] || "wait"}`;
                        badge.title = chip.title;
                        badge.textContent = `${chip.count} ${chip.status === "UnFlown" ? "Un-Flown" : chip.status}`;
                        cell.append(badge);
                      }
                    }
                  }
                }
                if (window.refreshRecordFilters) window.refreshRecordFilters();
                sync.textContent = "";
              } catch (error) {
                sync.textContent = "Could not refresh statuses. Check the connection and reload Records.";
                console.error("Could not refresh Records statuses", error);
              }
            }
            refreshStatuses();
            window.setInterval(refreshStatuses, 15000);
          })();
        </script>

        {% else %}
        <div class="grid">
          <form class="card" method="post" action="/settings/password" autocomplete="off">
            <h2>Change password</h2>
            <p class="sub">Change the password for <b>{{ me }}</b>. At least {{ min_len }} characters.</p>
            <input type="hidden" name="csrf" value="{{ csrf }}">
            <label for="cur" style="margin-top:0">Current password</label>
            <input id="cur" name="current" type="password" autocomplete="current-password" required>
            <label for="new">New password</label>
            <input id="new" name="new" type="password" autocomplete="new-password" minlength="{{ min_len }}" required>
            <label for="confirm">Confirm new password</label>
            <input id="confirm" name="confirm" type="password" autocomplete="new-password" minlength="{{ min_len }}" required>
            <button class="btn block" type="submit">Change password</button>
          </form>

          <section class="card">
            <h2>Users</h2>
            <p class="sub">Everyone in this list can log in to TeSePr.</p>
            <div class="tw">
              <table>
                <thead><tr><th>Username</th><th>Added</th><th></th></tr></thead>
                <tbody>
                {% for u in users %}
                  <tr>
                    <td>{{ u.username }}{% if u.username|lower == me|lower %}<span class="you">You</span>{% endif %}</td>
                    <td class="when">{{ u.created or "—" }}</td>
                    <td style="text-align:right">
                      {% if u.username|lower != me|lower %}
                      <form method="post" action="/settings/users/delete" style="margin:0"
                            data-ask="User {{ u.username }} will be removed for good. They will no longer be able to log in." onsubmit="return askPermDelete(this)">
                        <input type="hidden" name="csrf" value="{{ csrf }}">
                        <input type="hidden" name="username" value="{{ u.username }}">
                        <button class="btn danger" type="submit">Remove</button>
                      </form>
                      {% endif %}
                    </td>
                  </tr>
                {% endfor %}
                </tbody>
              </table>
            </div>
            <form class="add" method="post" action="/settings/users/add" autocomplete="off">
              <h2>Add user</h2>
              <input type="hidden" name="csrf" value="{{ csrf }}">
              <div class="row2">
                <div><label for="nu">Username</label><input id="nu" name="username" type="text" placeholder="e.g. Priya" required></div>
                <div><label for="np">Password</label><input id="np" name="password" type="password" autocomplete="new-password"
                     minlength="{{ min_len }}" placeholder="At least {{ min_len }} characters" required></div>
              </div>
              <button class="btn" type="submit">Add user</button>
            </form>
          </section>
        </div>
        {% endif %}
<dialog id="permDel" class="pd" aria-labelledby="permDelT">
  <div class="pd-box">
    <span class="pd-ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/></svg></span>
    <h2 id="permDelT">Delete permanently?</h2>
    <p id="permDelText"></p>
    <div class="pd-btns"><button type="button" class="pd-no" id="permDelNo">No</button><button type="button" class="pd-yes" id="permDelYes">Yes, delete</button></div>
  </div>
</dialog>
<style>
  .pd { border: 0; padding: 0; border-radius: 18px; width: min(420px, calc(100vw - 32px)); box-shadow: 0 24px 60px rgba(15, 23, 42, .3); }
  .pd::backdrop { background: rgba(15, 23, 42, .45); }
  .pd-box { padding: 26px 24px 20px; text-align: center; font-family: inherit; }
  .pd-ic { width: 54px; height: 54px; margin: 0 auto 12px; border-radius: 16px; display: grid; place-items: center; background: #fee2e2; color: #dc2626; }
  .pd-ic svg { width: 26px; height: 26px; }
  .pd h2 { margin: 0 0 8px; font-size: 1.15rem; font-weight: 800; }
  .pd p { margin: 0 0 20px; color: #64748b; font-size: .9rem; line-height: 1.5; word-break: break-word; }
  .pd-btns { display: flex; gap: 10px; }
  .pd-btns button { flex: 1; padding: 11px 14px; border-radius: 11px; font-family: inherit; font-weight: 700; font-size: .92rem; cursor: pointer; }
  .pd-no { border: 1px solid #cbd5e1; background: #fff; color: #0f172a; }
  .pd-yes { border: 0; background: #dc2626; color: #fff; }
  .pd-yes:hover { background: #b91c1c; }
</style>
<script>
  // Delete buttons: "Delete permanently?" -> Yes = delete for good, No = nothing happens
  let permDelForm = null;
  function askPermDelete(form) {
    if (form.dataset.ok === "1") { delete form.dataset.ok; return true; }   // Yes was pressed
    permDelForm = form;
    document.getElementById("permDelText").textContent = form.dataset.ask || "This will be deleted for good. This cannot be undone.";
    document.getElementById("permDel").showModal();
    return false;
  }
  document.getElementById("permDelNo").addEventListener("click", () => { permDelForm = null; document.getElementById("permDel").close(); });
  document.getElementById("permDelYes").addEventListener("click", () => {
    const f = permDelForm; permDelForm = null;
    document.getElementById("permDel").close();
    if (!f) return;
    f.dataset.ok = "1";
    if (f.requestSubmit) f.requestSubmit(); else { delete f.dataset.ok; f.submit(); }
  });
</script>
      </main>
    </div>
  </div>
<script>
  // Records: search-la file name potta Export Excel andha file-ku mattum
  (function () {
    const box = document.getElementById("fFind"), btn = document.getElementById("expBtn"), lbl = document.getElementById("expLbl");
    if (!box || !btn) return;
    const sel = document.getElementById("fFile");
    const upd = () => {
      const fid = sel ? sel.value : "", q = box.value.trim();
      btn.href = "/settings/records/export" + (fid ? "?file_id=" + encodeURIComponent(fid) : q ? "?q=" + encodeURIComponent(q) : "");
      lbl.textContent = fid ? "Export Excel (this file)" : q ? "Export Excel (this search)" : "Export Excel";
    };
    box.addEventListener("input", upd);
    if (sel) sel.addEventListener("change", upd);
    upd();
  })();
</script>
</body>
</html>"""
