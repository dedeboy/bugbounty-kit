from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__, ai, brain, catalog, doctor, installer, models, recon, report, scope as scope_mod, util, webui  # noqa: F401
from .platform import detect

style = util.Style()


def _print_tools(category=None, installed_only=False, missing_only=False, as_json=False) -> int:
    info = detect()
    rows = []
    for tool in catalog.TOOLS:
        if category and tool.category != category:
            continue
        path = util.which_tool(tool.name)
        if installed_only and not path:
            continue
        if missing_only and path:
            continue
        rows.append({
            "name": tool.name,
            "category": tool.category,
            "installed": bool(path),
            "path": path or "",
            "methods": catalog.method_kinds(tool),
            "description": tool.description,
        })
    if as_json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("no tools match")
        return 0
    name_w = max(len(r["name"]) for r in rows)
    print(f"{'tool'.ljust(name_w)}  {'category':<8} {'state':<10} description")
    current = None
    for row in rows:
        if row["category"] != current:
            current = row["category"]
            print(style.dim(f"-- {current}: {catalog.CATEGORIES.get(current, '')} --"))
        state = style.green("installed") if row["installed"] else style.yellow("missing")
        print(f"{row['name'].ljust(name_w)}  {row['category']:<8} {state:<{10 + (len(state) - len('installed') if row['installed'] else 0)}} {row['description']}")
    installed = sum(1 for r in rows if r["installed"])
    print(f"\n{installed}/{len(rows)} installed · platform: {info.label}")
    return 0


def _cmd_install(args) -> int:
    info = detect()
    caps = installer.capabilities(info)
    selected = []
    if args.all:
        selected = list(catalog.TOOLS)
    if args.category:
        if args.category not in catalog.CATEGORIES:
            print(f"error: unknown category {args.category!r}; valid: {', '.join(catalog.CATEGORY_ORDER)}")
            return 2
        selected.extend(catalog.by_category(args.category))
    for name in args.tools or []:
        tool = catalog.get(name)
        if not tool:
            print(f"error: unknown tool {name!r} (run `bb list` to see available tools)")
            return 2
        selected.append(tool)
    seen = set()
    selected = [t for t in selected if not (t.name in seen or seen.add(t.name))]
    if not selected:
        print("error: specify tool names, --category <cat>, or --all")
        return 2

    plans = [installer.plan_for(t, info, caps) for t in selected]
    if not args.dry_run:
        print(f"platform: {info.label} · tools selected: {len(plans)}")
    failures = 0
    for plan in plans:
        if plan.action == "skip":
            if plan.kind == "installed":
                print(f"{style.green('ok')}      {plan.tool} — already installed ({plan.detail})")
            else:
                print(f"{style.yellow('skip')}    {plan.tool} — {plan.detail}")
            continue
        print(f"{style.cyan('install')} {plan.tool} — {plan.detail}")
        result = installer.execute_plan(plan, info, dry_run=args.dry_run, log=lambda line: print("   " + line))
        if result["status"] == "failed":
            failures += 1
            print(f"   {style.red('failed')}: {result['error']}")
        elif args.dry_run:
            pass
        else:
            print(f"   {style.green('installed')}: {result['detail']}")
    if args.dry_run:
        print("dry-run complete — nothing was changed")
    return 1 if failures else 0


