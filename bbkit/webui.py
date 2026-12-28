from __future__ import annotations

import json
import shlex
import sys
import threading
import time
import webbrowser
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, ai, brain, catalog, doctor, installer, models, recon, report, scope as scope_mod, util
from .platform import detect

CONSOLE_ALLOWED = {"doctor", "list", "install", "update", "scope", "recon", "ai", "hunt", "report", "run", "env", "ai-check", "models"}


class JobManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.current = None
        self.history = []

    def start(self, title: str, fn) -> dict:
        with self.lock:
            if self.current and self.current["status"] == "running":
                raise RuntimeError("another job is already running — wait for it to finish")
            job = {
                "id": int(time.time() * 1000), "title": title, "status": "running",
                "lines": [], "result": None, "error": "", "started_at": util.utc_now(), "finished_at": None,
            }
            self.current = job

        def runner():
            def log(msg=""):
                text = str(msg)
                with self.lock:
                    for line in text.splitlines() or [""]:
                        job["lines"].append(line)
                    if len(job["lines"]) > 4000:
                        job["lines"] = job["lines"][-3000:]

            try:
                result = fn(log)
                with self.lock:
                    job["result"] = result
                    job["status"] = "done"
            except SystemExit as exc:
                with self.lock:
                    job["result"] = {"exit": exc.code}
                    job["status"] = "done" if not exc.code else "failed"
                    if exc.code:
                        job["error"] = f"command exited with status {exc.code}"
            except Exception as exc:  # noqa: BLE001 - surfaced to the UI
                with self.lock:
                    job["error"] = f"{type(exc).__name__}: {exc}"
                    job["status"] = "failed"
            finally:
                with self.lock:
                    job["finished_at"] = util.utc_now()
                    self.history.insert(0, {
                        "id": job["id"], "title": job["title"], "status": job["status"],
                        "finished_at": job["finished_at"], "error": job["error"],
                    })
                    del self.history[10:]

        threading.Thread(target=runner, daemon=True, name="bbkit-job").start()
        return job

    def snapshot(self, since: int = 0) -> dict:
        with self.lock:
            if not self.current:
                return {"status": "idle", "title": "", "lines": [], "total": 0, "history": list(self.history)}
            job = dict(self.current)
            total = len(job["lines"])
            job["lines"] = job["lines"][max(0, since):]
            job["total"] = total
            job["history"] = list(self.history)
            return job


class AppContext:
    def __init__(self):
        self.jobs = JobManager()
        self.last_run = {"dir": None}


class LogWriter:
    def __init__(self, log):
        self.log = log
        self.buf = ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.log(line)
        return len(text)

    def flush(self):
        if self.buf.strip():
            self.log(self.buf.rstrip())
        self.buf = ""

    def isatty(self):
        return False


def build_state(ctx: AppContext) -> dict:
    info = detect()
    missing = [t.name for t in catalog.TOOLS if not util.which_tool(t.name)]
    installed = len(catalog.TOOLS) - len(missing)
    scope = scope_mod.resolve_scope()
    server = models.LlamaServer().status()
    cfg = ai.load_config()
    return {
        "version": __version__,
        "platform": info.label,
        "os": info.os,
        "arch": info.arch,
        "home": str(util.bbkit_home()),
        "cwd": str(Path.cwd()),
        "tools": {"installed": installed, "total": len(catalog.TOOLS), "missing": missing, "categories": catalog.CATEGORIES},
        "scope": {
            "path": str(scope_mod.default_scope_path()),
            "exists": scope is not None,
            "entries": scope.entries if scope else [],
            "invalid": scope.invalid if scope else [],
        },
        "ai": {
            "server": server,
            "server_running": server["running"],
            "env_base_url": cfg.resolved_base(),
            "env_model": cfg.model or "(first model on server)",
            "models": models.list_models(),
            "runtime_binary": models.find_server(),
            "can_run_local": models.asset_pattern_for(info) is not None,
            "default_model": "qwen2.5-coder-1.5b",
            "port": models.DEFAULT_PORT,
        },
        "last_run": ctx.last_run["dir"],
        "jobs": ctx.jobs.snapshot(0)["history"],
    }


# --------------------------------------------------------------------------- #
# API actions
# --------------------------------------------------------------------------- #

def _progress_logger(log):
    state = {"pct": -1}

    def progress(done, total):
        if total:
            pct = int(done * 100 / total)
            if pct >= state["pct"] + 5 or (done >= total and state["pct"] < 100):
                state["pct"] = pct
                log(f"  {done / 1_000_000:.1f}/{total / 1_000_000:.1f} MB ({pct}%)")
        elif done:
            log(f"  {done / 1_000_000:.1f} MB")

    return progress


