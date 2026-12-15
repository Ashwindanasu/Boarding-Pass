"""
Auto Cloudflare quick tunnel.

A "trycloudflare.com" quick tunnel gets a NEW random URL every time cloudflared
starts, and the old URL stops working as soon as cloudflared stops (PC restart,
terminal closed, etc.). Hard-coding yesterday's URL in PUBLIC_APP_URL therefore
breaks sending ("Failed to resolve xxxx.trycloudflare.com").

This module starts cloudflared together with the app, reads the fresh URL from
its log output, and keeps it in .tunnel_url so the send API always uses the
current one. If cloudflared dies it is restarted automatically.
"""
import atexit
import os
import re
import shutil
import socket
import subprocess
import threading
import time

import config

URL_FILE = os.path.join(config.BASE_DIR, ".tunnel_url")
_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
_proc = None
_stop = False


def _find_cloudflared():
    candidates = [
        config.CLOUDFLARED_PATH,
        shutil.which("cloudflared"),
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _write_url(url):
    try:
        with open(URL_FILE, "w", encoding="utf-8") as f:
            f.write(url or "")
    except OSError:
        pass


def current_url():
    """The live tunnel URL, or '' if the tunnel is not running."""
    try:
        with open(URL_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _wait_dns(url, timeout=60):
    host = url.split("://", 1)[1]
    end = time.time() + timeout
    while time.time() < end and not _stop:
        try:
            socket.gethostbyname(host)
            return True
        except OSError:
            time.sleep(2)
    return False


def _watch(proc, url):
    """Quick tunnel address Cloudflare-la expire aagidum (cloudflared odikittu irundhaalum) -> WhatsApp PDF link
    work aagaadhu. Portal-oda adhe check (public_access.watch_tunnel): 3 dhadava fail -> restart, pudhu URL."""
    try:
        import sys
        sys.path.insert(0, os.path.dirname(config.BASE_DIR))
        import public_access
        public_access.watch_tunnel(proc, url, "whatsapp")
    except Exception as e:  # noqa: BLE001 - check illaama irundhaalum tunnel odum
        print(f"[tunnel] address check not started ({e})")


def _run_forever(exe, port):
    global _proc
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    while not _stop:
        _write_url("")
        try:
            _proc = subprocess.Popen(
                [exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
        except OSError as e:
            print(f"[tunnel] Could not start cloudflared: {e}")
            return

        for line in _proc.stdout:
            m = _URL_RE.search(line)
            if m and not current_url():
                url = m.group(0)
                _wait_dns(url)
                _write_url(url)
                print(f"[tunnel] Public URL: {url}")
                _watch(_proc, url)   # address dead aanaa (process odinaalum) thaane pudhu address
        _proc.wait()
        _write_url("")
        if not _stop:
            print("[tunnel] cloudflared stopped - restarting in 5s...")
            time.sleep(5)


def _shutdown():
    global _stop
    _stop = True
    _write_url("")
    if _proc and _proc.poll() is None:
        _proc.terminate()


def start(port=config.APP_PORT, wait_seconds=60):
    """Start the tunnel in the background; returns the URL (or '' on failure)."""
    exe = _find_cloudflared()
    if not exe:
        print("[tunnel] cloudflared.exe not found - auto tunnel disabled.")
        return ""
    _write_url("")
    atexit.register(_shutdown)
    threading.Thread(target=_run_forever, args=(exe, port), daemon=True).start()

    end = time.time() + wait_seconds
    while time.time() < end:
        url = current_url()
        if url:
            return url
        time.sleep(1)
    print("[tunnel] Tunnel URL not received yet - it will be used once ready.")
    return ""
