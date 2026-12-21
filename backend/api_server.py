"""
TeSePr BACKEND address (API gateway) - port 8800.

The frontend (the `frontend/` folder, hosted on Cloudflare Pages) talks ONLY to this one address:

    /api/health              -> {"ok": true}                (no login; frontend uses it to see if the PC is on)
    /api/auth/login   POST   -> {"token", "user"}           (username + password -> login token)
    /api/auth/me             -> {"user", "initial"}
    /bp/...                  -> Web Checkin / Boarding Pass app (port 5000)
    /wa/...                  -> WhatsApp Sender              (port 5050)
    /flown/...               -> Flown                        (port 5100)
    /portal/...              -> Settings + Assistant         (port 8000)

Every /bp /wa /flown /portal call needs the login token:
    header  "Authorization: Bearer <token>"   (fetch calls)
    or      "?ash_t=<token>"                   (links that open a PDF / Excel in a new tab)

On this PC, http://127.0.0.1:8800 also serves the frontend folder itself (same pages as Cloudflare Pages).
Cloudflare tunnel -> this port, so only ONE internet address is needed for the whole backend.
"""
import envfile  # noqa: F401  (.env settings - first)
import os
import re

import requests
from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context

import public_access

ROOT = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(os.path.dirname(ROOT), "frontend")   # BP_Portal\frontend
API_PORT = int(os.environ.get("API_PORT", "8800"))
TOKEN_HOURS = int(os.environ.get("ASH_TOKEN_HOURS", "3"))   # login 3 hours mattum, apram thaane logout

SERVICES = {
    "bp": int(os.environ.get("BP_PORT", "5000")),
    "wa": int(os.environ.get("APP_PORT", "5050")),
    "flown": int(os.environ.get("FLOWN_PORT", "5100")),
    "portal": int(os.environ.get("PORTAL_PORT", "8000")),
}

# Which websites may call this backend (browser CORS). Cloudflare Pages: https://<project>.pages.dev
# and its preview links https://<hash>.<project>.pages.dev. Add more in .env: FRONTEND_ORIGINS=https://a,https://b
PAGES_PROJECT = os.environ.get("PAGES_PROJECT", "ashflyer").strip().lower()
_EXTRA_ORIGINS = {o.strip().rstrip("/") for o in os.environ.get("FRONTEND_ORIGINS", "").split(",") if o.strip()}
_PAGES_RE = re.compile(r"^https://([a-z0-9-]+\.)?" + re.escape(PAGES_PROJECT) + r"(-[a-z0-9]+)?\.pages\.dev$")
_LOCAL_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?$")

# Headers we never copy between browser <-> internal apps
_HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
        "proxy-authorization", "proxy-authenticate", "authorization", "cookie", "origin", "referer",
        "content-encoding"}
_DROP_REQ_PREFIX = ("cf-", "x-forwarded", "cdn-loop")
_DROP_RESP = _HOP | {"set-cookie", "access-control-allow-origin", "access-control-allow-credentials",
                     "content-security-policy", "x-frame-options"}

app = Flask(__name__, static_folder=None)
_http = requests.Session()


def _origin_ok(origin: str) -> bool:
    origin = (origin or "").rstrip("/")
    return bool(origin) and (origin in _EXTRA_ORIGINS or _PAGES_RE.match(origin) or _LOCAL_RE.match(origin))


@app.after_request
def _cors(resp):
    origin = request.headers.get("Origin", "")
    if _origin_ok(origin):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-CSRF, X-Requested-With, X-AeroPass-Auto"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        resp.headers["Access-Control-Expose-Headers"] = "Content-Disposition, Content-Type, X-Ash-Tab"
        resp.headers["Access-Control-Max-Age"] = "600"
    return resp


def _token() -> str:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.args.get("ash_t", "") or request.headers.get("X-Ash-Token", "")


# ------------------------------------------------------------------ login
@app.get("/api/health")
def health():
    return jsonify(ok=True, app="TeSePr")


