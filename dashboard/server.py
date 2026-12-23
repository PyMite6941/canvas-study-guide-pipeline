"""Canvas Study Helper dashboard.

Security model (defence in depth):
  1. Listens on 127.0.0.1 only. Nothing off-box can reach it directly.
  2. Every request must carry X-Dashboard-Proxy-Secret, which only Caddy knows
     (dashboard/.proxy-secret, passed to Caddy through an env var). Other local
     processes that find the port still get 403.
  3. Caddy listens only on this machine's Tailscale addresses (tailnet-only, not
     Funnel) and forwards the caller's tailnet IP. The dashboard asks the local
     tailscaled `whois` for that IP and only admits logins in config.json
     (default: the owner of this node).
  4. State-changing requests need X-Requested-With: dashboard and a matching
     Origin, so a hostile page in your browser cannot drive it (CSRF).

Standard library only. Run: python dashboard/server.py
"""
from __future__ import annotations

import datetime as dt
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATIC = HERE / "static"
CONFIG_PATH = HERE / "config.json"
SECRET_PATH = HERE / ".proxy-secret"
JOB_LOG_DIR = ROOT / "logs" / "dashboard"
JOB_LOG_DIR.mkdir(parents=True, exist_ok=True)

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
OMNI_BASE = "http://127.0.0.1:20128"


# ---------------------------------------------------------------- config ----
def load_config() -> dict:
    cfg = {"bind": "127.0.0.1", "port": 8787, "allowed_logins": [], "max_upload_bytes": 2_000_000}
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")))
    if not cfg["allowed_logins"]:
        owner = tailscale_owner_login()
        if owner:
            cfg["allowed_logins"] = [owner]
    return cfg


def load_secret() -> str:
    s = os.environ.get("STUDY_DASH_SECRET") or (SECRET_PATH.read_text().strip() if SECRET_PATH.exists() else "")
    if len(s) < 32:
        sys.exit("dashboard/.proxy-secret missing or too short - run dashboard/install.ps1 first")
    return s


def run(cmd: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace")


def tailscale_json(*args: str) -> dict | None:
    try:
        # `--json` goes after the (sub)command words but before positional args:
        #   tailscale status --json | tailscale serve status --json | tailscale whois --json <ip>
        words = list(args)
        pos = [w for w in words if w[0].isdigit() or ":" in w]
        cmd = [w for w in words if w not in pos]
        r = run(["tailscale", *cmd, "--json", *pos], timeout=10)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except Exception:
        return None


def tailscale_owner_login() -> str:
    st = tailscale_json("status")
    try:
        return st["User"][str(st["Self"]["UserID"])]["LoginName"]
    except Exception:
        return ""


_whois_cache: dict[str, tuple[float, str]] = {}
_whois_lock = threading.Lock()


def whois_login(ip: str) -> str:
    """Tailnet login that owns the node at `ip`, or '' if not a tailnet peer."""
    if not re.fullmatch(r"[0-9a-fA-F:.]{3,45}", ip or ""):
        return ""
    now = time.time()
    with _whois_lock:
        hit = _whois_cache.get(ip)
        if hit and now - hit[0] < 300:
            return hit[1]
    login = ""
    data = tailscale_json("whois", ip)
    if data:
        login = (data.get("UserProfile") or {}).get("LoginName", "")
        # tagged nodes (servers) have no human owner - never admit them
        if (data.get("Node") or {}).get("Tags"):
            login = ""
    with _whois_lock:
        _whois_cache[ip] = (now, login)
    return login


# ---------------------------------------------------------------- jobs ------
class Job:
    def __init__(self, jid: str, label: str, cmd: list[str]):
        self.id, self.label, self.cmd = jid, label, cmd
        self.log_path = JOB_LOG_DIR / f"job-{jid}.log"
        self.started = dt.datetime.now().isoformat(timespec="seconds")
        self.ended: str | None = None
        self.returncode: int | None = None
        self.proc: subprocess.Popen | None = None
        self.cancelled = False

    def start(self):
        f = open(self.log_path, "w", encoding="utf-8", errors="replace")
        f.write(f"$ {' '.join(self.cmd)}\n")
        f.flush()
        self.proc = subprocess.Popen(self.cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        threading.Thread(target=self._wait, args=(f,), daemon=True).start()

    def _wait(self, f):
        self.returncode = self.proc.wait()
        self.ended = dt.datetime.now().isoformat(timespec="seconds")
        f.write(f"\n[dashboard] exit code {self.returncode}{' (cancelled)' if self.cancelled else ''}\n")
        f.close()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.returncode is None

    def cancel(self):
        if self.running:
            self.cancelled = True
            run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], timeout=15)

    def to_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "started": self.started, "ended": self.ended,
                "returncode": self.returncode, "running": self.running, "cancelled": self.cancelled}


class JobManager:
    """One job at a time: the pipeline shares Chrome, OmniRoute rate limits and out/."""

    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def current(self) -> Job | None:
        return next((j for j in self.jobs.values() if j.running), None)

    def start(self, label: str, cmd: list[str]) -> Job:
        with self.lock:
            if self.current():
                raise RuntimeError("a job is already running")
            jid = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            job = Job(jid, label, cmd)
            job.start()
            self.jobs[jid] = job
            # keep the last 30 in memory
            for old in sorted(self.jobs)[:-30]:
                if not self.jobs[old].running:
                    del self.jobs[old]
            return job


