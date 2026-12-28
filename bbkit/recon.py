from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import catalog, report, scope as scope_mod, util
from .platform import detect
from .runner import run_command

ALL_STAGES = ("subs", "http", "urls", "nuclei")
DEFAULT_STAGES = ("subs", "http", "urls")


@dataclass
class Step:
    stage: str
    tool: str
    argv: list
    output: str = ""
    stdout_to: str = ""
    stdin_text: str | None = None
    note: str = ""


def parse_stages(spec: str = "", with_nuclei: bool = False) -> list:
    if not spec:
        names = list(DEFAULT_STAGES)
    else:
        tokens = [t.strip().lower() for t in spec.split(",") if t.strip()]
        if "all" in tokens:
            names = list(ALL_STAGES)
        else:
            bad = [t for t in tokens if t not in ALL_STAGES]
            if bad:
                raise ValueError(f"unknown stage(s): {', '.join(bad)} (valid: {', '.join(ALL_STAGES)})")
            names = [s for s in ALL_STAGES if s in tokens]
    if with_nuclei and "nuclei" not in names:
        names.append("nuclei")
    return [s for s in ALL_STAGES if s in names]


def atomic_pair(stage: str, tool: str, argv: list, output: str = "", stdout_to: str = "", stdin_text=None, note: str = "") -> Step:
    return Step(stage, tool, [str(a) for a in argv], output=output, stdout_to=stdout_to, stdin_text=stdin_text, note=note)


def subs_steps(target: str, out: Path, finder, deep: bool) -> tuple:
    subfinder = finder("subfinder")
    assetfinder = finder("assetfinder")
    subs_path = out / "subs.txt"
    steps = []
    if subfinder:
        argv = [subfinder, "-d", target, "-silent"] + (["-all"] if deep else []) + ["-o", str(subs_path)]
        steps.append(atomic_pair("subs", "subfinder", argv, output="subs.txt"))
    elif assetfinder:
        steps.append(atomic_pair("subs", "assetfinder", [assetfinder, target], output="subs.txt", stdout_to="subs.txt"))
    note = "" if steps else "no subdomain tool installed (bb install subfinder assetfinder)"
    return steps, note


def http_steps(target: str, out: Path, finder) -> tuple:
    httpx = finder("httpx")
    if not httpx:
        return [], "httpx not installed (bb install httpx)"
    argv = [
        httpx,
        "-l", str(out / "subs.txt"),
        "-silent",
        "-status-code",
        "-title",
        "-tech-detect",
        "-follow-redirects",
        "-o", str(out / "live.txt"),
    ]
    return [atomic_pair("http", "httpx", argv, output="live.txt")], ""


def urls_steps(target: str, out: Path, finder, has_live: bool) -> tuple:
    steps = []
    wayback = finder("waybackurls")
    gau = finder("gau")
    katana = finder("katana")
    if wayback:
        steps.append(atomic_pair("urls", "waybackurls", [wayback], output="wayback.txt", stdout_to="wayback.txt", stdin_text=target + "\n"))
    if gau:
        steps.append(atomic_pair("urls", "gau", [gau, "--subs", target], output="gau.txt", stdout_to="gau.txt"))
    if katana:
        live_urls = out / "live_urls.txt"
        if has_live and live_urls.exists() and live_urls.stat().st_size > 0:
            argv = [katana, "-list", str(live_urls), "-silent", "-jc", "-d", "2", "-o", str(out / "katana.txt")]
        else:
            argv = [katana, "-u", f"https://{target}", "-silent", "-jc", "-d", "2", "-o", str(out / "katana.txt")]
        steps.append(atomic_pair("urls", "katana", argv, output="katana.txt"))
    note = "" if steps else "no URL tool installed (bb install gau waybackurls katana)"
    return steps, note