@app.route("/api/auth/login", methods=["POST", "OPTIONS"])
def login():
    if request.method == "OPTIONS":
        return Response(status=204)
    data = request.get_json(silent=True) or request.form
    client_id = (data.get("client_id") or "").strip()
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    import clients
    # No ID = the old login page (before the ID box) -> TeSePr login, so nobody is locked out until it is updated
    if client_id and not clients.is_org(client_id):   # a client's ID -> that client's login / users
        try:
            name, cid = clients.check_login(client_id, username, password)
        except ValueError as e:
            return jsonify(error=str(e)), 401
        except Exception as e:  # noqa: BLE001
            print(f"[api] client login failed ({e})")
            return jsonify(error="Cannot reach the user database (XAMPP MySQL). Start MySQL and try again."), 503
        full = f"{name}@{cid}"
        return jsonify(token=public_access.make_token(full, hours=TOKEN_HOURS), user=full)
    try:
        import auth
        user = auth.check_login(username, password)
    except Exception as e:  # noqa: BLE001  (MySQL down etc.)
        print(f"[api] login failed ({e})")
        return jsonify(error="Cannot reach the user database (XAMPP MySQL). Start MySQL and try again."), 503
    if not user:
        return jsonify(error="Wrong username or password."), 401
    name = user["username"]
    return jsonify(token=public_access.make_token(name, hours=TOKEN_HOURS), user=name)


@app.route("/api/auth/me", methods=["GET", "OPTIONS"])
def me():
    if request.method == "OPTIONS":
        return Response(status=204)
    user = public_access.token_user(_token())
    if not user:
        return jsonify(error="Please log in."), 401
    import clients
    import company   # avatar letter = Company ID-oda mudhal ezhuthu (Admin@NBA26693 -> N, TeSePr login -> T of TESEPR)
    try:
        access = clients.access_for_user(user)   # client login -> Bulk / Single per page (Settings > Client > Access)
    except Exception:  # noqa: BLE001  (DB down -> no limits shown; the proxy check below also lets it through)
        access = None
    return jsonify(user=user, initial=company.from_user(user)[:1].upper(), company=company.from_user(user),
                   admin=clients.is_settings_admin(user), access=access)   # admin -> Settings button


# Settings > Client > Access: which calls are Bulk Upload / Single Upload of which page.
# (svc, path) -> (page, mode). Web Checkin / Boarding Pass share the "bp" app: ?kind=checkin -> Web Checkin.
_ACCESS_CALLS = {
    ("bp", "api/upload"): (None, "bulk"), ("bp", "api/upload/check"): (None, "bulk"), ("bp", "api/single"): (None, "single"),
    ("wa", "api/excel/upload"): ("whatsapp", "bulk"), ("wa", "api/send"): ("whatsapp", "bulk"),
    ("wa", "api/single/verify"): ("whatsapp", "single"), ("wa", "api/single/send"): ("whatsapp", "single"),
    ("flown", "upload"): ("flown", "bulk"), ("flown", "upload/check"): ("flown", "bulk"), ("flown", "check"): ("flown", "single"),
}
_ACCESS_TEXT = {"bulk": "Bulk Upload", "single": "Single Upload"}


def _access_blocked(user: str, svc: str, path: str):
    """A client whose Access allows only Bulk (or only Single) on this page -> 403 for the other one."""
    hit = _ACCESS_CALLS.get((svc, path.strip("/")))
    if not hit or request.method != "POST" or "@" not in (user or ""):
        return None
    page, mode = hit
    if page is None:
        page = "checkin" if request.args.get("kind") == "checkin" else "bp"
    import clients
    try:
        allowed = clients.access_for_user(user).get(page, "both")
    except Exception:  # noqa: BLE001  (DB down -> do not block work)
        return None
    if allowed in ("both", mode):
        return None
    return jsonify(error=f"{_ACCESS_TEXT[mode]} is not allowed for your account on {clients.ACCESS_PAGES[page]}. "
                         f"Use {_ACCESS_TEXT[allowed]}, or contact TeSePr."), 403


