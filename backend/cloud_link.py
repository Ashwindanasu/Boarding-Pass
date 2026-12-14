"""
TeSePr "cloud link": tells the Cloudflare Pages frontend where the PC (backend) is right now.

Free Cloudflare quick tunnels get a NEW address (https://xxxx.trycloudflare.com) every time TeSePr starts.
Every time that happens, this file uploads a tiny Cloudflare Worker that just answers:
    {"url": "https://xxxx.trycloudflare.com"}
The frontend (frontend/config.js -> linkUrl) asks that Worker, so the Pages link never changes.

One-time setup (needs a free Cloudflare account):
  1. .env  ->  CF_ACCOUNT_ID=...   CF_API_TOKEN=...   (token permission: Account > Workers Scripts > Edit)
  2. .venv\\Scripts\\python.exe cloud_link.py setup
     -> creates the Worker, writes its address into frontend/config.js, prints the Pages steps.
Or, with no token: Cloudflare's own tool "wrangler" (tools/node + tools/cf; one-time browser "Allow").
  cloud_link.py setup  -> link Worker + frontend/config.js + upload frontend to Pages
  cloud_link.py pages  -> upload the frontend folder to Pages again (after a page change)
"""
import envfile  # noqa: F401  (.env settings - first)
import datetime as dt
import json
import os
import re
import sys
import subprocess
import threading
import time

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_JS = os.path.join(os.path.dirname(ROOT), "frontend", "config.js")
API = "https://api.cloudflare.com/client/v4"
WORKER = os.environ.get("CF_LINK_WORKER", "ashflyer-link").strip() or "ashflyer-link"
STATE_FILE = os.path.join(ROOT, ".cloud_link.json")
PROJECT = os.path.dirname(ROOT)
FRONTEND_DIR = os.path.join(PROJECT, "frontend")
PAGES_NAME = os.environ.get("PAGES_PROJECT", "ashflyer").strip() or "ashflyer"
NODE = os.path.join(PROJECT, "tools", "node", "node.exe")
WRANGLER_JS = os.path.join(PROJECT, "tools", "cf", "node_modules", "wrangler", "bin", "wrangler.js")
LINK_DIR = os.path.join(PROJECT, "tools", "cf", "link")
_LINK_RE = re.compile(r"https://[a-z0-9.-]+\.workers\.dev")

WORKER_JS = """// TeSePr link Worker (private - uploaded by the TeSePr PC, see backend/cloud_link.py + edge_login.py)
//   GET  /       -> {"url": where the TeSePr PC is right now}
//   POST /login  -> {"token", "user"}  (works even when the PC is off; same token type the PC accepts)
const BACKEND = __URL__;
const UPDATED = __UPDATED__;
const USERS = __USERS__;          // {key: {u: name, s: salt hex, h: sha256(salt + password) hex}}
const SECRET_B64 = __SECRET__;    // backend/.ash_secret
const TOKEN_HOURS = __HOURS__;
const ORG_ID = __ORGID__;         // TeSePr's login ID (client IDs are checked by the PC)

const enc = new TextEncoder();
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
const fromHex = (h) => new Uint8Array((h.match(/../g) || []).map((x) => parseInt(x, 16)));
const b64url = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
function same(a, b) { if (a.length !== b.length) return false; let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i); return d === 0; }

async function makeToken(user) {
  const body = b64url(enc.encode(`${user}|${Math.floor(Date.now() / 1000) + TOKEN_HOURS * 3600}`));
  const key = await crypto.subtle.importKey("raw", Uint8Array.from(atob(SECRET_B64), (c) => c.charCodeAt(0)),
                                            { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return body + "." + hex(await crypto.subtle.sign("HMAC", key, enc.encode(body))).slice(0, 32);
}

export default {
  async fetch(request) {
    const headers = { "Content-Type": "application/json", "Access-Control-Allow-Origin": "*",
                      "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type",
                      "Cache-Control": "no-store" };
    const reply = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers });
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers });
    const path = new URL(request.url).pathname;
    if (path === "/login" && request.method === "POST") {
      const j = await request.json().catch(() => ({}));
      const cid = String(j.client_id || "").trim().toLowerCase();
      if (cid && cid !== ORG_ID.toLowerCase())
        return reply({ error: "Wrong ID, username or password.", known: false }, 401);   // client ID -> the PC checks it
      const name = String(j.username || "").trim(), pw = String(j.password || "");
      const u = USERS[name.toLowerCase()];
      if (!u) return reply({ error: Object.keys(USERS).length ? "Wrong username or password."
                                    : "Log in once while the TeSePr PC is on.", known: false }, 401);
      const salted = new Uint8Array([...fromHex(u.s), ...enc.encode(pw)]);
      const h = hex(await crypto.subtle.digest("SHA-256", salted));
      if (!same(h, u.h)) return reply({ error: "Wrong username or password." }, 401);
      return reply({ token: await makeToken(u.u), user: u.u });
    }
    return reply({ url: BACKEND, updated: UPDATED });
  },
};
"""