def _ai_overrides(body: dict):
    """Prefer a running managed llama-server, else environment config."""
    server_cfg = models.LlamaServer().ai_config()
    if server_cfg is not None and not body.get("base_url"):
        return server_cfg.model, server_cfg.base_url
    return body.get("model") or None, body.get("base_url") or None


def act_doctor(ctx, body, log):
    data = doctor.collect()
    log(doctor.render(data))
    return {"ok": True}


def act_install(ctx, body, log):
    info = detect()
    caps = installer.capabilities(info)
    selected = []
    if body.get("all"):
        selected = list(catalog.TOOLS)
    category = body.get("category")
    if category:
        if category not in catalog.CATEGORIES:
            raise ValueError(f"unknown category {category!r}")
        selected += catalog.by_category(category)
    for name in body.get("tools") or []:
        tool = catalog.get(str(name))
        if not tool:
            raise ValueError(f"unknown tool {name!r} (see bb list)")
        selected.append(tool)
    seen = set()
    selected = [t for t in selected if not (t.name in seen or seen.add(t.name))]
    if not selected:
        raise ValueError("nothing selected — pass tools, category, or all")
    dry = bool(body.get("dry_run"))
    log(f"platform: {info.label} · selected: {len(selected)} · dry_run={dry}")
    failures = 0
    installed = 0
    for tool in selected:
        plan = installer.plan_for(tool, info, caps)
        if plan.action == "skip":
            log(f"{'ok' if plan.kind == 'installed' else 'skip'} {tool.name}: {plan.detail}")
            continue
        log(f"install {tool.name} — {plan.detail}")
        result = installer.execute_plan(plan, info, dry_run=dry, log=lambda line: log("   " + line))
        if result["status"] == "failed":
            failures += 1
            log(f"   failed: {result['error']}")
        elif result["status"] == "installed":
            installed += 1
            log(f"   installed: {result['detail']}")
    suffix = " (dry-run — nothing changed)" if dry else ""
    log(f"done: {installed} installed, {failures} failed{suffix}")
    return {"installed": installed, "failures": failures, "dry_run": dry}


def _default_out(target: str) -> str:
    return str(Path.cwd() / "bbkit-runs" / f"{target}-{util.timestamp_slug()}")


def act_recon(ctx, body, log):
    target = str(body.get("target") or "").strip()
    if not scope_mod.is_valid_target(target):
        raise ValueError(f"invalid target {target!r}")
    out = str(body.get("out") or "").strip() or _default_out(target)
    rc = recon.run_recon(
        target,
        out_dir=out,
        stages_spec=str(body.get("stages") or ""),
        with_nuclei=bool(body.get("with_nuclei")),
        deep=bool(body.get("deep")),
        timeout=int(body.get("timeout") or 900),
        dry_run=bool(body.get("dry_run")),
        scope_file=(str(body.get("scope") or "").strip() or None),
        force=bool(body.get("force")),
        quiet=False,
        echo=log,
    )
    if rc == 0 and not body.get("dry_run"):
        ctx.last_run["dir"] = out
    return {"rc": rc, "out": out, "dry_run": bool(body.get("dry_run"))}


def act_hunt(ctx, body, log):
    target = str(body.get("target") or "").strip()
    if not scope_mod.is_valid_target(target):
        raise ValueError(f"invalid target {target!r}")
    out = str(body.get("out") or "").strip() or _default_out(target)
    rc = recon.run_recon(
        target,
        out_dir=out,
        stages_spec=str(body.get("stages") or ""),
        with_nuclei=bool(body.get("with_nuclei")),
        deep=bool(body.get("deep")),
        timeout=int(body.get("timeout") or 900),
        dry_run=bool(body.get("dry_run")),
        scope_file=(str(body.get("scope") or "").strip() or None),
        force=bool(body.get("force")),
        quiet=False,
        echo=log,
    )
    if rc != 0 or body.get("dry_run"):
        return {"rc": rc, "out": out, "dry_run": bool(body.get("dry_run"))}
    ctx.last_run["dir"] = out
    log("")
    log("--- AI analyst ---")
    model, base_url = _ai_overrides(body)
    result = brain.analyze_run(
        out,
        offline=bool(body.get("offline")),
        max_steps=int(body.get("max_steps") or 6),
        model=model,
        base_url=base_url,
        allow_actions=not body.get("no_actions"),
        echo=log,
    )
    return {"rc": rc, "out": out, "engine": result["engine"], "feedback_path": result["feedback_path"], "text": result["text"]}


def act_ai(ctx, body, log):
    run_dir = str(body.get("run_dir") or "").strip() or (ctx.last_run["dir"] or "")
    if not run_dir:
        raise ValueError("run_dir is required (run recon first or paste a run directory)")
    model, base_url = _ai_overrides(body)
    result = brain.analyze_run(
        run_dir,
        offline=bool(body.get("offline")),
        max_steps=int(body.get("max_steps") or 6),
        model=model,
        base_url=base_url,
        allow_actions=not body.get("no_actions"),
        echo=log,
    )
    return {"engine": result["engine"], "feedback_path": result["feedback_path"], "text": result["text"], "out": run_dir}


