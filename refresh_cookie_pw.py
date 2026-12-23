"""Refresh the Canvas session cookie from your signed-in Chrome via the Playwright MCP
extension - a direct script, no LLM ever sees the cookie.

  python refresh_cookie_pw.py           refresh only if the saved cookie stopped working
  python refresh_cookie_pw.py --force   always re-read from Chrome
  python refresh_cookie_pw.py --check   only verify the cookie already in the configs

Updates CANVAS_COOKIE in ~/.cline/data/settings/cline_mcp_settings.json and
~/.cursor/mcp.json (only after the new cookie is verified). Never prints the value.
Exit 0 ok, 2 Chrome has no Canvas session (sign in), 3 verify failed, 4 setup problem.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
CLINE = HOME / ".cline" / "data" / "settings" / "cline_mcp_settings.json"
CURSOR = HOME / ".cursor" / "mcp.json"
ROOT = Path(__file__).resolve().parent
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8-sig"))


def save(p: Path, d: dict):
    bak = ROOT / "backups" / "cookie"
    bak.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, bak / f"{p.parent.name}-{p.name}.last")  # one rolling backup, never committed
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def canvas_base() -> str:
    try:
        cfg = json.loads((ROOT / "pipeline.config.json").read_text(encoding="utf-8-sig"))
        return cfg["canvas_base_url"].rstrip("/")
    except Exception:
        return load(CLINE)["mcpServers"]["canvas"]["transport"]["env"]["CANVAS_BASE_URL"].rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def verify(cookie: str) -> bool:
    req = urllib.request.Request(f"{canvas_base()}/api/v1/users/self",
                                 headers={"Cookie": cookie, "Accept": "application/json"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=20) as r:
            return r.status == 200 and b'"id"' in r.read(4000)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return False


def mcp_cookie(domain: str) -> str | None:
    """Ask the Playwright MCP (extension mode, your real Chrome profile) for canvas_session."""
    t = load(CLINE)["mcpServers"]["playwright"]["transport"]
    env = dict(os.environ, **(t.get("env") or {}))
    p = subprocess.Popen([t["command"], *t["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env, creationflags=NO_WINDOW)
    out: dict = {}

    def send(m):
        p.stdin.write((json.dumps(m) + "\n").encode())
        p.stdin.flush()

    def read(rid, timeout):
        def rd():
            while True:
                line = p.stdout.readline()
                if not line:
                    return
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if msg.get("id") == rid:
                    out[rid] = msg
                    return
        th = threading.Thread(target=rd, daemon=True)
        th.start()
        th.join(timeout)
        return out.get(rid)

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "cookie-refresh", "version": "1"}}})
        if not read(1, 60):
            return None
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        # list by domain (get-by-name may pick another site's cookie of the same name)
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {"name": "browser_cookie_list", "arguments": {"domain": domain}}})
        r = read(2, 90)
        if not r or "result" not in r:
            return None
        text = "".join(c.get("text", "") for c in r["result"].get("content", []) if c.get("type") == "text")
        # result text is JSON-ish; find canvas_session value without echoing anything
        import re
        m = re.search(r'"name"\s*:\s*"canvas_session"[^}]*?"value"\s*:\s*"([^"]+)"', text) or \
            re.search(r'"value"\s*:\s*"([^"]+)"[^}]*?"name"\s*:\s*"canvas_session"', text) or \
            re.search(r"canvas_session[=:\s]+([A-Za-z0-9%_\-+/.]{40,})", text)
        return m.group(1) if m else None
    finally:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)


def current_cookie() -> str:
    return str(load(CLINE)["mcpServers"]["canvas"]["transport"]["env"].get("CANVAS_COOKIE", ""))


def main() -> int:
    if not CLINE.exists():
        print("Cline MCP settings not found"); return 4
    if "--check" in sys.argv:
        ok = verify(current_cookie())
        print("Canvas session: " + ("valid" if ok else "EXPIRED - run refresh")); return 0 if ok else 3
    # Don't open the Playwright extension connection (a visible Chrome prompt) unless needed.
    if "--force" not in sys.argv and verify(current_cookie()):
        print("Canvas session still valid - nothing to refresh (use --force to re-read from Chrome)."); return 0
    host = canvas_base().split("://", 1)[-1]
    val = mcp_cookie(host)
    if not val:
        if verify(current_cookie()):
            print(f"Chrome returned no canvas_session for {host}, but the saved cookie is still valid - nothing to do.")
            return 0
        print(f"No canvas_session in Chrome for {host}. Sign in to Canvas in Chrome (with the Playwright "
              "extension connected), then run this again.")
        return 2
    cookie = "canvas_session=" + val
    if not verify(cookie):
        print("Got a cookie from Chrome but Canvas rejected it - sign in to Canvas again in Chrome."); return 3
    changed = cookie != current_cookie()
    if changed:
        d = load(CLINE); d["mcpServers"]["canvas"]["transport"]["env"]["CANVAS_COOKIE"] = cookie; save(CLINE, d)
        if CURSOR.exists():
            d = load(CURSOR)
            if "canvas" in d.get("mcpServers", {}):
                d["mcpServers"]["canvas"].setdefault("env", {})["CANVAS_COOKIE"] = cookie; save(CURSOR, d)
    print("Canvas cookie verified" + (" and saved to Cline + Cursor configs." if changed else " (unchanged)."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