JOBS = JobManager()


def ps_cmd(script: str, *args: str) -> list[str]:
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / script), *args]


# ---------------------------------------------------------------- data ------
def omni_key() -> str:
    if os.environ.get("OMNIROUTE_API_KEY"):
        return os.environ["OMNIROUTE_API_KEY"]
    for p in (Path.home() / ".cline" / "data" / "settings" / "cline_mcp_settings.json", Path.home() / ".cursor" / "mcp.json"):
        try:
            o = json.loads(p.read_text(encoding="utf-8-sig"))["mcpServers"]["omniroute"]
            return (o.get("transport") or o)["env"]["OMNIROUTE_API_KEY"]
        except Exception:
            continue
    return ""


def omni_get(path: str, timeout: float = 8):
    req = urllib.request.Request(f"{OMNI_BASE}{path}", headers={"Authorization": f"Bearer {omni_key()}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def omni_combos() -> list[dict]:
    data = omni_get("/v1/combos")
    return [{"name": c.get("name"), "strategy": c.get("strategy"),
             "models": [m.get("model") for m in c.get("models", [])]} for c in data.get("data", [])]


def omniroute_status() -> dict:
    """Cheap: /api/health + /v1/combos (the /v1/models list is ~1000 entries and slow)."""
    t0 = time.time()
    try:
        omni_get("/api/health", timeout=5)
        ms = int((time.time() - t0) * 1000)
    except Exception as e:
        return {"up": False, "error": type(e).__name__}
    try:
        combos = omni_combos()
    except urllib.error.HTTPError as e:
        return {"up": True, "ms": ms, "error": f"HTTP {e.code} on /v1/combos (check API key)"}
    except Exception as e:
        return {"up": True, "ms": ms, "error": type(e).__name__}
    names = {c["name"] for c in combos}
    return {"up": True, "ms": ms, "combos": combos,
            "has_writer": "zdr-writer" in names, "has_auditor": "zdr-auditor" in names}


def omniroute_test(model: str) -> dict:
    """Tiny live completion through a combo/model: proves routing + provider keys work."""
    body = json.dumps({"model": model, "max_tokens": 600, "temperature": 0,
                       "messages": [{"role": "user", "content": "Reply with exactly: OK"}]}).encode()
    req = urllib.request.Request(f"{OMNI_BASE}/v1/chat/completions", data=body, method="POST",
                                 headers={"Authorization": f"Bearer {omni_key()}", "Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read())
        ch = (d.get("choices") or [{}])[0]
        return {"ok": True, "ms": int((time.time() - t0) * 1000), "served_by": d.get("model"),
                "finish": ch.get("finish_reason"), "reply": ((ch.get("message") or {}).get("content") or "")[:80]}
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"HTTP {e.code}: {detail}"}
    except Exception as e:
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": type(e).__name__}


# ---------------------------------------------------------------- cline -----
HOME = Path.home()
CLINE_SETTINGS = HOME / ".cline" / "data" / "settings"
CLINE_PROVIDERS = CLINE_SETTINGS / "providers.json"
CLINE_MCP = CLINE_SETTINGS / "cline_mcp_settings.json"
CURSOR_MCP = HOME / ".cursor" / "mcp.json"
NPM = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming")) / "npm"
CLINE_JS = NPM / "node_modules" / "cline" / "bin" / "cline"
MOCK_COMMANDS = {"echo", "true", "cat", "type", "printf", "rem"}
SHADOW_GLOBS = [".cursor/mcp.json", ".vscode/mcp.json", ".mcp.json", ".cline/**/cline_mcp_settings.json",
                ".clinerules/**/*.json", "**/cline_mcp_settings.json"]
# Prepended to every dashboard-launched Cline task: the failure this whole setup exists to prevent.
CLINE_GUARD = ("RULES FOR THIS TASK: Use only real tool calls. If an MCP tool is missing, fails, or looks mocked "
               "(for example a server whose command is `echo`), STOP and report that - never simulate, guess, or "
               "reconstruct what a tool would have returned, and never reuse old output files as if they were new. "
               "Do not write study-guide answers yourself.\n\nTASK:\n")


def cline_js_cmd(*args: str) -> list[str]:
    """Run Cline through node directly - never through cline.cmd, where cmd.exe would parse the prompt."""
    node = shutil.which("node") or "node"
    return [node, str(CLINE_JS), *args]


def read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json_with_backup(p: Path, data: dict):
    bak = ROOT / "backups" / "dashboard"
    bak.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, bak / f"{p.name}-{dt.datetime.now():%Y%m%d-%H%M%S}")
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def server_entry(name: str, cfg: dict, source: str) -> dict:
    t = cfg.get("transport", cfg)  # Cline nests under transport; Cursor does not
    cmd, args = str(t.get("command", "")), [str(a) for a in t.get("args", [])]
    env = t.get("env") or {}
    # `cmd /c X ...` -> the real program is X
    prog = args[1] if cmd.lower() in ("cmd", "cmd.exe") and len(args) > 1 and args[0].lower() == "/c" else cmd
    issues = []
    if Path(prog).name.lower().removesuffix(".exe") in MOCK_COMMANDS:
        issues.append(f"MOCKED: command is `{prog}` - tools will return nothing real")
    if name == "canvas":
        ck = str(env.get("CANVAS_COOKIE", ""))
        if not ck.startswith("canvas_session=") or len(ck) < 100:
            issues.append("CANVAS_COOKIE missing or malformed")
    if name == "omniroute" and "localhost" in str(env.get("OMNIROUTE_BASE_URL", "")):
        issues.append("OMNIROUTE_BASE_URL uses localhost (slow IPv6 fallback) - use 127.0.0.1")
    return {"name": name, "source": source, "disabled": bool(cfg.get("disabled")),
            "command": " ".join([prog] + args[2:] if prog != cmd else [cmd] + args)[:200],
            "env_keys": sorted(env), "issues": issues}


def shadow_configs() -> list[dict]:
    """Project-local MCP configs override the global ones - this is how canvas got mocked as `echo`."""
    found = {}
    for pat in SHADOW_GLOBS:
        for p in ROOT.glob(pat):
            rel = p.relative_to(ROOT).as_posix()
            if rel.startswith(("node_modules/", "backups/")) or not p.is_file():
                continue
            mocked = []
            try:
                for n, c in (read_json(p).get("mcpServers") or {}).items():
                    if server_entry(n, c, rel)["issues"]:
                        mocked.append(n)
            except Exception:
                mocked.append("(unparseable)")
            found[rel] = {"path": rel, "servers_with_issues": mocked}
    return list(found.values())


_cache: dict[str, tuple[float, object]] = {}


def cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def cline_status() -> dict:
    out: dict = {"installed": CLINE_JS.exists()}
    if not out["installed"]:
        return out
    out["version"] = cached("cline_ver", 3600, lambda: run(cline_js_cmd("--version"), timeout=30).stdout.strip())
    try:
        prov = read_json(CLINE_PROVIDERS)
        cur = prov.get("lastUsedProvider", "")
        s = ((prov.get("providers") or {}).get(cur) or {}).get("settings") or {}
        out["provider"] = {"id": cur, "model": s.get("model"), "base_url": s.get("baseUrl"),
                           "via_omniroute": ":20128" in str(s.get("baseUrl", "")),
                           "has_key": bool(s.get("apiKey"))}
    except Exception as e:
        out["provider"] = {"error": type(e).__name__}
    servers = []
    for path, label in ((CLINE_MCP, "cline"), (CURSOR_MCP, "cursor")):
        try:
            for n, c in (read_json(path).get("mcpServers") or {}).items():
                servers.append(server_entry(n, c, label))
        except Exception:
            servers.append({"name": "(config unreadable)", "source": label, "issues": [f"cannot parse {path.name}"]})
    out["mcp"] = servers
    out["shadows"] = shadow_configs()

    def sessions():
        r = run(cline_js_cmd("history", "--json", "--limit", "12"), timeout=40)
        try:
            rows = json.loads(r.stdout)
        except Exception:
            return []
        return [{"id": x.get("sessionId"), "status": x.get("status"), "exit": x.get("exitCode"),
                 "model": x.get("model"), "started": x.get("startedAt"), "ended": x.get("endedAt"),
                 "prompt": (x.get("prompt") or "").replace(CLINE_GUARD, "")[:240]} for x in rows]
    # don't touch Cline while the Downloads agent is using it (a second CLI client can abort its session)
    out["sessions"] = _cache.get("cline_sessions", (0, []))[1] if (ROOT / "out" / ".agent.lock").exists() else cached("cline_sessions", 20, sessions)
    return out


def set_cline_model(model: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,120}", model or ""):
        raise ValueError("bad model id")
    valid = {c["name"] for c in omni_combos()}
    if model not in valid:
        valid |= {m.get("id") for m in omni_get("/v1/models", timeout=30).get("data", [])}
    if model not in valid:
        raise ValueError("OmniRoute does not offer that model/combo")
    prov = read_json(CLINE_PROVIDERS)
    cur = prov.get("lastUsedProvider", "")
    s = prov["providers"][cur]["settings"]
    if ":20128" not in str(s.get("baseUrl", "")):
        raise ValueError("Cline's active provider is not OmniRoute; not changing it")
    old = s.get("model")
    s["model"] = model
    prov["providers"][cur]["updatedAt"] = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    write_json_with_backup(CLINE_PROVIDERS, prov)
    _cache.pop("cline_sessions", None)
    return {"ok": True, "old": old, "new": model}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def canvas_check() -> dict:
    """Is the saved Canvas cookie still a live session? (status only - no personal data returned)"""
    try:
        env = read_json(CLINE_MCP)["mcpServers"]["canvas"]["transport"]["env"]
        base, cookie = str(env.get("CANVAS_BASE_URL", "")).rstrip("/"), str(env.get("CANVAS_COOKIE", ""))
    except Exception:
        return {"ok": False, "error": "no canvas entry in Cline MCP settings"}
    if not base.startswith("https://") or not cookie:
        return {"ok": False, "error": "canvas base URL or cookie missing"}
    req = urllib.request.Request(f"{base}/api/v1/users/self", headers={"Cookie": cookie, "Accept": "application/json"})
    opener = urllib.request.build_opener(_NoRedirect)
    t0 = time.time()
    try:
        with opener.open(req, timeout=15) as r:
            ok = r.status == 200 and b'"id"' in r.read(4000)
            return {"ok": ok, "status": r.status, "ms": int((time.time() - t0) * 1000)}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": "session expired - refresh the cookie" if e.code in (301, 302, 401, 403) else f"HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}


def tailscale_status() -> dict:
    st = tailscale_json("status") or {}
    serve = tailscale_json("serve", "status") or {}
    funnel = [k for k, v in (serve.get("AllowFunnel") or {}).items() if v]
    funnel_targets = []
    for host in funnel:
        for path, h in ((serve.get("Web") or {}).get(host, {}).get("Handlers") or {}).items():
            funnel_targets.append(f"https://{host}{path} -> {h.get('Proxy') or h.get('Path') or '?'}")
    self_ = st.get("Self") or {}
    return {"backend": st.get("BackendState"), "dns_name": (self_.get("DNSName") or "").rstrip("."),
            "ips": self_.get("TailscaleIPs", []), "funnel": funnel_targets}


def file_info(p: Path) -> dict | None:
    if not p.exists():
        return None
    s = p.stat()
    return {"bytes": s.st_size, "modified": dt.datetime.fromtimestamp(s.st_mtime).isoformat(timespec="seconds")}


def guides() -> list[dict]:
    out = []
    for g in sorted((ROOT / "guides").glob("*.md")):
        stem = g.stem
        status_p = ROOT / "out" / f"{stem}-status.json"
        status = None
        if status_p.exists():
            try:
                status = json.loads(status_p.read_text(encoding="utf-8-sig"))
            except Exception:
                status = {"verdict": "UNREADABLE"}
        else:
            audit_p = ROOT / "out" / f"{stem}-audit.json"
            if audit_p.exists():
                try:
                    status = {"verdict": json.loads(audit_p.read_text(encoding="utf-8-sig")).get("verdict"), "legacy": True}
                except Exception:
                    status = {"verdict": "UNPARSEABLE", "legacy": True}
        questions = sum(1 for line in g.read_text(encoding="utf-8-sig", errors="replace").splitlines()
                        if line.strip().endswith("?"))
        out.append({
            "stem": stem, "questions": questions,
            "guide": file_info(g), "source": file_info(ROOT / "sources" / f"{stem}.md"),
            "draft": file_info(ROOT / "out" / f"{stem}-draft.md"),
            "audit": file_info(ROOT / "out" / f"{stem}-audit.json"),
            "status": status,
            "grade": _read_grade(stem),
            "filled": file_info(fp) if (fp := filled_path(stem)) else None,
        })
    return out


# ---------------------------------------------------------- study guides ----
def pipeline_cfg() -> dict:
    p = ROOT / "pipeline.config.json"
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}