def _cmd_update(args) -> int:
    info = detect()
    selected = []
    if args.tools:
        for name in args.tools:
            tool = catalog.get(name)
            if not tool:
                print(f"error: unknown tool {name!r}")
                return 2
            selected.append(tool)
    else:
        for tool in catalog.TOOLS:
            if util.which_tool(tool.name):
                selected.append(tool)
    failures = 0
    for tool in selected:
        plan = installer.update_plan(tool, info)
        if plan.action == "skip":
            print(f"{style.yellow('skip')} {tool.name} — {plan.detail}")
            continue
        if plan.kind == "unmanaged" or plan.detail == "not installed":
            continue
        print(f"{style.cyan('update')} {tool.name} — {plan.detail}")
        result = installer.execute_plan(plan, info, dry_run=args.dry_run, log=lambda line: print("   " + line))
        if result["status"] == "failed":
            failures += 1
            print(f"   {style.red('failed')}: {result['error']}")
    nuclei = util.which_tool("nuclei")
    if nuclei and not args.dry_run:
        print(f"{style.cyan('update')} nuclei templates")
        proc = subprocess.run([nuclei, "-update-templates", "-silent"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=600)
        print("   " + ("ok" if proc.returncode == 0 else f"failed rc={proc.returncode}"))
    return 1 if failures else 0


def _cmd_scope(args) -> int:
    if args.scope_cmd == "path":
        print(scope_mod.default_scope_path())
        return 0
    if args.scope_cmd == "show":
        scope = scope_mod.resolve_scope(args.scope)
        if scope is None:
            print("no scope file found")
            return 1
        print(f"# {scope.source} ({len(scope.entries)} entries)")
        for entry in scope.entries:
            print(entry)
        if scope.invalid:
            print(f"# ignored invalid entries: {', '.join(scope.invalid)}")
        return 0
    # check
    target = args.target
    if not scope_mod.is_valid_target(target):
        print(f"error: invalid target {target!r}")
        return 2
    scope = scope_mod.resolve_scope(args.scope)
    if scope is None:
        print(f"no scope file found (default path: {scope_mod.default_scope_path()})")
        return 1
    if scope.allows(target):
        print(f"{style.green('IN SCOPE')}   {target} — allowed by {scope.source}")
        return 0
    print(f"{style.red('OUT OF SCOPE')} {target} — not allowed by {scope.source}")
    return 2


def _cmd_ai_check(args) -> int:
    cfg = ai.load_config(model=args.model, base_url=args.base_url)
    print(f"endpoint: {cfg.resolved_base()}")
    try:
        models = ai.list_models(cfg)
        picked = cfg.model or (models[0] if models else "?")
        print(f"model   : {picked}")
        print(f"status  : {style.green('ready')} ({len(models)} model(s) available)")
        for name in models[:15]:
            print(f"          - {name}")
        return 0
    except ai.AIError as exc:
        print(f"status  : {style.yellow('offline')} — {exc}")
        return 1


def _add_recon_args(parser) -> None:
    parser.add_argument("target", help="domain or IP to recon (must be inside your scope)")
    parser.add_argument("--out", help="output directory (default: ./bbkit-runs/<target>-<timestamp>)")
    parser.add_argument("--scope", help="scope file (default: ~/.bbkit/scope.txt or $BBKIT_SCOPE)")
    parser.add_argument("--stages", default="", help="comma list: subs,http,urls,nuclei or 'all' (default: subs,http,urls)")
    parser.add_argument("--with-nuclei", action="store_true", help="add the nuclei stage")
    parser.add_argument("--deep", action="store_true", help="deeper enumeration (subfinder -all, etc.)")
    parser.add_argument("--timeout", type=int, default=900, help="per-tool timeout seconds (default 900)")
    parser.add_argument("--dry-run", action="store_true", help="print planned commands only")
    parser.add_argument("--force", action="store_true", help="run even if target is outside the scope file")
    parser.add_argument("--quiet", action="store_true", help="less console output")


def _cmd_recon(args) -> int:
    try:
        return recon.run_recon(
            args.target,
            out_dir=args.out,
            stages_spec=args.stages,
            with_nuclei=args.with_nuclei,
            deep=args.deep,
            timeout=args.timeout,
            dry_run=args.dry_run,
            scope_file=args.scope,
            force=args.force,
            quiet=args.quiet,
        )
    except ValueError as exc:
        print(f"error: {exc}")
        return 2


def _cmd_hunt(args) -> int:
    out = Path(args.out).expanduser() if args.out else (Path.cwd() / "bbkit-runs" / f"{args.target}-{util.timestamp_slug()}")
    rc = recon.run_recon(
        args.target,
        out_dir=out,
        stages_spec=args.stages,
        with_nuclei=args.with_nuclei,
        deep=args.deep,
        timeout=args.timeout,
        dry_run=args.dry_run,
        scope_file=args.scope,
        force=args.force,
        quiet=args.quiet,
    )
    if rc != 0 or args.dry_run:
        return rc
    print("")
    print(style.bold("--- AI analyst ---"))
    try:
        result = brain.analyze_run(
            out,
            offline=args.offline,
            max_steps=args.max_steps,
            model=args.model,
            base_url=args.base_url,
            allow_actions=not args.no_actions,
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"error: {exc}")
        return 1
    print("")
    print(style.bold("=== FEEDBACK ==="))
    print(result["text"])
    return 0


def _cmd_ai(args) -> int:
    try:
        result = brain.analyze_run(
            args.run_dir,
            offline=args.offline,
            max_steps=args.max_steps,
            model=args.model,
            base_url=args.base_url,
            allow_actions=not args.no_actions,
        )
    except FileNotFoundError as exc:
        print(f"error: {exc}")
        return 2
    if args.print:
        print(result["text"])
    return 0


def _cmd_run(args) -> int:
    name = args.tool
    path = util.which_tool(name)
    if not path:
        tool = catalog.get(name)
        hint = f" (install with: bb install {name})" if tool else ""
        print(f"error: tool {name!r} not found{hint}")
        return 127
    argv = [path] + list(args.args or [])
    try:
        return subprocess.call(argv)
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        print(f"error: {exc}")
        return 126


def _cmd_env(args) -> int:
    info = detect()
    home = util.bbkit_home()
    binp = util.bin_dir()
    venv = util.venv_scripts_dir()
    if os.name == "nt":
        print(f"$env:BBKIT_HOME = \"{home}\"")
        print(f"$env:Path = \"{binp};{venv};\" + $env:Path")
    else:
        print(f'export BBKIT_HOME="{home}"')
        print(f'export PATH="{binp}:{venv}:$PATH"')
    print("# AI brain (any OpenAI-compatible local server):")
    print('# export BBKIT_AI_BASE_URL="http://127.0.0.1:11434/v1"   # ollama serve')
    print('# export BBKIT_AI_MODEL="<your-local-model>"')
    print(f"# detected platform: {info.label}")
    return 0


def _cmd_app(args) -> int:
    return webui.launch(port=args.port, bind=args.host, open_browser=not args.no_browser)


def _cmd_models(args) -> int:
    action = args.models_cmd
    if action == "list":
        for m in models.list_models():
            state = style.green("downloaded") if m["downloaded"] else "missing"
            rec = " (recommended)" if m["recommended"] else ""
            print(f"{m['id']:<22} {state:<18} {m['size_label']:>7}  RAM {m['ram']:<8} {m['name']}{rec}")
        binary = models.find_server()
        print(f"\nllama.cpp runtime: {binary or 'not downloaded'}")
        return 0
    if action == "runtime":
        info = detect()
        try:
            print(f"resolving llama.cpp runtime for {info.label}...")
            result = models.download_runtime(info, progress=_cli_progress)
        except models.ModelsError as exc:
            print(f"error: {exc}")
            return 1
        print(f"runtime: {result['server']}")
        return 0
    if action == "download":
        try:
            result = models.download_model(args.model_id, progress=_cli_progress)
        except models.ModelsError as exc:
            print(f"error: {exc}")
            return 1
        print(f"model: {result['path']}")
        return 0
    if action == "start":
        server = models.LlamaServer(port=args.port)
        try:
            result = server.start(model_id=args.model_id or "qwen2.5-coder-1.5b", port=args.port, progress=_cli_progress)
        except models.ModelsError as exc:
            print(f"error: {exc}")
            return 1
        print(f"llama-server ready: {result['url']} model={models.SERVER_ALIAS} pid={result['pid']}")
        print("export BBKIT_AI_BASE_URL=%s" % result["url"])
        print("export BBKIT_AI_MODEL=%s" % models.SERVER_ALIAS)
        return 0
    if action == "stop":
        result = models.LlamaServer().stop()
        print("stopped" if result["stopped"] else "not running")
        return 0
    if action == "status":
        print(json.dumps(models.LlamaServer().status(), indent=2))
        return 0
    return 2


def _cli_progress(done, total):
    if total:
        pct = int(done * 100 / total)
        if pct % 10 == 0 and getattr(_cli_progress, "last", -1) != pct:
            _cli_progress.last = pct
            print(f"  {done / 1_000_000:.1f}/{total / 1_000_000:.1f} MB ({pct}%)")
    elif done and done % (50_000_000) < 262144:
        print(f"  {done / 1_000_000:.1f} MB")


def _cmd_report(args) -> int:
    run_dir = Path(args.run_dir).expanduser().resolve()
    try:
        meta = report.load_meta(run_dir)
    except (OSError, ValueError) as exc:
        print(f"error: cannot read meta.json in {run_dir}: {exc}")
        return 2
    report.build_summary(meta, run_dir)
    print(f"summary: {run_dir / 'summary.md'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bb",
        description="bbkit — cross-platform bug bounty toolkit with a local AI analyst brain.",
    )
    parser.add_argument("--version", action="version", version=f"bbkit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="check environment, tools and AI brain")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=lambda a: _print_doctor(a))

    p = sub.add_parser("list", help="list tool catalog and install state")
    p.add_argument("--category", choices=catalog.CATEGORY_ORDER)
    p.add_argument("--installed", action="store_true")
    p.add_argument("--missing", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=lambda a: _print_tools(a.category, a.installed, a.missing, a.json))

    p = sub.add_parser("install", help="install tools with the right method for this platform")
    p.add_argument("tools", nargs="*", help="tool names (see `bb list`)")
    p.add_argument("--category", choices=catalog.CATEGORY_ORDER)
    p.add_argument("--all", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="show commands without executing")
    p.set_defaults(func=_cmd_install)

    p = sub.add_parser("update", help="update bbkit-managed tools and nuclei templates")
    p.add_argument("tools", nargs="*")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=_cmd_update)

    p = sub.add_parser("env", help="print shell exports for PATH and AI configuration")
    p.set_defaults(func=_cmd_env)

    p = sub.add_parser("scope", help="manage/check the authorized scope file")
    scope_sub = p.add_subparsers(dest="scope_cmd", required=True)
    sp = scope_sub.add_parser("path", help="print default scope file path")
    sp.set_defaults(func=_cmd_scope)
    sp = scope_sub.add_parser("show", help="show parsed scope entries")
    sp.add_argument("--scope")
    sp.set_defaults(func=_cmd_scope)
    sp = scope_sub.add_parser("check", help="check whether a target is inside scope")
    sp.add_argument("target")
    sp.add_argument("--scope")
    sp.set_defaults(func=_cmd_scope)

    p = sub.add_parser("recon", help="run the recon pipeline against an in-scope target")
    _add_recon_args(p)
    p.set_defaults(func=_cmd_recon)

    p = sub.add_parser("ai", help="AI analyst: review a recon run and write AI-FEEDBACK.md")
    p.add_argument("run_dir", help="a bbkit run directory (contains meta.json)")
    p.add_argument("--offline", action="store_true", help="skip the LLM and use the deterministic analyzer")
    p.add_argument("--model", help="model name (default: $BBKIT_AI_MODEL or first on server)")
    p.add_argument("--base-url", help="OpenAI-compatible base URL (default: $BBKIT_AI_BASE_URL or Ollama)")
    p.add_argument("--max-steps", type=int, default=6, help="max follow-up tool actions (default 6)")
    p.add_argument("--no-actions", action="store_true", help="do not let the AI run follow-up tools")
    p.add_argument("--print", action="store_true", help="print the feedback to stdout as well")
    p.set_defaults(func=_cmd_ai)

    p = sub.add_parser("ai-check", help="test the local LLM endpoint and list models")
    p.add_argument("--model")
    p.add_argument("--base-url")
    p.set_defaults(func=_cmd_ai_check)

    p = sub.add_parser("hunt", help="recon + AI analyst in one command")
    _add_recon_args(p)
    p.add_argument("--offline", action="store_true", help="skip the LLM and use the deterministic analyzer")
    p.add_argument("--model")
    p.add_argument("--base-url")
    p.add_argument("--max-steps", type=int, default=6)
    p.add_argument("--no-actions", action="store_true", help="do not let the AI run follow-up tools")
    p.set_defaults(func=_cmd_hunt)

    p = sub.add_parser("app", help="open the bbkit web console (same UI the standalone apps use)")
    p.add_argument("--port", type=int, default=8787, help="port (default 8787; 0 picks a free port)")
    p.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    p.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    p.set_defaults(func=_cmd_app)

    p = sub.add_parser("models", help="manage the local AI model and llama.cpp runtime")
    models_sub = p.add_subparsers(dest="models_cmd", required=True)
    mp = models_sub.add_parser("list", help="list models and download state")
    mp.set_defaults(func=_cmd_models)
    mp = models_sub.add_parser("runtime", help="download the llama.cpp server runtime for this platform")
    mp.set_defaults(func=_cmd_models)
    mp = models_sub.add_parser("download", help="download a GGUF model")
    mp.add_argument("model_id", choices=list(models.MODEL_MAP))
    mp.set_defaults(func=_cmd_models)
    mp = models_sub.add_parser("start", help="start llama-server locally")
    mp.add_argument("model_id", nargs="?", choices=list(models.MODEL_MAP))
    mp.add_argument("--port", type=int, default=models.DEFAULT_PORT)
    mp.set_defaults(func=_cmd_models)
    mp = models_sub.add_parser("stop", help="stop the local llama-server")
    mp.set_defaults(func=_cmd_models)
    mp = models_sub.add_parser("status", help="show llama-server status")
    mp.set_defaults(func=_cmd_models)

    p = sub.add_parser("report", help="regenerate summary.md for a run directory")
    p.add_argument("run_dir")
    p.set_defaults(func=_cmd_report)

    p = sub.add_parser("run", help="run an installed tool (args passed through)")
    p.add_argument("tool")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p.set_defaults(func=_cmd_run)

    return parser


def _print_doctor(args) -> int:
    data = doctor.collect()
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(doctor.render(data))
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