def act_console(ctx, body, log):
    command = str(body.get("command") or "").strip()
    if not command:
        raise ValueError("empty command")
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        raise ValueError(f"cannot parse command: {exc}") from exc
    if argv and argv[0] == "bb":
        argv = argv[1:]
    if not argv or argv[0] not in CONSOLE_ALLOWED:
        raise ValueError(f"allowed commands: {', '.join(sorted(CONSOLE_ALLOWED))}")
    log("$ bb " + " ".join(argv))
    writer = LogWriter(log)
    with redirect_stdout(writer):
        rc = __import__("bbkit.cli", fromlist=["main"]).main(argv)
    writer.flush()
    return {"exit": rc}


def act_scope_write(ctx, body, log):
    content = str(body.get("content") or "")
    path = scope_mod.default_scope_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    loaded = scope_mod.load_scope(path)
    log(f"saved {path}: {len(loaded.entries)} valid entries, {len(loaded.invalid)} invalid")
    return {"path": str(path), "entries": loaded.entries, "invalid": loaded.invalid}


def act_model_download(ctx, body, log):
    model_id = str(body.get("model_id") or "qwen2.5-coder-1.5b")
    log(f"model: {model_id}")
    result = models.download_model(model_id, progress=_progress_logger(log))
    log("model ready: " + result["path"])
    return result


def act_runtime_download(ctx, body, log):
    log("resolving llama.cpp runtime for this platform...")
    result = models.download_runtime(detect(), progress=_progress_logger(log), force=bool(body.get("force")))
    log("runtime ready: " + result["server"])
    return result


def act_model_start(ctx, body, log):
    server = models.LlamaServer(port=int(body.get("port") or models.DEFAULT_PORT))
    log(f"starting llama-server on port {server.port} (downloads runtime/model if missing)...")
    result = server.start(
        model_id=str(body.get("model_id") or "qwen2.5-coder-1.5b"),
        port=server.port,
        ctx=int(body.get("ctx") or models.DEFAULT_CTX),
        progress=_progress_logger(log),
    )
    log(f"server ready: {result['url']} model={models.SERVER_ALIAS} pid={result['pid']}")
    return result


def act_model_stop(ctx, body, log):
    result = models.LlamaServer().stop()
    log("server stopped" if result["stopped"] else "server was not running")
    return result


def act_feedback(ctx, query) -> dict:
    raw = (query.get("dir") or [""])[0]
    if not raw:
        return {"feedback": "", "summary": "", "files": []}
    run_dir = Path(raw).expanduser().resolve()
    if not (run_dir / "meta.json").is_file():
        return {"error": f"{run_dir} is not a bbkit run directory"}
    feedback = ""
    summary = ""
    try:
        if (run_dir / "AI-FEEDBACK.md").is_file():
            feedback = (run_dir / "AI-FEEDBACK.md").read_text(encoding="utf-8", errors="replace")
        if (run_dir / "summary.md").is_file():
            summary = (run_dir / "summary.md").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"error": str(exc)}
    return {"dir": str(run_dir), "feedback": feedback, "summary": summary}


# --------------------------------------------------------------------------- #
# HTTP server
# --------------------------------------------------------------------------- #