def nuclei_steps(target: str, out: Path, finder, has_live: bool) -> tuple:
    nuclei = finder("nuclei")
    if not nuclei:
        return [], "nuclei not installed (bb install nuclei)"
    live_urls = out / "live_urls.txt"
    base = [nuclei, "-silent", "-severity", "low,medium,high,critical", "-o", str(out / "nuclei.txt")]
    if has_live and live_urls.exists() and live_urls.stat().st_size > 0:
        argv = [base[0], "-l", str(live_urls)] + base[1:]
    else:
        argv = [base[0], "-u", f"https://{target}"] + base[1:]
    return [atomic_pair("nuclei", "nuclei", argv, output="nuclei.txt")], ""


def extract_live_urls(live_file: Path, dest: Path) -> int:
    seen = set()
    urls = []
    for line in report.read_lines(live_file):
        token = line.split()[0]
        if token.startswith(("http://", "https://")) and token not in seen:
            seen.add(token)
            urls.append(token)
    dest.write_text("\n".join(urls) + ("\n" if urls else ""), encoding="utf-8")
    return len(urls)


def merge_urls(out: Path) -> int:
    seen = set()
    merged = []
    for name in ("wayback.txt", "gau.txt", "katana.txt"):
        path = out / name
        if not path.exists():
            continue
        for line in report.read_lines(path):
            if line not in seen:
                seen.add(line)
                merged.append(line)
    (out / "urls.txt").write_text("\n".join(merged) + ("\n" if merged else ""), encoding="utf-8")
    return len(merged)


def _write_log(out: Path, stage: str, tool: str, result) -> None:
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    name = f"{stage}-{tool}.log"
    body = (
        f"$ {util.format_cmd(result.argv)}\n"
        f"# rc={result.rc} duration={result.duration_s:.2f}s\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}\n"
    )
    (logs / name).write_text(body, encoding="utf-8", errors="replace")