def course_list() -> list[dict]:
    out = []
    for name, v in (pipeline_cfg().get("courses") or {}).items():
        out.append({"name": name, "id": v.get("id") if isinstance(v, dict) else v})
    return out


def py_cmd(script: str, *args: str) -> list[str]:
    return [shutil.which("python") or sys.executable, "-u", str(ROOT / script), *args]


def py_run(script: str, *args: str, stdin: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(py_cmd(script, *args), input=stdin, capture_output=True, text=True, timeout=timeout,
                          cwd=ROOT, creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace",
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"))


def canvas_courses() -> list[dict]:
    def fetch():
        r = py_run("canvas_scrape.py", "courses", timeout=60)
        if r.returncode:
            raise RuntimeError("could not read your Canvas courses - check the Canvas sign-in")
        out = []
        for line in r.stdout.splitlines():
            m = re.match(r"\s*(\d+)\s+(\S*)\s+(.*)$", line)
            if m:
                out.append({"id": int(m.group(1)), "code": m.group(2), "name": m.group(3).strip()})
        return out
    known = {int(c["id"]) for c in course_list() if str(c["id"]).isdigit()}
    return [dict(c, added=c["id"] in known) for c in cached("canvas_courses", 600, fetch)]


def add_course(body: dict) -> dict:
    name = re.sub(r"[^a-z0-9]", "", str(body.get("name", "")).lower())
    try:
        cid = int(body.get("id"))
    except (TypeError, ValueError):
        raise ValueError("bad course id")
    if not 2 <= len(name) <= 20:
        raise ValueError("short name: 2-20 letters/numbers, like history1")
    code = str(body.get("code") or "")
    parts = re.split(r"[-_\s]+", code)
    match = [m for m in {"".join(parts[:2]), "-".join(parts[:2])} if len(m) >= 4] if len(parts) >= 2 else []
    p = ROOT / "pipeline.config.json"
    cfg = pipeline_cfg()
    if name in (cfg.get("courses") or {}):
        raise ValueError(f"'{name}' is already one of your courses")
    shutil.copy2(p, ROOT / "backups" / f"pipeline.config-{dt.datetime.now():%Y%m%d-%H%M%S}.json") if p.exists() else None
    cfg.setdefault("courses", {})[name] = {"id": cid, "match": sorted(match)}
    p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    _cache.pop("canvas_courses", None)
    return {"name": name, "id": cid, "match": sorted(match)}


def canvas_modules(course: str) -> list[dict]:
    if course not in {c["name"] for c in course_list()}:
        raise ValueError("unknown course")
    def fetch():
        r = py_run("canvas_scrape.py", "modules", course, timeout=60)
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "Canvas error")
        mods = []
        for line in r.stdout.splitlines():
            m = re.match(r"\s*(\d+)\.\s+(.*?)\s+\((\d+) items\)", line)
            if m:
                num = re.search(r"(?:module|unit|week|chapter|lesson|topic)\s*0*(\d+)", m.group(2), re.I)
                mods.append({"position": int(m.group(1)), "name": m.group(2), "number": int(num.group(1)) if num else None})
        return mods
    return cached(f"modules:{course}", 600, fetch)


def style_summary() -> dict:
    p = ROOT / "style_profile.json"
    if not p.exists():
        return {"exists": False}
    prof = json.loads(p.read_text(encoding="utf-8"))
    keep = ("n", "words_total", "words_median", "words_p10", "words_p90", "sentences_mean", "contractions_per_100w",
            "fragment_rate", "reading_grade", "top_openers", "connectors_per_100w", "patterns", "built_at")
    return {"exists": True, **{k: prof.get(k) for k in keep},
            "samples_file_present": (ROOT / "samples.txt").exists()}


def filled_path(stem: str) -> Path | None:
    idx_p = ROOT / "inbox" / "index.json"
    if not idx_p.exists():
        return None
    e = json.loads(idx_p.read_text(encoding="utf-8")).get(stem)
    if not e:
        return None
    out_dir = pipeline_cfg().get("output_dir")
    if out_dir:
        base = Path(out_dir).expanduser()
    else:
        sys.path.insert(0, str(ROOT))
        import ingest  # noqa: E402
        base = ingest.downloads_dir() / "Completed Study Guides"
    sys.path.insert(0, str(ROOT))
    import fill_docx  # noqa: E402
    return base / fill_docx.filled_name(Path(e["original"]).stem)


def new_guide(body: dict) -> tuple[str, list[str]]:
    """Create guides/<course>-m<N>.md (+ source if pasted). Returns (stem, run-pipeline args)."""
    import base64
    course = str(body.get("course", ""))
    if course not in {c["name"] for c in course_list()}:
        raise ValueError("pick one of your courses")
    try:
        mod = int(body.get("module"))
    except (TypeError, ValueError):
        raise ValueError("module must be a number")
    if not 0 <= mod <= 99:
        raise ValueError("module must be 0-99")
    stem = f"{course}-m{mod}"
    gp = ROOT / "guides" / f"{stem}.md"
    questions = str(body.get("questions") or "").replace("\r\n", "\n").strip()
    docx_b64, docx_name = body.get("docx"), str(body.get("docx_name") or "")
    if docx_b64:
        if not re.fullmatch(r"[^\\/:*?\"<>|]{1,120}\.docx", docx_name):
            raise ValueError("upload a .docx file")
        data = base64.b64decode(docx_b64, validate=True)
        orig = ROOT / "inbox" / "originals" / docx_name
        orig.parent.mkdir(parents=True, exist_ok=True)
        orig.write_bytes(data)
        sys.path.insert(0, str(ROOT))
        import ingest  # noqa: E402
        md, nq, _ = ingest.guide_markdown(orig, f"Study Guide - {course} Module {mod}")
        idx = ingest.load_index()
        idx[stem] = {"original": str(orig.relative_to(ROOT)), "course": course, "module": str(mod),
                     "ingested_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
        ingest.INDEX.write_text(json.dumps(idx, indent=2), encoding="utf-8")
        questions = md
    if questions:
        if not any(l.strip().endswith("?") for l in questions.splitlines()):
            raise ValueError("no questions found - each question must end with a question mark")
        if gp.exists():
            bak = ROOT / "backups" / "dashboard"
            bak.mkdir(parents=True, exist_ok=True)
            shutil.copy2(gp, bak / f"guide-{stem}-{dt.datetime.now():%Y%m%d-%H%M%S}.md")
        if not questions.lstrip().startswith("#"):
            questions = f"# Study Guide - {course} Module {mod}\n\n" + questions
        gp.parent.mkdir(exist_ok=True)
        gp.write_text(questions + "\n", encoding="utf-8")
    args = ["-Guide", stem, "-Redo"]  # no questions given: the pipeline downloads the study guide from Canvas
    source = str(body.get("source") or "").strip()
    if source and not gp.exists():
        raise ValueError("with pasted material, also give the questions (paste them or upload the .docx)")
    if source:
        if len(source) < 300:
            raise ValueError("the pasted course material is too short")
        sp = ROOT / "sources" / f"{stem}.md"
        sp.parent.mkdir(exist_ok=True)
        sp.write_text(source.replace("\r\n", "\n") + "\n", encoding="utf-8")
        args.append("-SkipSource")
    elif body.get("refresh_source"):
        args.append("-RefreshSource")
    return stem, args


def _read_grade(stem: str) -> dict | None:
    p = ROOT / "out" / f"{stem}-grade.json"
    try:
        g = json.loads(p.read_text(encoding="utf-8-sig"))
        return {"score": g.get("score"), "parts": g.get("parts"), "issues": (g.get("issues") or [])[:15],
                "file": g.get("graded_file")}
    except Exception:
        return None


def run_history(limit: int = 40) -> list[dict]:
    p = ROOT / "out" / "history" / "runs.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines()[-limit:]:
        try:
            rows.append(json.loads(line.lstrip("﻿")))
        except Exception:
            pass
    return rows[::-1]


FILE_KINDS = {
    "guide": lambda s: ROOT / "guides" / f"{s}.md",
    "source": lambda s: ROOT / "sources" / f"{s}.md",
    "draft": lambda s: ROOT / "out" / f"{s}-draft.md",
    "audit": lambda s: ROOT / "out" / f"{s}-audit.json",
}
EDITABLE = {"guide", "source"}


def resolve_file(kind: str, stem: str) -> Path:
    if kind not in FILE_KINDS or not NAME_RE.match(stem or "") or ".." in stem:
        raise ValueError("bad file reference")
    return FILE_KINDS[kind](stem)


def list_logs() -> list[dict]:
    rows = []
    for d in (ROOT / "logs" / "run", JOB_LOG_DIR):
        if d.exists():
            for p in d.glob("*.log"):
                rows.append({"dir": d.name, "name": p.name, **file_info(p)})
    return sorted(rows, key=lambda r: r["modified"], reverse=True)[:60]


def read_tail(p: Path, offset: int, max_bytes: int = 200_000) -> tuple[str, int]:
    size = p.stat().st_size
    if offset < 0 or offset > size:
        offset = max(0, size - max_bytes)
    with open(p, "rb") as f:
        f.seek(offset)
        data = f.read(max_bytes)
    return data.decode("utf-8", errors="replace"), offset + len(data)


# ---------------------------------------------------------------- http ------
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}


class Handler(BaseHTTPRequestHandler):
    server_version = "study-dash"
    sys_version = ""
    cfg: dict = {}
    secret: str = ""

    # -- plumbing --
    def log_message(self, fmt, *args):
        sys.stderr.write(f"[{dt.datetime.now():%H:%M:%S}] {self.headers.get('X-Ts-Client-Ip', '-')} {fmt % args}\n")

    def send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, obj, code: int = 200):
        self.send(code, json.dumps(obj, default=str).encode())

    def error(self, code: int, msg: str):
        self.json({"error": msg}, code)

    def body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > self.cfg["max_upload_bytes"]:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def authorize(self, mutating: bool) -> str | None:
        """Returns the caller's login, or sends an error and returns None."""
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            self.error(403, "direct access refused")
            return None
        got = self.headers.get("X-Dashboard-Proxy-Secret", "")
        if not hmac.compare_digest(got.encode(), self.secret.encode()):
            self.error(403, "use the Tailscale URL (via Caddy)")
            return None
        login = whois_login(self.headers.get("X-Ts-Client-Ip", ""))
        if not login or login.lower() not in [x.lower() for x in self.cfg["allowed_logins"]]:
            self.error(403, "this tailnet identity is not allowed")
            return None
        if mutating:
            if self.headers.get("X-Requested-With") != "dashboard":
                self.error(403, "missing CSRF header")
                return None
            origin = self.headers.get("Origin")
            host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host")
            if origin and urlparse(origin).netloc != host:
                self.error(403, "cross-origin request refused")
                return None
        return login

    # -- verbs --
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        login = self.authorize(mutating=False)
        if not login:
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                return self.static("index.html")
            if u.path.startswith("/static/"):
                return self.static(u.path[len("/static/"):])
            if u.path == "/api/whoami":
                return self.json({"login": login})
            if u.path == "/api/authz":  # Caddy forward_auth for the OmniRoute UI site
                return self.json({"ok": True})
            if u.path == "/api/omniroute":
                return self.json(omniroute_status())
            if u.path == "/api/cline":
                return self.json(cline_status())
            if u.path == "/api/status":
                cur = JOBS.current()
                return self.json({"omniroute": omniroute_status(), "tailscale": tailscale_status(),
                                  "job": cur.to_dict() if cur else None,
                                  "time": dt.datetime.now().isoformat(timespec="seconds")})
            if u.path == "/api/guides":
                return self.json({"guides": guides()})
            if u.path == "/api/courses":
                return self.json({"courses": course_list(), "watch_downloads": bool(pipeline_cfg().get("watch_downloads"))})
            if u.path == "/api/canvas/courses":
                return self.json({"courses": canvas_courses()})
            if u.path == "/api/canvas/modules":
                return self.json({"modules": canvas_modules(q.get("course", ""))})
            if u.path == "/api/style":
                return self.json(style_summary())
            if u.path == "/api/agent":
                lock = ROOT / "out" / ".agent.lock"
                rep = ROOT / "out" / "last-agent-report.txt"
                running = False
                if lock.exists():
                    try:
                        pid = int(lock.read_text().split()[0])
                        running = str(pid) in run(["tasklist", "/FI", f"PID eq {pid}", "/NH"]).stdout
                    except Exception:
                        running = False
                return self.json({"running": running, "runner": pipeline_cfg().get("inbox_runner", "script"),
                                  "watch": bool(pipeline_cfg().get("watch_downloads")),
                                  "report": rep.read_text(encoding="utf-8-sig", errors="replace")[-6000:] if rep.exists() else "",
                                  "report_time": file_info(rep)["modified"] if rep.exists() else None})
            if u.path == "/api/filled":
                stem = q.get("stem", "")
                if not NAME_RE.match(stem):
                    return self.error(400, "bad guide name")
                fp = filled_path(stem)
                if not fp or not fp.exists():
                    return self.error(404, "no filled copy yet")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                self.send_header("Content-Disposition", f'attachment; filename="{stem}-filled.docx"')
                data = fp.read_bytes()
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/api/history":
                return self.json({"runs": run_history()})
            if u.path == "/api/jobs":
                return self.json({"jobs": [j.to_dict() for j in sorted(JOBS.jobs.values(), key=lambda j: j.id, reverse=True)]})
            m = re.fullmatch(r"/api/jobs/([0-9-]+)/log", u.path)
            if m:
                job = JOBS.jobs.get(m.group(1))
                if not job:
                    return self.error(404, "no such job")
                text, nxt = read_tail(job.log_path, int(q.get("offset", 0)))
                return self.json({"text": text, "next": nxt, "job": job.to_dict()})
            if u.path == "/api/file":
                p = resolve_file(q.get("kind", ""), q.get("stem", ""))
                if not p.exists():
                    return self.json({"exists": False, "text": ""})
                return self.json({"exists": True, "text": p.read_text(encoding="utf-8-sig", errors="replace"),
                                  **file_info(p)})
            if u.path == "/api/logs":
                return self.json({"logs": list_logs()})
            if u.path == "/api/log":
                d = {"run": ROOT / "logs" / "run", "dashboard": JOB_LOG_DIR}.get(q.get("dir", ""))
                name = q.get("name", "")
                if not d or not NAME_RE.match(name) or not name.endswith(".log"):
                    return self.error(400, "bad log reference")
                p = d / name
                if not p.exists():
                    return self.error(404, "not found")
                text, nxt = read_tail(p, -1)
                return self.json({"text": text})
            return self.error(404, "not found")
        except ValueError as e:
            return self.error(400, str(e))
        except Exception as e:  # never leak tracebacks to the client
            self.log_message("ERROR %s", repr(e))
            return self.error(500, "internal error")

    def do_POST(self):
        login = self.authorize(mutating=True)
        if not login:
            return
        u = urlparse(self.path)
        try:
            body = self.body_json()
            if u.path == "/api/run":
                return self.start_run(body, login)
            m = re.fullmatch(r"/api/jobs/([0-9-]+)/cancel", u.path)
            if m:
                job = JOBS.jobs.get(m.group(1))
                if not job:
                    return self.error(404, "no such job")
                job.cancel()
                return self.json({"ok": True})
            if u.path == "/api/omniroute/test":
                model = str(body.get("model", ""))
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,120}", model):
                    raise ValueError("bad model id")
                return self.json(omniroute_test(model))
            if u.path == "/api/cline/model":
                r = set_cline_model(str(body.get("model", "")))
                self.log_message("CLINE MODEL %s -> %s by %s", r["old"], r["new"], login)
                return self.json(r)
            if u.path == "/api/courses":
                r = add_course(body)
                self.log_message("COURSE ADD %s=%s by %s", r["name"], r["id"], login)
                return self.json(r)
            if u.path == "/api/guides/new":
                stem, args = new_guide(body)
                job = JOBS.start(f"new study guide: {stem}", ps_cmd("run-pipeline.ps1", *args))
                self.log_message("NEW GUIDE %s by %s", stem, login)
                return self.json({"stem": stem, "job": job.to_dict()})
            if u.path == "/api/style":
                text = str(body.get("text", ""))
                if not 100 <= len(text) <= 500_000:
                    raise ValueError("paste at least a few paragraphs of your own writing")
                r = py_run("style.py", "build", "--stdin", stdin=text)
                self.log_message("STYLE rebuilt by %s (%d chars, exit %d)", login, len(text), r.returncode)
                if r.returncode:
                    raise ValueError(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "could not learn a style")
                return self.json({"ok": True, "message": r.stdout.strip().splitlines()[-2] if r.stdout.strip() else "", **style_summary()})
            if u.path == "/api/canvas/check":
                return self.json(canvas_check())
            if u.path == "/api/omniroute/start":
                if omniroute_status().get("up"):
                    return self.json({"ok": True, "note": "already running"})
                exe = shutil.which("omniroute") or shutil.which("omniroute.cmd")
                if not exe:
                    return self.error(500, "omniroute not on PATH")
                subprocess.Popen(["cmd", "/c", exe, "--no-open"], cwd=ROOT, creationflags=CREATE_NO_WINDOW | 0x00000008,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self.json({"ok": True, "note": "starting"})
            return self.error(404, "not found")
        except RuntimeError as e:
            return self.error(409, str(e))
        except (ValueError, json.JSONDecodeError) as e:
            return self.error(400, str(e))
        except Exception as e:
            self.log_message("ERROR %s", repr(e))
            return self.error(500, "internal error")

    def do_PUT(self):
        login = self.authorize(mutating=True)
        if not login:
            return
        u = urlparse(self.path)
        try:
            if u.path != "/api/file":
                return self.error(404, "not found")
            body = self.body_json()
            kind, stem, text = body.get("kind", ""), body.get("stem", ""), body.get("text")
            if kind not in EDITABLE or not isinstance(text, str):
                return self.error(400, "only guide and source files can be edited")
            p = resolve_file(kind, stem)
            if p.exists():
                bak = ROOT / "backups" / "dashboard"
                bak.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, bak / f"{kind}-{stem}-{dt.datetime.now():%Y%m%d-%H%M%S}.md")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text.replace("\r\n", "\n"), encoding="utf-8")
            self.log_message("SAVE %s/%s by %s (%d bytes)", kind, stem, login, len(text))
            return self.json({"ok": True, **file_info(p)})
        except ValueError as e:
            return self.error(400, str(e))
        except Exception as e:
            self.log_message("ERROR %s", repr(e))
            return self.error(500, "internal error")

    # -- helpers --
    def static(self, rel: str):
        p = (STATIC / rel).resolve()
        if STATIC not in p.parents or not p.is_file() or p.suffix not in STATIC_TYPES:
            return self.error(404, "not found")
        self.send(200, p.read_bytes(), STATIC_TYPES[p.suffix])

    def start_run(self, body: dict, login: str):
        mode = body.get("mode", "write")
        guide = body.get("guide", "")
        if guide and not NAME_RE.match(guide):
            raise ValueError("bad guide name")
        if guide and not (ROOT / "guides" / f"{guide}.md").exists():
            raise ValueError("no such guide")
        if mode == "write":
            args = ["-Guide", f"{guide}.md"] if guide else []
            job = JOBS.start(f"writer+auditor: {guide or 'all guides'}", ps_cmd("run-all.ps1", *args))
        elif mode == "pipeline":
            args = ["-Guide", guide, "-Redo"] if guide else ["-All"]
            stages = body.get("stages") or {}
            if not stages.get("cookie", True): args.append("-SkipCookie")
            if not stages.get("source", True): args.append("-SkipSource")
            if stages.get("refresh_source"): args.append("-RefreshSource")
            if not stages.get("write", True): args.append("-SkipWrite")
            if stages.get("doc"): args.append("-GoogleDoc")
            job = JOBS.start(f"pipeline: {guide or 'all'}", ps_cmd("run-pipeline.ps1", *args))
        elif mode == "inbox":
            job = JOBS.start("Downloads inbox (Cline)" if pipeline_cfg().get("inbox_runner") == "cline" else "Downloads inbox",
                             ps_cmd("inbox-agent.ps1"))
        elif mode == "cookie":
            py = shutil.which("python") or sys.executable
            job = JOBS.start("refresh Canvas cookie (Playwright, no LLM)", [py, "-u", str(ROOT / "refresh_cookie_pw.py")])
        elif mode == "cline":
            prompt = str(body.get("prompt", "")).strip()
            if not 3 <= len(prompt) <= 6000:
                raise ValueError("prompt must be 3-6000 characters")
            if not CLINE_JS.exists():
                raise ValueError("Cline CLI not installed")
            args = ["--auto-approve", "true", "--cwd", str(ROOT)]
            if body.get("plan"):
                args = ["--plan", "--cwd", str(ROOT)]
            job = JOBS.start(f"cline{' (plan)' if body.get('plan') else ''}: {prompt[:60]}",
                             cline_js_cmd(*args, CLINE_GUARD + prompt))
            _cache.pop("cline_sessions", None)
        else:
            raise ValueError("unknown mode")
        self.log_message("RUN %s by %s", job.label, login)
        return self.json({"job": job.to_dict()})


def main():
    cfg = load_config()
    if not cfg["allowed_logins"]:
        sys.exit("No allowed_logins and could not read the Tailscale owner - set dashboard/config.json")
    if cfg["bind"] not in ("127.0.0.1", "::1"):
        sys.exit("Refusing to bind anything but loopback; Caddy is the only front door.")
    Handler.cfg = cfg
    Handler.secret = load_secret()
    httpd = ThreadingHTTPServer((cfg["bind"], cfg["port"]), Handler)
    httpd.daemon_threads = True
    print(f"dashboard on http://{cfg['bind']}:{cfg['port']} (allowed: {', '.join(cfg['allowed_logins'])})", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
