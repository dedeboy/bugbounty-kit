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
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#070b10">
<title>bbkit — bug bounty mobile console</title>
<style>
:root{--bg:#070b10;--surface:#101720;--surface2:#17212e;--line:#243244;--txt:#eaf2fb;--mut:#8a9bb0;--acc:#2dd4bf;--sky:#38bdf8;--ok:#34d399;--warn:#fbbf24;--bad:#f87171;--purple:#a78bfa;--orange:#fb923c}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0}
body{font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--txt);background:
  radial-gradient(900px 420px at 8% -10%,rgba(45,212,191,.16),transparent 60%),
  radial-gradient(700px 380px at 100% 0%,rgba(56,189,248,.12),transparent 60%),var(--bg);min-height:100vh}
.app{max-width:760px;margin:0 auto;padding:12px 14px 104px}
header.top{background:linear-gradient(160deg,rgba(23,33,46,.95),rgba(13,20,29,.95));border:1px solid var(--line);border-radius:22px;padding:16px;box-shadow:0 18px 40px rgba(0,0,0,.35);position:relative;overflow:hidden}
header.top:after{content:"";position:absolute;inset:0;background:radial-gradient(320px 120px at 88% -20%,rgba(45,212,191,.28),transparent 70%);pointer-events:none}
.brandrow{display:flex;align-items:center;gap:12px;position:relative;z-index:1}
.logo{width:48px;height:48px;border-radius:15px;display:grid;place-items:center;background:linear-gradient(145deg,#123c3a,#0c2a31);border:1px solid rgba(45,212,191,.45);box-shadow:0 6px 18px rgba(45,212,191,.18)}
.logo svg{width:28px;height:28px}
.brand{font-weight:800;font-size:21px;letter-spacing:.3px;line-height:1.1}
.brand .ver{color:var(--mut);font-weight:500;font-size:11px;margin-left:7px;background:var(--surface2);border:1px solid var(--line);padding:2px 7px;border-radius:999px;vertical-align:middle}
.sub{color:var(--mut);font-size:12px;margin-top:3px}
.pills{display:flex;gap:7px;flex-wrap:wrap;margin-top:13px;position:relative;z-index:1}
.pill{display:inline-flex;align-items:center;gap:6px;background:var(--surface2);border:1px solid var(--line);border-radius:999px;padding:5px 11px;font-size:11px;color:var(--mut);font-weight:600}
.pill:before{content:"";width:7px;height:7px;border-radius:50%;background:var(--mut)}
.pill.ok{color:var(--ok);border-color:rgba(52,211,153,.35);background:rgba(52,211,153,.08)}
.pill.ok:before{background:var(--ok);box-shadow:0 0 8px var(--ok)}
.pill.bad{color:var(--bad);border-color:rgba(248,113,113,.35)}
.pill.bad:before{background:var(--bad)}
main{margin-top:12px}
.tab{display:none}.tab.active{display:block;animation:fade .18s ease}
@keyframes fade{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.grid{display:grid;grid-template-columns:1fr;gap:12px}
@media(min-width:640px){.grid.two{grid-template-columns:1fr 1fr}}
.card{background:linear-gradient(180deg,rgba(23,33,46,.72),rgba(16,23,32,.92));border:1px solid var(--line);border-radius:18px;padding:15px;box-shadow:0 10px 28px rgba(0,0,0,.22)}
.card h3{margin:0 0 11px;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:1.1px;color:var(--mut);display:flex;align-items:center;gap:8px}
.card h3 svg{width:16px;height:16px;color:var(--acc)}
.hero{background:linear-gradient(140deg,rgba(20,78,72,.55),rgba(16,23,32,.95) 62%);border-color:rgba(45,212,191,.35)}
.hero .big{font-size:17px;font-weight:800;letter-spacing:.2px}
.hero .desc{color:var(--mut);font-size:12px;margin-top:4px}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin-top:13px}
.stat{background:rgba(7,11,16,.55);border:1px solid var(--line);border-radius:15px;padding:10px 11px;min-width:0}
.stat .ico{width:22px;height:22px;border-radius:8px;display:grid;place-items:center;margin-bottom:5px;background:rgba(56,189,248,.12);color:var(--sky)}
.stat.t2 .ico{background:rgba(52,211,153,.12);color:var(--ok)}
.stat.t3 .ico{background:rgba(167,139,250,.12);color:var(--purple)}
.stat .val{font-size:18px;font-weight:800;line-height:1.1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stat .cap{font-size:9.5px;letter-spacing:.8px;color:var(--mut);font-weight:700;margin-top:3px}
.row{display:flex;gap:9px;flex-wrap:wrap;align-items:center;margin:9px 0}
.row.tight{margin:6px 0}
label{font-size:11px;color:var(--mut);font-weight:600;letter-spacing:.2px;display:block;margin:8px 0 5px}
input[type=text],input[type=number],textarea,select{background:#0a1017;border:1px solid var(--line);border-radius:12px;color:var(--txt);padding:11px 12px;font:13px ui-monospace,SFMono-Regular,Menlo,monospace;width:100%;transition:border-color .15s,box-shadow .15s}
textarea{min-height:112px;resize:vertical;line-height:1.55}
input[type=text]:focus,input[type=number]:focus,textarea:focus{outline:none;border-color:var(--acc);box-shadow:0 0 0 3px rgba(45,212,191,.14)}
button.btn{appearance:none;display:inline-flex;align-items:center;justify-content:center;gap:7px;background:var(--surface2);border:1px solid var(--line);color:var(--txt);border-radius:12px;padding:10px 14px;cursor:pointer;font-size:12.5px;font-weight:700;min-height:40px;transition:transform .08s,border-color .15s,background .15s}
button.btn:active{transform:scale(.97)}
button.btn:hover{border-color:rgba(45,212,191,.6);color:var(--acc)}
button.btn.primary{background:linear-gradient(135deg,#0d9488,#0f766e);border-color:#2dd4bf;color:#eafffb;box-shadow:0 6px 18px rgba(13,148,136,.28)}
button.btn.primary:hover{color:#fff}
button.btn.accent{background:linear-gradient(135deg,#0c4a6e,#075985);border-color:rgba(56,189,248,.65);color:#e0f4ff}
button.btn.danger{border-color:rgba(248,113,113,.45);color:#fecaca;background:rgba(127,29,29,.28)}
button.btn.ghost{background:rgba(23,33,46,.5);color:var(--mut)}
button.btn.sm{padding:7px 11px;min-height:34px;font-size:11.5px;border-radius:10px}
button.btn:disabled{opacity:.4;cursor:not-allowed}
.chip{display:inline-flex;align-items:center;cursor:pointer;margin:0}
.chip input{position:absolute;opacity:0;width:0;height:0}
.chip span{display:inline-flex;align-items:center;gap:5px;padding:7px 12px;border-radius:999px;border:1px solid var(--line);background:var(--surface2);color:var(--mut);font-size:11.5px;font-weight:700;transition:all .15s;user-select:none}
.chip input:checked + span{background:rgba(45,212,191,.14);border-color:rgba(45,212,191,.7);color:#9ff5e9}
.chip input:focus-visible + span{outline:2px solid var(--acc);outline-offset:2px}
.model{display:flex;gap:11px;justify-content:space-between;align-items:center;padding:11px;border:1px solid var(--line);border-radius:14px;background:rgba(23,33,46,.55);margin-top:9px}
.model .name{font-weight:800;font-size:12.5px}
.model .meta{color:var(--mut);font-size:11px;margin-top:3px;line-height:1.4}
.model-left{display:flex;gap:10px;align-items:center;min-width:0}
.model-ico{width:34px;height:34px;flex:0 0 34px;border-radius:11px;display:grid;place-items:center;background:rgba(167,139,250,.12);color:var(--purple);border:1px solid rgba(167,139,250,.25)}
.model-ico svg{width:18px;height:18px}
.tag{font-size:9.5px;font-weight:800;letter-spacing:.5px;padding:3px 7px;border-radius:999px;border:1px solid var(--line);color:var(--mut);display:inline-block}
.tag.ok{color:var(--ok);border-color:rgba(52,211,153,.4);background:rgba(52,211,153,.08)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;word-break:break-all}
pre.feedback{background:#0a1017;border:1px solid var(--line);border-radius:13px;padding:13px;white-space:pre-wrap;word-break:break-word;max-height:360px;overflow:auto;font:12px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;color:#cfe0f0;margin:0}
.kv{display:grid;grid-template-columns:92px 1fr;gap:7px 10px;font-size:12px}
.kv div:nth-child(odd){color:var(--mut);font-weight:600}
.muted{color:var(--mut);font-size:11.5px;line-height:1.45}
.status-line{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--text);margin-bottom:6px}
.dot{width:8px;height:8px;border-radius:50%;background:var(--mut);flex:0 0 8px}
.dot.on{background:var(--ok);box-shadow:0 0 9px var(--ok)}
.dot.off{background:var(--mut)}
.hr{height:1px;background:var(--line);margin:11px 0}
.empty{border:1px dashed var(--line);border-radius:14px;padding:18px;text-align:center;color:var(--mut);font-size:12px}
footer.logbar{position:fixed;left:0;right:0;bottom:66px;z-index:20;display:none;background:rgba(7,11,16,.94);border-top:1px solid var(--line);padding:8px 14px 9px;backdrop-filter:blur(12px)}
footer.logbar.show{display:block}
.loghead{display:flex;justify-content:space-between;font-size:11px;color:var(--mut);margin-bottom:4px;max-width:760px;margin-left:auto;margin-right:auto}
#job-status.running{color:var(--warn)} #job-status.done{color:var(--ok)} #job-status.failed{color:var(--bad)}
pre#log{margin:0;max-height:150px;overflow:auto;font:11px/1.5 ui-monospace,Menlo,monospace;white-space:pre-wrap;color:#c9d6e5;max-width:760px;margin-left:auto;margin-right:auto}
nav.bottom{position:fixed;left:0;right:0;bottom:0;z-index:30;display:flex;justify-content:center;background:rgba(9,14,20,.92);backdrop-filter:blur(16px);border-top:1px solid var(--line);padding:6px 8px calc(6px + env(safe-area-inset-bottom))}
nav.bottom .nav-inner{display:flex;width:100%;max-width:760px;gap:4px}
nav.bottom button{flex:1;appearance:none;background:transparent;border:none;border-radius:14px;color:var(--mut);padding:7px 4px 6px;cursor:pointer;display:flex;flex-direction:column;align-items:center;gap:3px;font-size:10px;font-weight:700;transition:background .15s,color .15s}
nav.bottom button svg{width:22px;height:22px}
nav.bottom button.active{background:rgba(45,212,191,.12);color:var(--acc)}
.tip{background:rgba(56,189,248,.08);border:1px solid rgba(56,189,248,.22);border-radius:12px;padding:9px 11px;color:#b9e2fa;font-size:11.5px;line-height:1.45}
.symbol{font-family:ui-monospace,monospace;color:var(--acc)}
</style></head>
<body>
<div class="app">
<header class="top">
  <div class="brandrow">
    <div class="logo" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="#2dd4bf" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2.6 19.5 5v6.2c0 4.6-3 8.4-7.5 10.2C7.5 19.6 4.5 15.8 4.5 11.2V5L12 2.6Z"/><circle cx="12" cy="11.2" r="2.2" fill="#2dd4bf" stroke="none"/><path d="M12 11.2 15.6 8"/></svg>
    </div>
    <div>
      <div class="brand">bbkit<span class="ver" id="ver"></span></div>
      <div class="sub">bug bounty recon · local AI analyst</div>
    </div>
  </div>
  <div class="pills">
    <span class="pill" id="pill-platform">…</span>
    <span class="pill" id="pill-tools">…</span>
    <span class="pill" id="pill-ai">…</span>
  </div>
</header>

<main>
  <section id="tab-dash" class="tab active">
    <div class="card hero">
      <div class="big">Recon → AI triage → findings</div>
      <div class="desc">Scope-guarded pipeline with a local analyst brain. Authorized targets only.</div>
      <div class="stats">
        <div class="stat t1"><div class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.2-2.2 2.5-2.5Z"/></svg></div><div class="val" id="stat-tools">0/0</div><div class="cap">TOOLS</div></div>
        <div class="stat t2"><div class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9.5 3.5h5v3h-5zM9.5 17.5h5v3h-5zM3.5 9.5h3v5h-3zM17.5 9.5h3v5h-3z"/><rect x="8" y="8" width="8" height="8" rx="2"/></svg></div><div class="val" id="stat-ai">off</div><div class="cap">AI ENGINE</div></div>
        <div class="stat t3"><div class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="8"/><path d="M12 4v16M4 12h16"/></svg></div><div class="val" id="stat-scope">0</div><div class="cap">SCOPE</div></div>
      </div>
      <div class="row" style="margin-top:13px">
        <button class="btn primary" onclick="startHunt()">Hunt now</button>
        <button class="btn accent" onclick="analyzeLast()" id="btn-dash-ai">Analyze last run</button>
      </div>
    </div>
    <div class="grid two" style="margin-top:12px">
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 5h16v14H4zM8 9l3 3-3 3M13 15h4"/></svg>Environment</h3>
        <div class="kv" id="dash-env"></div>
        <div class="row" style="margin-top:12px">
          <button class="btn sm" onclick="runJob('/api/job/doctor',{},'doctor')">Run doctor</button>
          <button class="btn primary sm" onclick="runJob('/api/install',{all:true},'install all tools')">Install tools</button>
          <button class="btn ghost sm" onclick="runJob('/api/install',{all:true,dry_run:true},'install dry-run')">Dry run</button>
        </div>
      </div>
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="8"/><path d="M12 4v16M4 12h16"/></svg>Authorized scope</h3>
        <div class="muted" id="scope-path"></div>
        <label for="scope-text">One target per line (wildcards, apex, IPs)</label>
        <textarea id="scope-text" spellcheck="false" placeholder="*.example.com&#10;example.com"></textarea>
        <div class="row">
          <button class="btn primary sm" onclick="saveScope()">Save scope</button>
          <span class="muted" id="scope-info"></span>
        </div>
      </div>
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2.6 19.5 5v6.2c0 4.6-3 8.4-7.5 10.2C7.5 19.6 4.5 15.8 4.5 11.2V5L12 2.6Z"/></svg>Quick actions</h3>
        <div class="row">
          <button class="btn primary sm" onclick="startHunt()">Hunt (recon + AI)</button>
          <button class="btn sm" onclick="showFeedback(lastRun)">View feedback</button>
          <button class="btn ghost sm" onclick="showSummary(lastRun)">View summary</button>
        </div>
        <div class="row tight"><span class="muted">Last run</span><span class="mono" id="last-run">none</span></div>
        <div class="tip">Define scope before hunting. The AI analyst only touches in-scope hosts.</div>
        <pre class="feedback" id="dash-feedback" style="display:none"></pre>
      </div>
    </div>
  </section>

  <section id="tab-recon" class="tab">
    <div class="grid two">
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 12l6-6"/></svg>Recon pipeline</h3>
        <label for="target">Target (domain or IP — must be in scope)</label>
        <input type="text" id="target" placeholder="example.com" spellcheck="false" autocomplete="off">
        <label>Stages</label>
        <div class="row tight">
          <label class="chip"><input type="checkbox" id="st-subs" checked><span>subs</span></label>
          <label class="chip"><input type="checkbox" id="st-http" checked><span>http</span></label>
          <label class="chip"><input type="checkbox" id="st-urls" checked><span>urls</span></label>
          <label class="chip"><input type="checkbox" id="st-nuclei"><span>nuclei</span></label>
        </div>
        <label>Options</label>
        <div class="row tight">
          <label class="chip"><input type="checkbox" id="deep"><span>deep (-all)</span></label>
          <label class="chip"><input type="checkbox" id="dry-run"><span>dry-run</span></label>
          <label class="chip"><input type="checkbox" id="force"><span>force (ignore scope)</span></label>
          <label class="chip"><input type="checkbox" id="hunt-offline"><span>offline AI</span></label>
          <label class="chip"><input type="checkbox" id="hunt-noactions"><span>AI cannot run tools</span></label>
        </div>
        <label for="out-dir">Output dir (optional)</label>
        <input type="text" id="out-dir" placeholder="auto: ./bbkit-runs/&lt;target&gt;-&lt;timestamp&gt;" spellcheck="false">
        <label for="scope-file">Scope file (optional — default ~/.bbkit/scope.txt)</label>
        <input type="text" id="scope-file" placeholder="" spellcheck="false">
        <div class="row" style="margin-top:13px">
          <button class="btn" onclick="startRecon(false)">Run recon</button>
          <button class="btn primary" onclick="startRecon(true)">Run recon + AI (hunt)</button>
        </div>
      </div>
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z"/></svg>AI feedback</h3>
        <pre class="feedback" id="recon-feedback">Run a hunt to see prioritized findings, verification steps and an AI-FEEDBACK.md report here.</pre>
      </div>
    </div>
  </section>

  <section id="tab-ai" class="tab">
    <div class="grid two">
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="7"/><path d="M12 8v4l2.5 2.5"/></svg>Local AI engine &amp; Models</h3>
        <div class="status-line"><span class="dot" id="server-dot"></span><span id="server-info">no local server running — using env endpoint <span class="mono" id="env-endpoint"></span></span></div>
        <div class="row">
          <button class="btn sm" onclick="runJob('/api/models/runtime',{},'download llama.cpp runtime')">1. Download runtime</button>
          <button class="btn primary sm" onclick="startServer()">2. Start server</button>
          <button class="btn danger sm" onclick="runJob('/api/models/stop',{},'stop local server')">Stop server</button>
        </div>
        <div class="muted" id="runtime-info"></div>
        <div class="hr"></div>
        <div id="models"></div>
      </div>
      <div class="card">
        <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z"/></svg>Analyze a run</h3>
        <label for="run-dir">Run directory (contains meta.json)</label>
        <input type="text" id="run-dir" placeholder="/path/to/bbkit-runs/example-..." spellcheck="false">
        <div class="row tight">
          <label class="chip"><input type="checkbox" id="ai-offline"><span>offline analyzer (no LLM)</span></label>
          <label class="chip"><input type="checkbox" id="ai-noactions"><span>AI cannot run tools</span></label>
        </div>
        <div class="row">
          <div><label for="ai-steps">max tool actions</label><input type="number" id="ai-steps" value="6" min="0" max="20" style="width:90px"></div>
          <button class="btn primary sm" onclick="startAnalyze()">Analyze</button>
          <button class="btn sm" onclick="showFeedback(document.getElementById('run-dir').value)">Show saved</button>
        </div>
        <pre class="feedback" id="ai-feedback">No feedback yet.</pre>
      </div>
    </div>
  </section>

  <section id="tab-console" class="tab">
    <div class="card">
      <h3><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 9l3 3-3 3M12 15h4"/></svg>bb command console</h3>
      <div class="tip">Examples: <span class="symbol">doctor · list --missing · install subfinder httpx · scope check api.example.com · recon example.com --dry-run · ai &lt;run-dir&gt; --offline · hunt example.com --offline</span></div>
      <div class="row" style="margin-top:11px">
        <input type="text" id="console-cmd" placeholder="bb doctor" spellcheck="false" style="flex:1;min-width:200px">
        <button class="btn primary" onclick="runConsole()">Run</button>
      </div>
      <div class="row">
        <button class="btn sm" onclick="setCmd('doctor')">doctor</button>
        <button class="btn sm" onclick="setCmd('list --missing')">list --missing</button>
        <button class="btn sm" onclick="setCmd('install --all')">install --all</button>
        <button class="btn sm" onclick="setCmd('env')">env</button>
      </div>
    </div>
  </section>
</main>
</div>

<footer class="logbar" id="logbar">
  <div class="loghead"><span id="job-title">ready</span><span id="job-status"></span></div>
  <pre id="log"></pre>
</footer>

<nav class="bottom" id="tabs" aria-label="Main navigation">
  <div class="nav-inner">
    <button data-tab="dash" class="active"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/></svg><span>Dashboard</span></button>
    <button data-tab="recon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 12l6-6"/></svg><span>Recon</span></button>
    <button data-tab="ai"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z"/></svg><span>AI</span></button>
    <button data-tab="console"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 9l3 3-3 3M12 15h4"/></svg><span>Console</span></button>
  </div>
</nav>

<script>
let state = null, lastRun = "", jobActive = false, linesSeen = 0, pollTimer = null;

const $ = (s) => document.querySelector(s);
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const MODEL_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9.5 3.5h5v3h-5zM9.5 17.5h5v3h-5zM3.5 9.5h3v5h-3zM17.5 9.5h3v5h-3z"/><rect x="8" y="8" width="8" height="8" rx="2"/></svg>';

function logLine(t) {
  const el = $('#log');
  el.textContent += (el.textContent ? "\n" : "") + t;
  el.scrollTop = el.scrollHeight;
  $('#logbar').classList.add('show');
}
function setStatus(text, cls) {
  $('#job-status').textContent = text || "";
  $('#job-status').className = cls || "";
}
function escapeHtml(s) { return String(s).replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c])); }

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
  window.scrollTo({top: 0, behavior: "smooth"});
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
  $('#stat-tools').textContent = state.tools.installed + "/" + state.tools.total;
  $('#stat-scope').textContent = String((state.scope.entries || []).length);
  const aiPill = $('#pill-ai');
  if (state.ai.server_running) {
    $('#stat-ai').textContent = "local";
    aiPill.textContent = "AI local · " + state.ai.server.model;
    aiPill.className = "pill ok";
  } else {
    $('#stat-ai').textContent = "remote";
    aiPill.textContent = "AI endpoint";
    aiPill.className = "pill";
  }
  $('#pill-tools').className = "pill ok";

  $('#dash-env').innerHTML =
    "<div>platform</div><div>" + escapeHtml(state.platform) + "</div>" +
    "<div>home</div><div class=\"mono\">" + escapeHtml(state.home) + "</div>" +
    "<div>missing</div><div>" + escapeHtml((state.tools.missing || []).join(", ") || "none") + "</div>" +
    "<div>llama</div><div>" + (state.ai.runtime_binary ? "installed" : "not downloaded") + "</div>" +
    "<div>endpoint</div><div class=\"mono\">" + escapeHtml(state.ai.server_running ? state.ai.server.url : state.ai.env_base_url) + "</div>";

  $('#scope-path').textContent = "scope file: " + state.scope.path;
  $('#scope-info').textContent = state.scope.exists ? (state.scope.entries.length + " entries saved") : "no scope saved yet";
  if (document.activeElement !== $('#scope-text')) $('#scope-text').value = state.scope.entries.join("\n");
  $('#last-run').textContent = lastRun || "none";
  $('#btn-dash-ai').disabled = !lastRun;

  $('#env-endpoint').textContent = state.ai.env_base_url;
  $('#runtime-info').textContent = state.ai.runtime_binary ? ("runtime: " + state.ai.runtime_binary) : "runtime: not downloaded yet — run step 1";
  const srv = state.ai.server;
  $('#server-dot').className = "dot " + (srv.running ? "on" : "off");
  $('#server-info').innerHTML = srv.running
    ? ("local server · <span class=\"mono\">" + escapeHtml(srv.url) + "</span> · model <span class=\"mono\">" + escapeHtml(srv.model) + "</span>")
    : ("no local server running — using env endpoint <span class=\"mono\">" + escapeHtml(state.ai.env_base_url) + "</span>");

  const modelsEl = $('#models');
  modelsEl.innerHTML = "";
  state.ai.models.forEach(m => {
    const row = document.createElement("div");
    row.className = "model";
    const left = document.createElement("div");
    left.className = "model-left";
    left.innerHTML = "<div class=\"model-ico\">" + MODEL_SVG + "</div><div><div class=\"name\">" + escapeHtml(m.name) +
      (m.recommended ? " <span class=\"tag ok\">RECOMMENDED</span>" : "") + "</div>" +
      "<div class=\"meta\">" + escapeHtml(m.quant) + " · " + escapeHtml(m.size_label) + " · RAM " + escapeHtml(m.ram) + "</div></div>";
    const right = document.createElement("div");
    const btn = document.createElement("button");
    btn.className = "btn sm" + (m.downloaded ? " ghost" : "");
    btn.textContent = m.downloaded ? "Downloaded ✓" : "Download " + m.size_label;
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
    if (result.text) $('#dash-feedback').style.display = "block";
    $('#dash-feedback').textContent = result.text || "";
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
  if (!body.target) { logLine("enter a target first"); tab("recon"); $('#target').focus(); return; }
  if (hunt) await runJob("/api/hunt", body, "hunt " + body.target);
  else await runJob("/api/recon", body, "recon " + body.target);
}

async function startHunt() {
  tab("recon");
  $('#target').focus();
  if ($('#target').value.trim()) await startRecon(true);
  else logLine("enter a target in the Recon tab, then press “Run recon + AI”");
}
async function analyzeLast() {
  if (!lastRun) { logLine("no last run yet — run recon first"); tab("recon"); return; }
  tab("ai");
  $('#run-dir').value = lastRun;
  await startAnalyze();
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
  $('#dash-feedback').textContent = text;
  $('#dash-feedback').style.display = "block";
  tab("ai");
  $('#ai-feedback').scrollIntoView({block: "nearest"});
}
async function showSummary(runDir) {
  if (!runDir) { logLine("no run selected yet"); return; }
  try {
    const res = await api("/api/feedback?dir=" + encodeURIComponent(runDir));
    if (res.error) { logLine("ERROR: " + res.error); return; }
    if (!res.summary) { logLine("no summary.md yet in " + runDir); return; }
    $('#dash-feedback').textContent = res.summary;
    $('#dash-feedback').style.display = "block";
    tab("dash");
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
