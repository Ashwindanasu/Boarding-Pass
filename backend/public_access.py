"""
TeSePr Internet Access (Cloudflare quick tunnel) - free, no domain needed.

  * run_all.py  -> start_tunnels(): portal (8000), Web Checkin / Boarding Pass (5000), Flown (5100)
                   get a https://xxxx.trycloudflare.com address each. (WhatsApp already has its own tunnel.)
  * portal.py   -> when opened from the internet, the tabs load from those addresses with a login token.
  * every app   -> protect(app): requests that come through Cloudflare must carry a valid token
                   (given only to users logged in to the portal). Requests on this PC are not changed.

The address changes every time cloudflared starts: Settings -> 8. Internet Access shows the current one.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
URLS_FILE = os.path.join(ROOT, ".public_urls.json")
SECRET_FILE = os.path.join(ROOT, ".ash_secret")
WA_URL_FILE = os.path.join(ROOT, "WhatsApp", ".tunnel_url")
TOKEN_HOURS = int(os.environ.get("ASH_TOKEN_HOURS", "3"))   # login 3 hours mattum, apram thaane logout
_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
_lock = threading.Lock()
_procs = []
_stop = False


# ------------------------------------------------------------------ addresses

def _read_urls() -> dict:
    try:
        with open(URLS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _set_url(name: str, url: str) -> None:
    with _lock:
        data = _read_urls()
        data[name] = url or ""
        try:
            with open(URLS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError:
            pass


def urls() -> dict:
    """{'portal', 'bp', 'flown', 'whatsapp'} -> current public address ('' if not ready)."""
    data = _read_urls()
    try:
        with open(WA_URL_FILE, encoding="utf-8") as f:
            data["whatsapp"] = f.read().strip()
    except OSError:
        data["whatsapp"] = ""
    return {k: data.get(k, "") for k in ("portal", "bp", "flown", "whatsapp")}


# ------------------------------------------------------------------ tunnels

def find_cloudflared():
    for c in (os.environ.get("CLOUDFLARED_PATH"), shutil.which("cloudflared"),
              r"C:\Program Files (x86)\cloudflared\cloudflared.exe", r"C:\Program Files\cloudflared\cloudflared.exe"):
        if c and os.path.isfile(c):
            return c
    return None


def _wait_dns(url: str, timeout: int = 60) -> None:
    host = url.split("://", 1)[1]
    end = time.time() + timeout
    while time.time() < end and not _stop:
        try:
            socket.gethostbyname(host)
            return
        except OSError:
            time.sleep(2)


def tunnel_dead(url: str) -> bool:
    """Quick tunnel address Cloudflare-la poyiducha? (DNS illa / 530 'tunnel not found' / connect aagala).
    Internet-e illana False (adhu tunnel thappu illa - cloudflared thaane thirumba connect aagum)."""
    import urllib.error
    import urllib.request
    try:
        socket.gethostbyname("www.cloudflare.com")
    except OSError:
        return False
    try:
        socket.gethostbyname(url.split("://", 1)[1])
    except OSError:
        return True
    try:
        urllib.request.urlopen(urllib.request.Request(url + "/", method="HEAD"), timeout=20).close()
        return False
    except urllib.error.HTTPError as e:
        return e.code in (530, 1033)   # matha codes (401, 404, 502...) = tunnel uyiroda irukku
    except Exception:  # noqa: BLE001 - timeout / connection reset
        return True


def watch_tunnel(proc, url: str, label: str, every: int = 60, fails_max: int = 3) -> None:
    """cloudflared odikittu irundhaalum address dead aagidum (Cloudflare quick tunnel expire). Appo andha
    process-ai stop pannum -> _run_forever pudhu address-oda thirumba start pannum (website-kum pogum)."""
    def loop():
        fails = 0
        time.sleep(every)
        while proc.poll() is None and not _stop:
            fails = fails + 1 if tunnel_dead(url) else 0
            if fails >= fails_max:
                print(f"[internet] {label} address stopped working ({url}) - getting a new one")
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
                return
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name=f"tunnel-watch-{label}").start()


def _run_forever(exe: str, name: str, port: int, on_url=None) -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    while not _stop:
        _set_url(name, "")
        try:
            proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    encoding="utf-8", errors="replace", creationflags=flags)
        except OSError as e:
            print(f"[internet] could not start cloudflared ({e})")
            return
        _procs.append(proc)
        got = False

        def _no_url_guard(p=proc):
            """cloudflared address kudukkaama maatikittaa (Cloudflare quick tunnel request hang) -> 90 sec apram
            stop; keezha irukkura loop pudhu cloudflared start pannum (illana website 'PC is offline'-nu nikkum)."""
            time.sleep(90)
            if not got and p.poll() is None and not _stop:
                print(f"[internet] {name}: no address from Cloudflare in 90 sec - trying again")
                try:
                    p.terminate()
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=_no_url_guard, daemon=True, name=f"tunnel-guard-{name}").start()
        for line in proc.stdout:
            m = _URL_RE.search(line)
            if m and not got:
                got = True
                _wait_dns(m.group(0))
                _set_url(name, m.group(0))
                watch_tunnel(proc, m.group(0), name)   # address dead aanaa thaane pudhusu
                if on_url:
                    on_url(name, m.group(0))
        proc.wait()
        _set_url(name, "")
        if not _stop:
            time.sleep(5)   # cloudflared stopped (internet down?) -> start again, new address


def start_tunnels(ports: dict, on_url=None) -> bool:
    """ports = {'portal': 8000, 'bp': 5000, 'flown': 5100}. Runs in the background, restarts by itself."""
    exe = find_cloudflared()
    if not exe:
        return False
    with _lock:
        try:
            os.remove(URLS_FILE)
        except OSError:
            pass
    for name, port in ports.items():
        threading.Thread(target=_run_forever, args=(exe, name, port, on_url), daemon=True,
                         name=f"tunnel-{name}").start()
    return True


def stop_tunnels() -> None:
    global _stop
    _stop = True
    for p in _procs:
        try:
            if p.poll() is None:
                p.terminate()
        except Exception:
            pass
    try:
        os.remove(URLS_FILE)
    except OSError:
        pass


# ------------------------------------------------------------------ login token

def _secret() -> bytes:
    try:
        with open(SECRET_FILE, "rb") as f:
            key = f.read()
            if len(key) >= 32:
                return key
    except OSError:
        pass
    key = os.urandom(48)
    with open(SECRET_FILE, "wb") as f:
        f.write(key)
    return key


def make_token(user: str, hours: int = TOKEN_HOURS) -> str:
    body = base64.urlsafe_b64encode(f"{user}|{int(time.time()) + hours * 3600}".encode()).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{sig}"


def token_user(token: str) -> str:
    """Valid token -> the user name in it; else ''."""
    if not check_token(token):
        return ""
    try:
        body = token.split(".", 1)[0]
        return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().rsplit("|", 1)[0]
    except Exception:
        return ""


def check_token(token: str) -> bool:
    try:
        body, sig = (token or "").split(".", 1)
        good = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, good):
            return False
        _user, exp = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().rsplit("|", 1)
        left = int(exp) - time.time()
        # 0 < left <= 3 hours: pazhaya 7-day tokens (3 hours-ku mela) -> thirumba login pannanum
        return 0 < left <= TOKEN_HOURS * 3600 + 300
    except Exception:
        return False


def is_remote(request) -> bool:
    """True when the request came through Cloudflare (internet), False on this PC / office network."""
    return bool(request.headers.get("Cf-Connecting-Ip") or request.headers.get("Cf-Ray"))


# Pages opened from the internet: keep the token on every click / fetch / download of this app.
_KEEP_TOKEN_JS = """<script>(function () {
  var K = "ash_t", u = new URL(location.href), t = u.searchParams.get(K);
  try { if (t) sessionStorage.setItem(K, t); else t = sessionStorage.getItem(K); } catch (e) {}
  if (!t) return;
  function add(href) {
    try { var x = new URL(href, location.href); if (x.origin !== location.origin) return href;
          if (!x.searchParams.get(K)) x.searchParams.set(K, t); return x.toString(); } catch (e) { return href; }
  }
  var f = window.fetch;
  window.fetch = function (input, init) {
    if (typeof input === "string" || input instanceof URL) input = add(String(input));
    else if (input && input.url) input = new Request(add(input.url), input);
    return f.call(this, input, init);
  };
  var o = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (m, url) { arguments[1] = add(url); return o.apply(this, arguments); };
  var w = window.open; window.open = function (url) { if (url) arguments[0] = add(url); return w.apply(this, arguments); };
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a[href]");
    if (a && !a.getAttribute("href").startsWith("#") && !a.getAttribute("href").startsWith("javascript:")) a.href = add(a.href);
  }, true);
  document.addEventListener("submit", function (e) { var fm = e.target; if (fm.action) fm.action = add(fm.action); }, true);
})();</script>"""

_OPEN_PATHS = ("/static/", "/favicon", "/manifest", "/sw.js", "/api/boardingpass/file/")
_HEAD = re.compile(r"<head[^>]*>", re.I)
_DENIED = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TeSePr</title><body style="font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;
margin:0;background:#f4f6fb;color:#0f172a"><div style="text-align:center;padding:24px"><h2>Please log in</h2>
<p style="color:#64748b">Open the TeSePr address and log in. This page opens from there.</p></div></body>"""


def protect(app) -> None:
    """Internet requests to this app need the portal login token. Requests on this PC: no change."""
    from flask import Response, request

    @app.before_request
    def _ash_internet_login():
        if not is_remote(request) or request.path.startswith(_OPEN_PATHS):
            return None
        token = request.args.get("ash_t") or request.headers.get("X-Ash-Token") or request.cookies.get("ash_t")
        if check_token(token):
            return None
        return Response(_DENIED, status=401, mimetype="text/html")

    @app.after_request
    def _ash_internet_keep(resp):
        try:
            if not is_remote(request):
                return resp
            token = request.args.get("ash_t")
            if token and check_token(token):
                resp.set_cookie("ash_t", token, max_age=TOKEN_HOURS * 3600, secure=True, httponly=True, samesite="None")
            if resp.mimetype == "text/html" and not resp.direct_passthrough and resp.status_code == 200:
                html = resp.get_data(as_text=True)
                m = _HEAD.search(html)
                if m and "ash_t" not in html[:m.end() + 50]:
                    resp.set_data(html[:m.end()] + _KEEP_TOKEN_JS + html[m.end():])
        except Exception:
            pass
        return resp