def build_handler(ctx: AppContext):
    class Handler(BaseHTTPRequestHandler):
        server_version = "bbkit"

        def log_message(self, *args):
            pass

        def _send(self, code: int, body, ctype: str = "application/json") -> None:
            if isinstance(body, (dict, list)):
                data = json.dumps(body).encode("utf-8")
                ctype = "application/json"
            elif isinstance(body, str):
                data = body.encode("utf-8")
            else:
                data = body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(data)
            except BrokenPipeError:
                pass

        def _start(self, title: str, fn) -> None:
            try:
                job = ctx.jobs.start(title, fn)
            except RuntimeError as exc:
                self._send(409, {"ok": False, "error": str(exc)})
                return
            self._send(200, {"ok": True, "job": job["id"], "title": title})

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            try:
                if path in ("/", "/index.html"):
                    self._send(200, HTML, "text/html; charset=utf-8")
                elif path == "/api/state":
                    self._send(200, build_state(ctx))
                elif path == "/api/job":
                    try:
                        since = int((query.get("since") or ["0"])[0] or 0)
                    except ValueError:
                        since = 0
                    self._send(200, ctx.jobs.snapshot(since))
                elif path == "/api/feedback":
                    self._send(200, act_feedback(ctx, query))
                elif path == "/api/scope":
                    p = scope_mod.default_scope_path()
                    content = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
                    loaded = scope_mod.resolve_scope()
                    self._send(200, {
                        "path": str(p), "content": content,
                        "entries": loaded.entries if loaded else [], "invalid": loaded.invalid if loaded else [],
                    })
                else:
                    self._send(404, {"error": "not found"})
            except Exception as exc:  # noqa: BLE001
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(body, dict):
                    raise ValueError("JSON object expected")
            except (ValueError, UnicodeDecodeError) as exc:
                self._send(400, {"ok": False, "error": f"bad request body: {exc}"})
                return

            if path == "/api/scope":
                try:
                    self._send(200, act_scope_write(ctx, body, lambda *a: None))
                except Exception as exc:  # noqa: BLE001
                    self._send(400, {"ok": False, "error": str(exc)})
                return
            routes = {
                "/api/job/doctor": ("doctor", act_doctor),
                "/api/install": ("install tools", act_install),
                "/api/recon": ("recon " + str(body.get("target") or ""), act_recon),
                "/api/hunt": ("hunt " + str(body.get("target") or ""), act_hunt),
                "/api/ai": ("AI analyst", act_ai),
                "/api/console": ("console", act_console),
                "/api/models/download": ("download model", act_model_download),
                "/api/models/runtime": ("download llama.cpp runtime", act_runtime_download),
                "/api/models/start": ("start local model server", act_model_start),
                "/api/models/stop": ("stop local model server", act_model_stop),
            }
            route = routes.get(path)
            if not route:
                self._send(404, {"ok": False, "error": "not found"})
                return
            title, fn = route
            if path == "/api/models/start":
                title = "start local model server"
            if path == "/api/recon" and body.get("dry_run"):
                title = "recon dry-run"
            self._start(title.strip(), lambda log: fn(ctx, body, log))

    return Handler


def create_server(port: int = 8787, bind: str = "127.0.0.1"):
    ctx = AppContext()
    server = ThreadingHTTPServer((bind, int(port)), build_handler(ctx))
    server.daemon_threads = True
    server.ctx = ctx
    return server