# ------------------------------------------------------------------ backend apps
@app.route("/<svc>/", defaults={"path": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
           strict_slashes=False)
@app.route("/<svc>/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def proxy(svc, path):
    if svc not in SERVICES:
        return _frontend(svc + ("/" + path if path else ""))
    if request.method == "OPTIONS":   # browser pre-check (CORS)
        return Response(status=204)
    token = _token()
    user = public_access.token_user(token)
    if not user:
        return jsonify(error="Please log in.", login=True), 401
    blocked = _access_blocked(user, svc, path)
    if blocked:
        return blocked

    args = [(k, v) for k, v in request.args.items(multi=True) if k != "ash_t"]
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in _HOP and not k.lower().startswith(_DROP_REQ_PREFIX)}
    headers["X-Ash-Token"] = token   # Settings (portal) uses it to know who is logged in
    headers["X-Ash-Api"] = "1"
    try:
        up = _http.request(request.method, f"http://127.0.0.1:{SERVICES[svc]}/{path}", params=args,
                           data=request.get_data(), headers=headers, stream=True,
                           allow_redirects=False, timeout=(5, 600))
    except requests.RequestException:
        return jsonify(error=f"This part of TeSePr ({svc}) is not running on the PC right now."), 502

    out = Response(stream_with_context(up.iter_content(64 * 1024)), status=up.status_code)
    for k, v in up.raw.headers.items():
        if k.lower() not in _DROP_RESP:
            out.headers[k] = v
    loc = up.headers.get("Location")
    if loc and loc.startswith("/"):   # app said "go to /x" -> keep it inside this app: /<svc>/x
        out.headers["Location"] = f"/{svc}{loc}"
    return out


# ------------------------------------------------------------------ frontend (this PC / office network)
@app.get("/config.js")
def config_js():   # served by the PC itself -> backend = this same address
    resp = Response('window.ASH_CONFIG = { backend: "", linkUrl: "" };\n', mimetype="text/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/apps")
def apps_up():   # which backend apps are running (portal top bar dots)
    if not public_access.token_user(_token()):
        return jsonify(error="Please log in.", login=True), 401
    import socket
    out = {}
    for name, port in SERVICES.items():
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                out[name] = True
        except OSError:
            out[name] = False
    return jsonify(out)


@app.get("/api/busy")
def apps_busy():   # portal top bar: green dot only on the page that is processing right now
    if not public_access.token_user(_token()):
        return jsonify(error="Please log in.", login=True), 401
    out = {"checkin": False, "bp": False, "whatsapp": False, "flown": False}
    for svc, path in (("bp", "/api/busy"), ("wa", "/api/busy"), ("flown", "/api/busy")):
        try:
            j = _http.get(f"http://127.0.0.1:{SERVICES[svc]}{path}", timeout=1.5,
                          headers={"X-Ash-Token": _token()}).json()   # the login's company only
        except Exception:  # noqa: BLE001  (app not running -> not busy)
            continue
        if svc == "bp":
            out["checkin"], out["bp"] = bool(j.get("checkin")), bool(j.get("bp"))
        else:
            out["whatsapp" if svc == "wa" else "flown"] = bool(j.get("busy"))
    return jsonify(out)


@app.get("/")
def index():
    return _frontend("index.html")


@app.get("/<path:path>")
def _frontend(path):
    full = os.path.join(FRONTEND_DIR, path)
    if os.path.isdir(full):
        path = path.rstrip("/") + "/index.html"
    if not os.path.isfile(os.path.join(FRONTEND_DIR, path)):
        return Response("Not found", status=404)
    resp = send_from_directory(FRONTEND_DIR, path, max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def make():
    from werkzeug.serving import make_server
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    return make_server("0.0.0.0", API_PORT, app, threaded=True)


if __name__ == "__main__":
    print(f"TeSePr backend + frontend  ->  http://127.0.0.1:{API_PORT}")
    make().serve_forever()