def _worker_js(url: str) -> str:
    users, secret = {}, ""
    try:
        import edge_login
        users, secret = edge_login.users(), edge_login.secret_b64()
    except Exception as e:  # noqa: BLE001
        print(f"[cloud] login list not added ({e})")
    hours = int(os.environ.get("ASH_TOKEN_HOURS", "3"))   # Cloudflare login-um 3 hours
    return (WORKER_JS.replace("__URL__", json.dumps(url or ""))
                     .replace("__UPDATED__", json.dumps(dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
                     .replace("__USERS__", json.dumps(users))
                     .replace("__SECRET__", json.dumps(secret))
                     .replace("__HOURS__", str(hours))
                     .replace("__ORGID__", json.dumps(os.environ.get("ORG_ID", "TESEPR").strip() or "TESEPR")))


def _creds():
    acct = os.environ.get("CF_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CF_API_TOKEN", "").strip()
    return acct, tok


def _api_ok() -> bool:
    acct, tok = _creds()
    return bool(acct and tok)


def _wrangler_ok() -> bool:
    return os.path.isfile(NODE) and os.path.isfile(WRANGLER_JS)


def enabled() -> bool:
    """Something to update the link with: a token, or wrangler after setup was done once."""
    return _api_ok() or (_wrangler_ok() and bool(state().get("link")))


def _wrangler(*args, cwd=None, timeout=300) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = {**os.environ, "WRANGLER_SEND_METRICS": "false",
           "PATH": os.path.dirname(NODE) + os.pathsep + os.environ.get("PATH", "")}
    r = subprocess.run([NODE, WRANGLER_JS, *args], cwd=cwd or LINK_DIR, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env, creationflags=flags,
                       stdin=subprocess.DEVNULL)
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        tail = " ".join(line.strip() for line in out.strip().splitlines()[-6:])
        raise RuntimeError(f"wrangler {args[0]} failed: {tail[:400]}")
    return out


def _wrangler_publish(js: str) -> str:
    """Deploy the link Worker with wrangler -> its https://...workers.dev address."""
    os.makedirs(LINK_DIR, exist_ok=True)
    with open(os.path.join(LINK_DIR, "worker.js"), "w", encoding="utf-8") as f:
        f.write(js)
    with open(os.path.join(LINK_DIR, "wrangler.toml"), "w", encoding="utf-8") as f:
        f.write(f'name = "{WORKER}"\nmain = "worker.js"\ncompatibility_date = "2024-09-23"\nworkers_dev = true\n')
    out = _wrangler("deploy")
    m = _LINK_RE.search(out)
    return m.group(0) if m else state().get("link", "")


def _call(method, path, **kw):
    acct, tok = _creds()
    r = requests.request(method, f"{API}/accounts/{acct}{path}", headers={"Authorization": f"Bearer {tok}"},
                         timeout=30, **kw)
    try:
        j = r.json()
    except ValueError:
        j = {}
    if not r.ok or not j.get("success", False):
        errs = "; ".join(e.get("message", "") for e in j.get("errors", [])) or r.text[:200]
        raise RuntimeError(f"Cloudflare said: {errs} (HTTP {r.status_code})")
    return j.get("result")


_PUBLISH_LOCK = threading.Lock()


def publish(url: str) -> None:
    with _PUBLISH_LOCK:   # login change + new tunnel address at the same time -> one after the other
        _publish(url)


def _publish(url: str) -> None:
    """Upload the Worker with the PC's current address."""
    js = _worker_js(url)
    if not _api_ok():
        link = _wrangler_publish(js)
        if link:
            _save_state(link=link)
        return
    meta = {"main_module": "worker.js", "compatibility_date": "2024-09-23"}
    _call("PUT", f"/workers/scripts/{WORKER}", files={
        "metadata": (None, json.dumps(meta), "application/json"),
        "worker.js": ("worker.js", js, "application/javascript+module"),
    })


def link_url() -> str:
    """https://ashflyer-link.<your-subdomain>.workers.dev"""
    sub = (_call("GET", "/workers/subdomain") or {}).get("subdomain", "")
    if not sub:
        raise RuntimeError("This Cloudflare account has no workers.dev subdomain yet. Open Cloudflare dashboard > "
                           "Workers & Pages once (it asks you to pick one), then run setup again.")
    return f"https://{WORKER}.{sub}.workers.dev"


def _enable_route() -> None:
    _call("POST", f"/workers/scripts/{WORKER}/subdomain", json={"enabled": True, "previews_enabled": False})


def _save_state(**kw) -> None:
    try:
        data = {}
        if os.path.isfile(STATE_FILE):
            with open(STATE_FILE, encoding="utf-8") as f:
                data = json.load(f)
        data.update(kw)
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except (OSError, ValueError):
        pass


def state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def publish_soon(url: str, say=print) -> None:
    """run_all.py: new tunnel address -> update the Worker in the background (retries if internet is slow)."""
    if not enabled():
        return

    def run():
        for wait in (0, 5, 15, 30, 60, 120):
            time.sleep(wait)
            try:
                publish(url)
                _save_state(url=url, at=time.time(), error="")
                say(f"[cloud] Pages frontend now points to {url}")
                return
            except Exception as e:  # noqa: BLE001
                _save_state(error=str(e))
                last = e
        say(f"[cloud] could not update the Cloudflare link ({last})")
    threading.Thread(target=run, daemon=True, name="cloud-link").start()


def write_config(link: str) -> None:
    with open(CONFIG_JS, encoding="utf-8") as f:
        s = f.read()
    s2 = re.sub(r'linkUrl:\s*"[^"]*"', f'linkUrl: "{link}"', s)
    with open(CONFIG_JS, "w", encoding="utf-8", newline="\n") as f:
        f.write(s2)


def deploy_pages() -> str:
    """Upload the frontend folder to Cloudflare Pages (wrangler). -> its address"""
    try:
        _wrangler("pages", "project", "create", PAGES_NAME, "--production-branch", "main", cwd=PROJECT)
    except RuntimeError as e:
        if "already exists" not in str(e).lower() and "8000002" not in str(e):
            raise
    out = _wrangler("pages", "deploy", FRONTEND_DIR, "--project-name", PAGES_NAME, "--branch", "main",
                    "--commit-dirty=true", cwd=PROJECT, timeout=900)
    _save_state(pages=f"https://{PAGES_NAME}.pages.dev")
    m = re.search(r"https://[a-z0-9.-]+\.pages\.dev", out)
    return m.group(0) if m else f"https://{PAGES_NAME}.pages.dev"


def setup_wrangler() -> int:
    current = ""
    try:
        import public_access
        current = public_access.urls().get("portal", "")
    except Exception:  # noqa: BLE001
        pass
    print("1/3  Making the link Worker ...")
    js = _worker_js(current)
    link = _wrangler_publish(js)
    if not link:
        print("Could not read the Worker address from wrangler.")
        return 1
    _save_state(link=link, url=current, at=time.time(), error="")
    print(f"     {link}")
    print("2/3  Writing frontend/config.js ...")
    write_config(link)
    print("3/3  Uploading the frontend to Cloudflare Pages ...")
    this = deploy_pages()
    print(f"\nDone.\n  Frontend (permanent):  https://{PAGES_NAME}.pages.dev\n  This upload:           {this}\n"
          f"  Link Worker:           {link}")
    return 0


def setup() -> int:
    if not _api_ok() and _wrangler_ok():
        return setup_wrangler()
    if not enabled():
        print("Add these two lines to the .env file first, then run this again:\n"
              "  CF_ACCOUNT_ID=<Cloudflare dashboard > Workers & Pages > right side 'Account ID'>\n"
              "  CF_API_TOKEN=<My Profile > API Tokens > Create Token > 'Edit Cloudflare Workers' template>")
        return 1
    current = ""
    try:
        import public_access
        current = public_access.urls().get("portal", "")
    except Exception:  # noqa: BLE001
        pass
    print("1/3  Uploading the link Worker ...")
    publish(current)
    print("2/3  Turning on its workers.dev address ...")
    _enable_route()
    link = link_url()
    print("3/3  Writing frontend/config.js ...")
    write_config(link)
    _save_state(link=link, url=current, at=time.time(), error="")
    print(f"\nDone. Link Worker: {link}")
    print("\nNow put the frontend on Cloudflare Pages (first time, and again after a frontend change):\n"
          "  Cloudflare dashboard > Workers & Pages > Create > Pages > Upload assets\n"
          "  Project name: ashflyer   ->  upload the folder  " + os.path.dirname(CONFIG_JS) + "  -> Deploy\n"
          "  Your permanent address:  https://ashflyer.pages.dev")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "setup"
    if cmd == "setup":
        sys.exit(setup())
    if cmd == "pages":
        print("Uploading the frontend folder to Cloudflare Pages ...")
        print("Done:", deploy_pages())
        sys.exit(0)
    if cmd == "publish" and len(sys.argv) > 2:
        publish(sys.argv[2])
        print("ok")
    else:
        print(__doc__)