def launch(port: int = 8787, bind: str = "127.0.0.1", open_browser: bool = True) -> int:
    server = create_server(port, bind)
    actual = server.server_address[1]
    url = f"http://127.0.0.1:{actual}/"
    print(f"bbkit app running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Thread(target=_open_later, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _open_later(url: str) -> None:
    time.sleep(0.4)
    try:
        webbrowser.open(url)
    except Exception:
        pass


HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>bbkit — local bug bounty console</title>
<style>
:root{--bg:#0b0f14;--panel:#121821;--panel2:#18212d;--line:#243141;--txt:#e6edf5;--mut:#8b9bb0;--acc:#4fd1c5;--ok:#57d38c;--warn:#f2c94c;--bad:#ff6b6b}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--txt)}
header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;padding:12px 18px;border-bottom:1px solid var(--line);background:#0e141c}
.brand{font-weight:700;font-size:18px;letter-spacing:.3px}
.brand .ver{color:var(--mut);font-weight:400;font-size:12px;margin-left:6px}
.pills{display:flex;gap:8px;flex-wrap:wrap}
.pill{background:var(--panel2);border:1px solid var(--line);border-radius:999px;padding:4px 11px;font-size:12px;color:var(--mut)}
.pill.ok{color:var(--ok)} .pill.bad{color:var(--bad)}
nav{display:flex;gap:4px;padding:10px 18px 0;flex-wrap:wrap}
nav button{background:transparent;border:1px solid transparent;border-bottom:none;color:var(--mut);padding:8px 14px;border-radius:8px 8px 0 0;cursor:pointer;font-size:13px}
nav button.active{background:var(--panel);border-color:var(--line);color:var(--txt)}
main{padding:16px 18px 8px}
.tab{display:none}.tab.active{display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}
.card h3{margin:0 0 8px;font-size:13px;text-transform:uppercase;letter-spacing:.8px;color:var(--mut)}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:8px 0}
label{font-size:12px;color:var(--mut)}
input[type=text],input[type=number],textarea,select{background:#0d131b;border:1px solid var(--line);border-radius:7px;color:var(--txt);padding:8px 10px;font:13px ui-monospace,SFMono-Regular,Menlo,monospace;width:100%}
textarea{min-height:120px;resize:vertical}
input[type=text]:focus,textarea:focus{outline:1px solid var(--acc);border-color:var(--acc)}
button.btn{background:var(--panel2);border:1px solid var(--line);color:var(--txt);border-radius:7px;padding:8px 13px;cursor:pointer;font-size:13px}
button.btn:hover{border-color:var(--acc);color:var(--acc)}
button.btn.primary{background:#134e4a;border-color:#1f8a82;color:#c7fff8}
button.btn.danger{border-color:#7a2b2b;color:#ffb3b3}
button.btn:disabled{opacity:.45;cursor:not-allowed}
.chk{display:flex;gap:6px;align-items:center;font-size:13px;color:var(--txt)}
.chk input{width:auto}
.model{display:flex;gap:10px;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid var(--line)}
.model:last-child{border-bottom:none}
.model .name{font-weight:600}
.model .meta{color:var(--mut);font-size:12px}
.tag{font-size:11px;padding:2px 7px;border-radius:999px;border:1px solid var(--line);color:var(--mut)}
.tag.ok{color:var(--ok);border-color:#27593c}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}
pre.feedback{background:#0d131b;border:1px solid var(--line);border-radius:8px;padding:12px;white-space:pre-wrap;max-height:340px;overflow:auto;font:12.5px/1.5 ui-monospace,Menlo,monospace}
footer.logbar{position:sticky;bottom:0;background:#0d131b;border-top:1px solid var(--line);padding:8px 18px 10px}
.loghead{display:flex;justify-content:space-between;font-size:12px;color:var(--mut);margin-bottom:4px}
#job-status.running{color:var(--warn)} #job-status.done{color:var(--ok)} #job-status.failed{color:var(--bad)}
pre#log{margin:0;max-height:200px;overflow:auto;font:12px/1.45 ui-monospace,Menlo,monospace;white-space:pre-wrap;color:#c9d6e5}
.muted{color:var(--mut);font-size:12px}
ul.clean{margin:6px 0 0;padding-left:18px;font-size:13px}
.kv{display:grid;grid-template-columns:120px 1fr;gap:4px 10px;font-size:13px}
.kv div:nth-child(odd){color:var(--mut)}
</style></head>
<body>
<header>
  <div class="brand">bbkit<span class="ver" id="ver"></span></div>
  <div class="pills">
    <span class="pill" id="pill-platform">…</span>
    <span class="pill" id="pill-tools">…</span>
    <span class="pill" id="pill-ai">…</span>
  </div>
</header>
<nav id="tabs">
  <button data-tab="dash" class="active">Dashboard</button>
  <button data-tab="recon">Recon</button>
  <button data-tab="ai">AI &amp; Models</button>
  <button data-tab="console">Console</button>
</nav>
<main>
  <section id="tab-dash" class="tab active">
    <div class="grid">
      <div class="card">
        <h3>Environment</h3>
        <div class="kv" id="dash-env"></div>
        <div class="row" style="margin-top:12px">
          <button class="btn" onclick="runJob('/api/job/doctor',{},'doctor')">Run doctor</button>
          <button class="btn" onclick="runJob('/api/install',{all:true},'install all tools')">Install all tools</button>
          <button class="btn" onclick="runJob('/api/install',{all:true,dry_run:true},'install dry-run')">Dry-run install</button>
        </div>
      </div>
      <div class="card">
        <h3>Scope</h3>
        <div class="muted" id="scope-path"></div>
        <textarea id="scope-text" spellcheck="false" placeholder="*.example.com&#10;example.com"></textarea>
        <div class="row">
          <button class="btn primary" onclick="saveScope()">Save scope</button>
          <span class="muted" id="scope-info"></span>
        </div>
      </div>
      <div class="card">
        <h3>Quick actions</h3>
        <div class="row">
          <button class="btn primary" onclick="startHunt()">Hunt (recon + AI)</button>
          <button class="btn" onclick="runJob('/api/ai',{run_dir:lastRun,offline:true},'offline AI analysis')" id="btn-dash-ai">Analyze last run</button>
        </div>
        <div class="muted">Last run: <span class="mono" id="last-run">none</span></div>
        <div class="muted" style="margin-top:6px">Tip: define scope before hunting. The AI analyst only touches in-scope hosts.</div>
        <div class="row" style="margin-top:10px">
          <button class="btn" onclick="showFeedback(lastRun)">View feedback</button>
          <button class="btn" onclick="showSummary(lastRun)">View summary</button>
        </div>
      </div>
    </div>
  </section>

  <section id="tab-recon" class="tab">
    <div class="grid">
      <div class="card">
        <h3>Target</h3>
        <label>Domain or IP (must be in scope)</label>
        <input type="text" id="target" placeholder="example.com" spellcheck="false">
        <div class="row">
          <label class="chk"><input type="checkbox" id="st-subs" checked>subs</label>
          <label class="chk"><input type="checkbox" id="st-http" checked>http</label>
          <label class="chk"><input type="checkbox" id="st-urls" checked>urls</label>
          <label class="chk"><input type="checkbox" id="st-nuclei">nuclei</label>
        </div>
        <div class="row">
          <label class="chk"><input type="checkbox" id="deep">deep (-all)</label>
          <label class="chk"><input type="checkbox" id="dry-run">dry-run</label>
          <label class="chk"><input type="checkbox" id="force">force (ignore scope)</label>
        </div>
        <label>Scope file (optional — default ~/.bbkit/scope.txt)</label>
        <input type="text" id="scope-file" placeholder="" spellcheck="false">
        <label>Output dir (optional)</label>
        <input type="text" id="out-dir" placeholder="auto: ./bbkit-runs/<target>-<timestamp>" spellcheck="false">
        <div class="row" style="margin-top:10px">
          <button class="btn" onclick="startRecon(false)">Run recon</button>
          <button class="btn primary" onclick="startRecon(true)">Run recon + AI (hunt)</button>
        </div>
        <div class="row">
          <label class="chk"><input type="checkbox" id="hunt-offline">offline AI (no LLM)</label>
          <label class="chk"><input type="checkbox" id="hunt-noactions">AI cannot run tools</label>
        </div>
      </div>
      <div class="card">
        <h3>Feedback</h3>
        <pre class="feedback" id="recon-feedback">Run a hunt to see the AI analyst feedback here.</pre>
      </div>
    </div>
  </section>

  <section id="tab-ai" class="tab">
    <div class="grid">
      <div class="card">
        <h3>Local AI model</h3>
        <div class="muted" id="server-info">no local server running — using env endpoint <span class="mono" id="env-endpoint"></span></div>
        <div class="row">
          <button class="btn" onclick="runJob('/api/models/runtime',{},'download llama.cpp runtime')">1. Download llama.cpp runtime</button>
          <button class="btn primary" onclick="startServer()">2. Start local server</button>
          <button class="btn danger" onclick="runJob('/api/models/stop',{},'stop local server')">Stop server</button>
        </div>
        <div class="muted" id="runtime-info"></div>
        <div id="models"></div>
      </div>
      <div class="card">
        <h3>Analyze a run</h3>
        <label>Run directory (contains meta.json)</label>
        <input type="text" id="run-dir" placeholder="/path/to/bbkit-runs/example-..." spellcheck="false">
        <div class="row">
          <label class="chk"><input type="checkbox" id="ai-offline">offline analyzer (no LLM)</label>
          <label class="chk"><input type="checkbox" id="ai-noactions">AI cannot run tools</label>
        </div>
        <div class="row">
          <label>max tool actions</label>
          <input type="number" id="ai-steps" value="6" min="0" max="20" style="width:80px">
          <button class="btn primary" onclick="startAnalyze()">Analyze</button>
          <button class="btn" onclick="showFeedback(document.getElementById('run-dir').value)">Show saved</button>
        </div>
        <pre class="feedback" id="ai-feedback">No feedback yet.</pre>
      </div>
    </div>
  </section>

  <section id="tab-console" class="tab">
    <div class="card">
      <h3>bb command console</h3>
      <div class="muted">Examples: doctor · list --missing · install subfinder httpx · scope check api.example.com · recon example.com --dry-run · ai &lt;run-dir&gt; --offline · hunt example.com --offline</div>
      <div class="row">
        <input type="text" id="console-cmd" placeholder="bb doctor" spellcheck="false" style="flex:1;min-width:240px">
        <button class="btn primary" onclick="runConsole()">Run</button>
      </div>
      <div class="row">
        <button class="btn" onclick="setCmd('doctor')">doctor</button>
        <button class="btn" onclick="setCmd('list --missing')">list --missing</button>
        <button class="btn" onclick="setCmd('install --all')">install --all</button>
        <button class="btn" onclick="setCmd('env')">env</button>
      </div>
    </div>
  </section>
</main>

<footer class="logbar">
  <div class="loghead"><span id="job-title">ready</span><span id="job-status"></span></div>
  <pre id="log"></pre>
</footer>

<script>
let state = null, lastRun = "", jobActive = false, linesSeen = 0, pollTimer = null;

const $ = (s) => document.querySelector(s);
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

function logLine(t) {
  const el = $('#log');
  el.textContent += (el.textContent ? "\n" : "") + t;
  el.scrollTop = el.scrollHeight;
}
function setStatus(text, cls) {
  $('#job-status').textContent = text || "";
  $('#job-status').className = cls || "";
}
function escapeHtml(s) { return s.replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c])); }

async function api(path, body) {
  const opt = body === undefined ? {method: "GET"} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const res = await fetch(path, opt);
  let data = {};
  try { data = await res.json(); } catch (e) { data = {error: "invalid response"}; }
  if (!res.ok || (data && data.error && res.status >= 400)) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function tab(name) {
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach(s => s.classList.toggle("active", s.id === "tab-" + name));
}
document.querySelectorAll("nav button").forEach(b => b.addEventListener("click", () => tab(b.dataset.tab)));

async function refresh() {
  state = await api("/api/state");
  lastRun = state.last_run || lastRun;
  render();
}

function render() {
  if (!state) return;
  $('#ver').textContent = "v" + state.version;
  $('#pill-platform').textContent = state.platform;
  $('#pill-tools').textContent = "tools " + state.tools.installed + "/" + state.tools.total;
  const aiPill = $('#pill-ai');
  if (state.ai.server_running) { aiPill.textContent = "AI local ✓ " + state.ai.server.model; aiPill.className = "pill ok"; }
  else { aiPill.textContent = "AI remote/local endpoint"; aiPill.className = "pill"; }

  $('#dash-env').innerHTML =
    "<div>platform</div><div>" + escapeHtml(state.platform) + "</div>" +
    "<div>home</div><div class=\"mono\">" + escapeHtml(state.home) + "</div>" +
    "<div>tools</div><div>" + state.tools.installed + "/" + state.tools.total + "</div>" +
    "<div>missing</div><div>" + escapeHtml((state.tools.missing || []).join(", ") || "none") + "</div>" +
    "<div>llama runtime</div><div>" + (state.ai.runtime_binary ? "installed" : "not downloaded") + "</div>" +
    "<div>AI endpoint</div><div class=\"mono\">" + escapeHtml(state.ai.server_running ? state.ai.server.url : state.ai.env_base_url) + "</div>";

  $('#scope-path').textContent = state.scope.path;
  $('#scope-info').textContent = state.scope.exists ? (state.scope.entries.length + " entries") : "no scope saved yet";
  if (document.activeElement !== $('#scope-text')) $('#scope-text').value = state.scope.entries.join("\n");
  $('#last-run').textContent = lastRun || "none";
  $('#btn-dash-ai').disabled = !lastRun;

  $('#env-endpoint').textContent = state.ai.env_base_url;
  $('#runtime-info').textContent = state.ai.runtime_binary ? ("runtime: " + state.ai.runtime_binary) : "runtime: not downloaded yet (click step 1)";
  const srv = state.ai.server;
  $('#server-info').innerHTML = srv.running
    ? ("local server running: <span class=\"mono\">" + escapeHtml(srv.url) + "</span> · model <span class=\"mono\">" + escapeHtml(srv.model) + "</span> · pid " + srv.pid)
    : ("no local server running — using env endpoint <span class=\"mono\">" + escapeHtml(state.ai.env_base_url) + "</span>");

  const modelsEl = $('#models');
  modelsEl.innerHTML = "";
  state.ai.models.forEach(m => {
    const row = document.createElement("div");
    row.className = "model";
    const left = document.createElement("div");
    left.innerHTML = "<div class=\"name\">" + escapeHtml(m.name) + (m.recommended ? " <span class=\"tag ok\">recommended</span>" : "") + "</div>" +
      "<div class=\"meta\">" + escapeHtml(m.id) + " · " + escapeHtml(m.quant) + " · " + escapeHtml(m.size_label) + " · RAM " + escapeHtml(m.ram) + "</div>";
    const right = document.createElement("div");
    const btn = document.createElement("button");
    btn.className = "btn";
    btn.textContent = m.downloaded ? "downloaded ✓" : "Download";
    btn.disabled = m.downloaded || jobActive;
    btn.onclick = () => runJob("/api/models/download", {model_id: m.id}, "download " + m.id);
    right.appendChild(btn);
    row.appendChild(left); row.appendChild(right);
    modelsEl.appendChild(row);
  });
  document.querySelectorAll("button").forEach(b => { if (b.dataset.job && jobActive) b.disabled = true; });
  const running = state.ai.server_running;
  document.querySelectorAll("button").forEach(b => { if (b.textContent === "Stop server") b.disabled = !running && !jobActive; });
  if (!$('#run-dir').value && lastRun) $('#run-dir').value = lastRun;
}

async function poll() {
  if (!jobActive) return;
  try {
    const j = await api("/api/job?since=" + linesSeen);
    if (j.lines && j.lines.length) { j.lines.forEach(logLine); linesSeen += j.lines.length; }
    if (j.status === "running") {
      setStatus("running…", "running");
      pollTimer = setTimeout(poll, 500);
    } else {
      jobActive = false;
      jobActive = false;
      $('#job-title').textContent = j.title || "";
      setStatus(j.status, j.status);
      if (j.status === "failed") logLine("ERROR: " + j.error);
      await refresh();
      onJobDone(j.result || {}, j);
    }
  } catch (e) {
    logLine("poll error: " + e.message);
    pollTimer = setTimeout(poll, 1500);
  }
}

function onJobDone(result, job) {
  if (result.out) {
    lastRun = result.out;
    $('#run-dir').value = result.out;
  }
  if (result.text) showFeedbackText(result.text);
  const title = (job && job.title) || "";
  if (title.startsWith("hunt") || title.startsWith("recon")) {
    $('#recon-feedback').textContent = result.text || "recon finished — no AI feedback in this run (use “Run recon + AI”).";
  }
}

async function runJob(path, body, title) {
  if (jobActive) { logLine("a job is already running — wait"); return; }
  try {
    logLine("▶ " + title);
    await api(path, body);
    jobActive = true; linesSeen = 0;
    $('#job-title').textContent = title;
    setStatus("running…", "running");
    refresh();
    clearTimeout(pollTimer); poll();
  } catch (e) {
    logLine("ERROR: " + e.message);
    setStatus("error", "failed");
  }
}

function collectReconBody(hunt) {
  const stages = [];
  if ($('#st-subs').checked) stages.push("subs");
  if ($('#st-http').checked) stages.push("http");
  if ($('#st-urls').checked) stages.push("urls");
  if ($('#st-nuclei').checked) stages.push("nuclei");
  const body = {
    target: $('#target').value.trim(),
    stages: stages.join(","),
    deep: $('#deep').checked,
    dry_run: $('#dry-run').checked,
    force: $('#force').checked,
    scope: $('#scope-file').value.trim(),
    out: $('#out-dir').value.trim()
  };
  if (hunt) {
    body.offline = $('#hunt-offline').checked;
    body.no_actions = $('#hunt-noactions').checked;
  }
  return body;
}

async function startRecon(hunt) {
  const body = collectReconBody(hunt);
  if (!body.target) { logLine("enter a target first"); return; }
  if (hunt) await runJob("/api/hunt", body, "hunt " + body.target);
  else await runJob("/api/recon", body, "recon " + body.target);
}

async function startHunt() {
  tab("recon");
  $('#target').focus();
  if ($('#target').value.trim()) await startRecon(true);
  else logLine("enter a target in the Recon tab, then press “Run recon + AI”");
}

async function startAnalyze() {
  const runDir = $('#run-dir').value.trim();
  if (!runDir) { logLine("run directory required — run recon first"); tab("ai"); return; }
  await runJob("/api/ai", {
    run_dir: runDir,
    offline: $('#ai-offline').checked,
    no_actions: $('#ai-noactions').checked,
    max_steps: parseInt($('#ai-steps').value || "6", 10)
  }, "AI analyst");
}

async function startServer() {
  await runJob("/api/models/start", {model_id: state.ai.default_model, port: state.ai.port}, "start local model server");
}

async function saveScope() {
  try {
    const res = await api("/api/scope", {content: $('#scope-text').value});
    logLine("scope saved: " + res.entries.length + " entries → " + res.path);
    await refresh();
  } catch (e) { logLine("ERROR: " + e.message); }
}

async function runConsole() {
  const cmd = $('#console-cmd').value.trim();
  if (!cmd) return;
  await runJob("/api/console", {command: cmd}, "bb " + cmd);
}
function setCmd(c) { $('#console-cmd').value = c; $('#console-cmd').focus(); }
$('#console-cmd').addEventListener('keydown', e => { if (e.key === 'Enter') runConsole(); });
$('#target').addEventListener('keydown', e => { if (e.key === 'Enter') startRecon(false); });

async function showFeedback(runDir) {
  if (!runDir) { logLine("no run selected yet"); return; }
  try {
    const res = await api("/api/feedback?dir=" + encodeURIComponent(runDir));
    if (res.error) { logLine("ERROR: " + res.error); return; }
    if (!res.feedback) { logLine("no AI-FEEDBACK.md yet in " + runDir); return; }
    showFeedbackText(res.feedback);
    $('#run-dir').value = runDir;
  } catch (e) { logLine("ERROR: " + e.message); }
}
function showFeedbackText(text) {
  $('#ai-feedback').textContent = text;
  $('#recon-feedback').textContent = text;
  tab("ai");
  $('#ai-feedback').scrollIntoView({block: "nearest"});
}
async function showSummary(runDir) {
  if (!runDir) { logLine("no run selected yet"); return; }
  try {
    const res = await api("/api/feedback?dir=" + encodeURIComponent(runDir));
    if (res.error) { logLine("ERROR: " + res.error); return; }
    if (!res.summary) { logLine("no summary.md yet in " + runDir); return; }
    $('#recon-feedback').textContent = res.summary;
    tab("recon");
  } catch (e) { logLine("ERROR: " + e.message); }
}

(async function init() {
  try {
    await refresh();
    const job = await api("/api/job?since=0");
    if (job.status === "running") {
      jobActive = true; linesSeen = 0;
      $('#job-title').textContent = job.title || "";
      setStatus("running…", "running");
      poll();
    }
  } catch (e) {
    logLine("cannot reach bbkit server: " + e.message);
  }
})();
</script>
</body></html>
"""