def run_recon(
    target: str,
    *,
    out_dir=None,
    stages_spec: str = "",
    with_nuclei: bool = False,
    deep: bool = False,
    timeout: int = 900,
    dry_run: bool = False,
    scope_file=None,
    force: bool = False,
    quiet: bool = False,
    echo=print,
) -> int:
    if not scope_mod.is_valid_target(target):
        echo(f"error: invalid target {target!r} (expected a hostname or IP, no scheme/path/wildcard)")
        return 2
    stages = parse_stages(stages_spec, with_nuclei)
    scope = scope_mod.resolve_scope(scope_file)
    if scope is not None:
        matched = scope.allows(target)
        if not matched and not force:
            echo(f"error: {target} is not in scope file {scope.source}")
            echo("       add it to scope, pass --scope, or use --force only if you are authorized.")
            return 2
        scope_meta = {"source": scope.source, "matched": matched, "entries": len(scope.entries)}
    else:
        scope_meta = {"source": None, "matched": None}
        if not quiet:
            echo("note: no scope file found; continue only for targets you are authorized to test")

    out = Path(out_dir).expanduser().resolve() if out_dir else (Path.cwd() / "bbkit-runs" / f"{target}-{util.timestamp_slug()}")
    finder = util.which_tool
    started = util.utc_now()
    info = detect()

    if not quiet:
        echo(f"target  : {target}")
        echo(f"output  : {out}")
        echo(f"stages  : {', '.join(stages)}")
        echo(f"platform: {info.label}")

    if dry_run:
        echo("dry-run — planned commands:")
        has_live = "http" in stages and bool(finder("httpx"))
        for stage in stages:
            if stage == "subs":
                steps, note = subs_steps(target, out, finder, deep)
            elif stage == "http":
                steps, note = http_steps(target, out, finder)
            elif stage == "urls":
                steps, note = urls_steps(target, out, finder, has_live)
            else:
                steps, note = nuclei_steps(target, out, finder, has_live)
            if note:
                echo(f"# skip {stage}: {note}")
            for step in steps:
                echo("$ " + util.format_cmd(step.argv))
        echo(f"# outputs -> {out}/ (subs.txt, live.txt, live_urls.txt, urls.txt, nuclei.txt, logs/)")
        return 0

    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "tool": "bbkit",
        "version": __import__("bbkit").__version__,
        "target": target,
        "started_at": started,
        "finished_at": None,
        "platform": {"label": info.label, **info.to_dict()},
        "scope": scope_meta,
        "stages_requested": stages,
        "steps": [],
        "counts": {},
    }

    def record_skip(stage: str, note: str):
        meta["steps"].append({
            "stage": stage, "tool": "", "command": "", "rc": None, "status": "skipped",
            "duration_s": 0.0, "output": "", "lines": 0, "note": note,
        })
        if not quiet:
            echo(f"[skip] {stage}: {note}")

    def run_step(step: Step):
        if not quiet:
            echo(f"[{step.stage}] {step.tool}: {util.format_cmd(step.argv)}")
        result = run_command(step.argv, cwd=out, timeout=timeout, stdin_text=step.stdin_text)
        _write_log(out, step.stage, step.tool, result)
        lines = 0
        if step.stdout_to:
            target_file = out / step.stdout_to
            target_file.write_text(result.stdout, encoding="utf-8")
            lines = report.count_lines(target_file)
        if step.output:
            lines = report.count_lines(out / step.output)
        status = "ok" if result.rc == 0 else "failed"
        note = step.note or (result.stderr.strip().splitlines()[-1][:200] if result.rc != 0 and result.stderr.strip() else "")
        meta["steps"].append({
            "stage": step.stage, "tool": step.tool, "command": util.format_cmd(step.argv),
            "rc": result.rc, "status": status, "duration_s": round(result.duration_s, 2),
            "output": step.output, "lines": lines, "note": note,
        })
        if not quiet:
            echo(f"    -> {status} rc={result.rc} lines={lines} ({result.duration_s:.1f}s)")
        return result

    has_live = False
    try:
        for stage in stages:
            if stage == "subs":
                steps, note = subs_steps(target, out, finder, deep)
                if note:
                    record_skip(stage, note)
                for step in steps:
                    run_step(step)
            elif stage == "http":
                steps, note = http_steps(target, out, finder)
                if note:
                    record_skip(stage, note)
                if steps:
                    subs_file = out / "subs.txt"
                    if not subs_file.exists() or subs_file.stat().st_size == 0:
                        subs_file.write_text(target + "\n", encoding="utf-8")
                    for step in steps:
                        run_step(step)
                    live_file = out / "live.txt"
                    if live_file.exists():
                        count = extract_live_urls(live_file, out / "live_urls.txt")
                        has_live = count > 0
            elif stage == "urls":
                steps, note = urls_steps(target, out, finder, has_live)
                if note:
                    record_skip(stage, note)
                for step in steps:
                    run_step(step)
                merge_urls(out)
            elif stage == "nuclei":
                steps, note = nuclei_steps(target, out, finder, has_live)
                if note:
                    record_skip(stage, note)
                for step in steps:
                    run_step(step)
    except KeyboardInterrupt:
        echo("interrupted")
        meta["finished_at"] = util.utc_now()
        meta["counts"] = _counts(out)
        (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return 130

    meta["finished_at"] = util.utc_now()
    meta["counts"] = _counts(out)
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    report.build_summary(meta, out)
    util.audit("recon", target=target, out=str(out), stages=stages, scope=scope_meta)
    if not quiet:
        echo("")
        echo(f"done. counts: {meta['counts']}")
        echo(f"summary: {out / 'summary.md'}")
        echo(f"next   : bb ai {out}")
    return 0


def _counts(out: Path) -> dict:
    return {
        "subdomains": report.count_lines(out / "subs.txt"),
        "resolved": report.count_lines(out / "resolved.txt"),
        "live": report.count_lines(out / "live.txt"),
        "urls": report.count_lines(out / "urls.txt"),
        "nuclei": report.count_lines(out / "nuclei.txt"),
    }
