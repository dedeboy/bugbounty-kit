from __future__ import annotations

import json
import re
from pathlib import Path

from . import ai, report, scope as scope_mod, util
from .runner import run_command

FOLLOWUP_TOOLS = ("httpx", "nuclei", "katana", "gau", "waybackurls", "subfinder", "assetfinder", "dnsx", "tlsx")
BANNED_FLAGS = {"-o", "-output", "-config", "-update", "-update-templates", "-store-resp-dir", "-store-resp"}
FEEDBACK_NAME = "AI-FEEDBACK.md"

INTERESTING = [
    ("parameterized URLs", re.compile(r"\?[^\s]*[a-z0-9_]+=", re.IGNORECASE)),
    ("auth / admin surfaces", re.compile(r"/(admin|login|signin|signup|dashboard|account|oauth|sso|auth)\b", re.IGNORECASE)),
    ("API / docs surfaces", re.compile(r"/(api|graphql|swagger|openapi)(?=$|[/?#])|/v[0-9]+/", re.IGNORECASE)),
    ("sensitive files / backups", re.compile(r"(\.git|\.env|\.svn|\.hg|\.bak|\.sql|\.zip|\.tar\.gz|backup|credentials|config\.(json|ya?ml))", re.IGNORECASE)),
    ("upload / file handling", re.compile(r"/(upload|uploads|files|download|attachment|media)\b", re.IGNORECASE)),
    ("redirect-ish parameters", re.compile(r"[?&](url|next|redirect|return|dest|continue|target)=", re.IGNORECASE)),
    ("JavaScript files", re.compile(r"\.js(\?|$)", re.IGNORECASE)),
    ("debug / internal", re.compile(r"/(debug|test|staging|dev|internal|actuator|metrics|health)\b", re.IGNORECASE)),
]


# --------------------------------------------------------------------------- #
# Prompt + action protocol
# --------------------------------------------------------------------------- #

def system_prompt(max_actions: int, allow_actions: bool = True) -> str:
    tools = ", ".join(FOLLOWUP_TOOLS)
    base = (
        "You are BBKIT's bug-bounty analyst, an AI agent that reviews reconnaissance output "
        "and tells a hunter what to verify first so they can submit a valid, paid report.\n\n"
        "Operating rules:\n"
        "- Work ONLY within the authorized scope given in the context. Never suggest or run tests against anything else.\n"
        "- Evidence first: cite the artifact file (e.g. `nuclei.txt`) or the command you ran. Never invent results or claim "
        "an exploit you have not demonstrated. Scanner output can be false positives: assign confidence and say what would confirm or refute it.\n"
        "- Prioritize verifiable, impact-bearing issues (auth bypass, IDOR/BOLA, exposed secrets, SSRF, injection, takeover, "
        "sensitive misconfig) over low-signal noise.\n"
        "- Feedback must be concise and actionable: what looks interesting, why, exact manual verification steps, and what to avoid.\n"
    )
    if not allow_actions:
        return base + (
            "\nYou cannot run tools in this session. Reply with exactly ONE JSON object and no surrounding text:\n"
            '{"action":"final","answer":"<markdown feedback>"}\n'
        )
    return base + (
        "\nYou have exactly two possible replies. Output exactly ONE JSON object with no surrounding text:\n"
        '1) Run a follow-up tool: {"action":"run","tool":"<name>","args":["..."],"why":"<short reason>"}\n'
        f"   Allowed tools: {tools}\n"
        "   args is an argv list. Never pass -o/-output/-config/-update-templates. Hostnames/URLs must be inside scope. Output is captured for you.\n"
        '2) Deliver the final feedback: {"action":"final","answer":"<markdown feedback>"}\n\n'
        f"Budget: at most {max_actions} tool actions, then you must answer with final. Prefer 0-3 actions; do not repeat identical actions.\n"
    )


def parse_action(text: str):
    if not text:
        return None
    cleaned = text.strip()
    candidates = []
    if cleaned.startswith("{") and cleaned.endswith("}"):
        candidates.append(cleaned)
    for block in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL):
        candidates.append(block)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        candidates.append(cleaned[start:end + 1])
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and obj.get("action") in ("run", "final"):
            return obj
    return None


# --------------------------------------------------------------------------- #
# Scope + action validation
# --------------------------------------------------------------------------- #

def resolve_scope(meta: dict, run_dir: Path) -> scope_mod.Scope:
    scope_meta = meta.get("scope") or {}
    source = scope_meta.get("source")
    if source and Path(source).is_file():
        loaded = scope_mod.load_scope(source)
        if loaded.entries:
            return loaded
    default = scope_mod.resolve_scope()
    if default is not None and default.entries:
        return default
    target = meta.get("target", "")
    entries = [target]
    try:
        if scope_mod.is_valid_host(target) and not _looks_like_ip(target):
            entries.append("*." + target)
    except Exception:
        pass
    return scope_mod.Scope(source="<implicit target scope>", entries=entries)


def _looks_like_ip(value: str) -> bool:
    return bool(re.fullmatch(r"[\d.]+", value or ""))


def _token_host(token: str):
    t = token.strip().strip("'\"")
    if "://" in t:
        host = t.split("://", 1)[1].split("/", 1)[0]
        if host.count(":") == 1:
            host = host.split(":", 1)[0]
        return host.lower().rstrip(".")
    if "." in t and scope_mod.is_valid_host(t):
        return t.lower().rstrip(".")
    return None


LOCAL_FILE_SUFFIXES = (".txt", ".json", ".jsonl", ".log", ".md", ".csv", ".lst", ".out")


def _is_local_file(token: str, run_dir: Path) -> bool:
    """True when a non-flag token refers to a file the tools may read from the run directory."""
    if "://" in token or ":" in token:
        return False
    if "/" in token or "\\" in token or ".." in token:
        if not re.fullmatch(r"[A-Za-z0-9_./\\-]+", token):
            return False
        candidate = Path(token).expanduser()
        if not candidate.is_absolute():
            candidate = run_dir / candidate
        try:
            candidate.resolve().relative_to(run_dir.resolve())
            return True
        except (ValueError, OSError):
            return False
    if (run_dir / token).exists():
        return True
    return token.lower().endswith(LOCAL_FILE_SUFFIXES)


def validate_action(action: dict, scope: scope_mod.Scope, run_dir: Path):
    """Return (ok, error_or_command, argv)."""
    if action.get("action") != "run":
        return False, "not a run action", []
    tool = str(action.get("tool") or "").strip()
    if tool not in FOLLOWUP_TOOLS:
        return False, f"tool {tool!r} is not allowed; allowed: {', '.join(FOLLOWUP_TOOLS)}", []
    raw_args = action.get("args") or []
    if not isinstance(raw_args, list) or len(raw_args) > 40:
        return False, "args must be a list of at most 40 strings", []
    args = []
    root = run_dir.resolve()
    for item in raw_args:
        if not isinstance(item, (str, int, float)):
            return False, "args must contain only strings", []
        token = str(item)
        if len(token) > 500 or "\x00" in token or "\n" in token or "\r" in token:
            return False, "argument contains forbidden characters or is too long", []
        flag = token.split("=", 1)[0].lower()
        if token.startswith("-") and flag in BANNED_FLAGS:
            return False, f"flag {flag} is not allowed", []
        if not token.startswith("-"):
            candidate_path = Path(token).expanduser()
            if candidate_path.is_absolute() or token.startswith("~") or ".." in candidate_path.parts:
                try:
                    resolved = candidate_path.resolve()
                    resolved.relative_to(root)
                except (ValueError, OSError):
                    return False, f"path {token!r} is outside the run directory", []
            elif not _is_local_file(token, run_dir):
                host = _token_host(token)
                if host and not scope.allows(host):
                    return False, f"host {host!r} is outside scope ({scope.source})", []
        args.append(token)
    # Re-validate host-like values that are not local files inside the run directory.
    for token in args:
        if token.startswith("-"):
            continue
        if _is_local_file(token, run_dir):
            continue
        host = _token_host(token)
        if host and not scope.allows(host):
            return False, f"host {host!r} is outside scope ({scope.source})", []
    return True, "", [tool] + args


# --------------------------------------------------------------------------- #
# Context building for the LLM
# --------------------------------------------------------------------------- #

def _bounded(lines: list, limit: int) -> str:
    if not lines:
        return "(empty)"
    shown = lines[:limit]
    text = "\n".join(shown)
    if len(lines) > limit:
        text += f"\n… ({len(lines) - limit} more lines)"
    return text


def interesting_groups(lines: list, per_group: int = 6) -> dict:
    groups = {}
    seen = set()
    for line in lines:
        if line in seen:
            continue
        for label, rx in INTERESTING:
            if rx.search(line):
                bucket = groups.setdefault(label, [])
                if len(bucket) < per_group:
                    bucket.append(line)
                seen.add(line)
                break
    return groups


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… (truncated {len(text) - limit} chars)"


def build_context(meta: dict, run_dir: Path, scope: scope_mod.Scope, max_chars: int = 12000) -> str:
    out = Path(run_dir)
    counts = meta.get("counts", {})
    parts = []
    parts.append(f"TARGET: {meta.get('target')}")
    parts.append(f"RUN DIR: {out}")
    parts.append(f"PLATFORM: {(meta.get('platform') or {}).get('label', '?')}")
    entries = ", ".join(scope.entries[:20]) or "(none)"
    parts.append(f"SCOPE ({scope.source}): {entries}")
    parts.append(f"COUNTS: {json.dumps(counts, sort_keys=True)}")

    steps = meta.get("steps", [])
    if steps:
        lines = ["TOOL RUNS:"]
        for step in steps:
            lines.append(
                f"- {step.get('stage')}/{step.get('tool') or '-'}: {step.get('status')} "
                f"rc={step.get('rc')} lines={step.get('lines', 0)} note={step.get('note') or '-'}"
            )
        parts.append("\n".join(lines))

    for name, limit in (("subs.txt", 40), ("live.txt", 60), ("urls.txt", 60), ("nuclei.txt", 120)):
        path = out / name
        if not path.exists():
            continue
        lines = report.read_lines(path)
        if name == "nuclei.txt" and lines:
            breakdown = report.nuclei_breakdown(lines)
            parts.append(f"FILE {name} ({len(lines)} lines, severity: {json.dumps(breakdown)}):\n{_bounded(lines, limit)}")
        else:
            parts.append(f"FILE {name} ({len(lines)} lines):\n{_bounded(lines, limit)}")

    url_lines = []
    for name in ("urls.txt", "live.txt", "katana.txt", "gau.txt", "wayback.txt"):
        url_lines.extend(report.read_lines(out / name))
    groups = interesting_groups(url_lines)
    if groups:
        lines = ["PRE-EXTRACTED INTERESTING URLS (heuristic):"]
        for label, items in groups.items():
            lines.append(f"[{label}]")
            for item in items:
                lines.append("  " + item[:240])
        parts.append("\n".join(lines))

    return _truncate("\n\n".join(parts), max_chars)


# --------------------------------------------------------------------------- #
# Offline deterministic analyzer (always available)
# --------------------------------------------------------------------------- #

def offline_feedback(meta: dict, run_dir) -> str:
    out = Path(run_dir)
    target = meta.get("target", "?")
    counts = meta.get("counts", {})
    steps = meta.get("steps", [])
    nuclei_lines = report.read_lines(out / "nuclei.txt")
    breakdown = report.nuclei_breakdown(nuclei_lines)

    url_lines = []
    for name in ("urls.txt", "live.txt", "katana.txt", "gau.txt", "wayback.txt"):
        url_lines.extend(report.read_lines(out / name))
    groups = interesting_groups(url_lines, per_group=10)

    tech = []
    for line in report.read_lines(out / "live.txt"):
        brackets = re.findall(r"\[([^\]]+)\]", line)
        if brackets and brackets[0].strip().isdigit():
            brackets = brackets[1:]
        # httpx with -status-code -title -tech-detect prints: [status] [title] [tech]
        if len(brackets) >= 2:
            brackets = brackets[1:]
        for bracket in brackets:
            for token in bracket.split(","):
                token = token.strip()
                if token and len(token) <= 40 and token not in tech:
                    tech.append(token)
    tech = tech[:25]

    md = []
    md.append(f"# AI feedback (offline analyzer) — {target}")
    md.append("")
    md.append("> No LLM was reachable, so this is the deterministic analyzer. Start a local model and re-run ")
    md.append("> `bb ai <run-dir>` for deeper reasoning. Heuristics below are leads, not confirmed vulnerabilities.")
    md.append("")
    md.append("## Snapshot")
    md.append("")
    md.append(f"- subdomains: **{counts.get('subdomains', 0)}** · live services: **{counts.get('live', 0)}** · URLs: **{counts.get('urls', 0)}** · nuclei lines: **{counts.get('nuclei', 0)}**")
    if tech:
        md.append(f"- fingerprinted tech: {', '.join('`' + t + '`' for t in tech)}")
    skipped = [s for s in steps if s.get("status") == "skipped"]
    failed = [s for s in steps if s.get("status") == "failed"]
    if skipped:
        md.append("- skipped stages: " + "; ".join(f"{s.get('stage')} ({s.get('note')})" for s in skipped))
    if failed:
        md.append("- failed tools: " + "; ".join(f"{s.get('stage')}/{s.get('tool')} rc={s.get('rc')}" for s in failed))
    md.append("")

    md.append("## Verify first (highest signal)")
    md.append("")
    priorities = []
    if breakdown["critical"] or breakdown["high"]:
        priorities.append(
            f"**Nuclei flagged {breakdown['critical']} critical and {breakdown['high']} high** — re-run each template manually and capture request/response before reporting."
        )
    order = [label for label, _ in INTERESTING]
    for label in order:
        items = groups.get(label)
        if items:
            priorities.append(f"**{label}** — {len(items)} lead(s), e.g. `{items[0][:160]}`")
    if not priorities:
        priorities.append("No obvious high-signal pattern stood out. Expand coverage: `--with-nuclei`, deeper crawling (`bb recon ... --deep`), content discovery with a wordlist (`ffuf`).")
    for idx, item in enumerate(priorities, 1):
        md.append(f"{idx}. {item}")
    md.append("")

    if nuclei_lines:
        md.append("## Nuclei findings by severity")
        md.append("")
        md.append(" · ".join(f"**{sev}**: {breakdown[sev]}" for sev in report.SEVERITIES))
        md.append("")
        ordered = sorted(nuclei_lines, key=_sev_rank)
        for line in ordered[:30]:
            md.append(f"- `{line[:280]}`")
        if len(nuclei_lines) > 30:
            md.append(f"- … {len(nuclei_lines) - 30} more in `nuclei.txt`")
        md.append("")

    if groups:
        md.append("## Leads extracted from URLs")
        md.append("")
        for label, items in groups.items():
            md.append(f"**{label}**")
            for item in items:
                md.append(f"- `{item[:240]}`")
            md.append("")

    md.append("## Manual checks worth doing next")
    md.append("")
    checks = []
    if groups.get("parameterized URLs"):
        checks.append("Pick parameterized endpoints and test reflected XSS, SQLi, SSRF (use `interactsh-client` for blind callbacks) — start with the parameters that look like URLs, IDs, or file paths.")
    if groups.get("auth / admin surfaces"):
        checks.append("Test authentication and authorization on login/admin paths: default credentials, password-reset flow, IDOR (swap user IDs), role checks on admin APIs, session fixation.")
    if groups.get("API / docs surfaces"):
        checks.append("Pull `/swagger`, `/openapi.json`, `/graphql` schemas; enumerate operations and test every object reference for BOLA/IDOR and missing auth.")
    if groups.get("sensitive files / backups"):
        checks.append("Request leaked config/backup paths directly; confirm HTTP 200 with real content, then check for credentials/tokens and rotate risk.")
    if groups.get("upload / file handling"):
        checks.append("Probe upload/download endpoints: path traversal, unrestricted file types, stored XSS via filename, signed-URL reuse.")
    if groups.get("redirect-ish parameters"):
        checks.append("Test open redirect (`//evil`, `https:evil`, encoded variants) and check whether tokens/params leak to the redirect target.")
    if groups.get("JavaScript files"):
        checks.append("Download JS bundles and grep for API base URLs, hardcoded keys, internal hostnames (`bb run trufflehog --...` or manual review).")
    if groups.get("debug / internal"):
        checks.append("Check debug/metrics/actuator endpoints for unauthenticated data exposure and stack traces.")
    if breakdown["high"] or breakdown["critical"]:
        checks.append("Validate each critical/high nuclei hitting with a clean curl/Repeater PoC; drop anything you cannot reproduce.")
    if not checks:
        checks.append("Broaden the surface before deep-diving: install missing tools (`bb install --all`), run `bb recon <target> --stages all --deep`, and crawl more URLs.")
    for check in checks:
        md.append(f"- {check}")
    md.append("")

    md.append("## Turning a lead into a paid report")
    md.append("")
    md.append("1. Reproduce from a fresh session; write exact steps (request/response, IDs used).")
    md.append("2. State impact in business terms (data accessed, accounts affected, scope of takeover).")
    md.append("3. Attach evidence: sanitized HTTP requests, screenshots, logs. Never include other users' real data.")
    md.append("4. Respect program rules: stay in scope, no DoS, no destructive tests, report privately.")
    md.append("")
    return "\n".join(md)


def _sev_rank(line: str) -> int:
    match = report.SEV_RE.search(line)
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    return order.get(match.group(1).lower(), 5) if match else 5


# --------------------------------------------------------------------------- #
# Agent loop
# --------------------------------------------------------------------------- #

def _write_feedback(out: Path, text: str) -> Path:
    path = out / FEEDBACK_NAME
    path.write_text(text, encoding="utf-8")
    return path


def _record_ai_meta(out: Path, meta: dict, info: dict) -> None:
    meta["ai"] = info
    try:
        (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except OSError:
        pass


def analyze_run(
    run_dir,
    *,
    offline: bool = False,
    max_steps: int = 6,
    model: str | None = None,
    base_url: str | None = None,
    allow_actions: bool = True,
    echo=print,
) -> dict:
    out = Path(run_dir).expanduser().resolve()
    meta_path = out / "meta.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"{out} is not a bbkit run directory (missing meta.json)")
    meta = report.load_meta(out)
    scope = resolve_scope(meta, out)

    if offline:
        text = offline_feedback(meta, out)
        path = _write_feedback(out, text)
        _record_ai_meta(out, meta, {"engine": "offline", "feedback": str(path)})
        echo(f"feedback: {path}")
        return {"engine": "offline", "feedback_path": str(path), "actions": [], "text": text}

    cfg = ai.load_config(model=model, base_url=base_url)
    echo(f"AI brain: {cfg.resolved_base()} (model: {cfg.model or 'auto'})")
    try:
        ai.resolve_model(cfg)
    except ai.AIError as exc:
        echo(f"AI unavailable: {exc}")
        echo("falling back to the offline analyzer")
        text = offline_feedback(meta, out)
        path = _write_feedback(out, text)
        _record_ai_meta(out, meta, {"engine": "offline-fallback", "error": str(exc), "feedback": str(path)})
        echo(f"feedback: {path}")
        return {"engine": "offline-fallback", "feedback_path": str(path), "actions": [], "text": text, "error": str(exc)}

    messages = [
        {"role": "system", "content": system_prompt(max_steps, allow_actions=allow_actions)},
        {"role": "user", "content": build_context(meta, out, scope)},
    ]
    actions_log = []
    trace_path = out / "ai" / "trace.jsonl"
    final_text = None
    parse_errors = 0
    iterations = 0
    max_iterations = max_steps + 5

    while iterations < max_iterations:
        iterations += 1
        try:
            reply = ai.chat(messages, cfg)
        except ai.AIError as exc:
            echo(f"AI request failed: {exc}")
            break
        action = parse_action(reply)
        if action is None:
            parse_errors += 1
            if parse_errors > 2:
                echo("AI returned unparseable output repeatedly")
                break
            messages.append({"role": "assistant", "content": reply})
            messages.append({
                "role": "user",
                "content": 'Format error: reply with exactly one JSON object, either {"action":"run","tool":"...","args":[...],"why":"..."} or {"action":"final","answer":"...markdown..."}.',
            })
            continue

        if action["action"] == "final":
            final_text = str(action.get("answer") or "").strip()
            if final_text:
                break
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": 'The final answer was empty. Reply with {"action":"final","answer":"<full markdown feedback>"}.'})
            continue

        # action == run
        if not allow_actions:
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": "Running tools is disabled in this session. Reply now with {\"action\":\"final\",\"answer\":\"...\"}."})
            continue
        if len(actions_log) >= max_steps:
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": "Action budget exhausted. Reply now with {\"action\":\"final\",\"answer\":\"...\"}."})
            continue

        ok, error, argv_spec = validate_action(action, scope, out)
        if not ok:
            observation = f"Action rejected: {error}. Choose an allowed tool and stay in scope."
            actions_log.append({"step": len(actions_log) + 1, "tool": action.get("tool"), "args": action.get("args"), "status": "rejected", "error": error})
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": f"Observation: {observation}"})
            continue

        tool_name, *args = argv_spec
        tool_path = util.which_tool(tool_name)
        step_no = len(actions_log) + 1
        if not tool_path:
            observation = f"Tool {tool_name!r} is not installed. Suggest `bb install {tool_name}` in your final feedback instead."
            actions_log.append({"step": step_no, "tool": tool_name, "args": args, "status": "missing"})
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": f"Observation: {observation}"})
            continue

        argv = [tool_path] + args
        echo(f"[ai step {step_no}] {tool_name}: {util.format_cmd(args) if args else tool_name}")
        result = run_command(argv, cwd=out, timeout=600)
        (out / "ai").mkdir(parents=True, exist_ok=True)
        step_file = out / "ai" / f"step-{step_no}-{tool_name}.txt"
        step_body = (
            f"$ {util.format_cmd(argv)}\n# rc={result.rc} duration={result.duration_s:.2f}s\n"
            f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}\n"
        )
        step_file.write_text(step_body, encoding="utf-8", errors="replace")
        observation = f"exit_code: {result.rc}\nstdout (saved to ai/{step_file.name}):\n{result.stdout[:3000]}"
        if result.stderr.strip():
            observation += f"\nstderr:\n{result.stderr[:800]}"
        actions_log.append({
            "step": step_no, "tool": tool_name, "args": args, "why": str(action.get("why") or ""),
            "command": util.format_cmd(argv), "rc": result.rc,
            "duration_s": round(result.duration_s, 2), "output": f"ai/{step_file.name}",
            "status": "ok" if result.rc == 0 else "failed",
        })
        util.append_jsonl(trace_path, {"ts": util.utc_now(), **actions_log[-1]})
        if not allow_actions:
            pass
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": f"Observation:\n{observation}"})
        if len(actions_log) >= max_steps:
            messages.append({"role": "user", "content": "Action budget exhausted. Reply now with {\"action\":\"final\",\"answer\":\"...\"}."})

    if final_text:
        header = (
            f"<!-- bbkit AI brain | model: {cfg.model} | endpoint: {cfg.resolved_base()} "
            f"| actions: {len(actions_log)} | ts: {util.utc_now()} -->\n\n"
        )
        text = header + final_text.rstrip() + "\n"
        if actions_log:
            text += "\n---\n\n### Follow-up actions the AI ran\n\n"
            for item in actions_log:
                text += f"- step {item['step']}: `{item.get('tool')}` — {item.get('status')} — `{item.get('output') or '-'}`\n"
        path = _write_feedback(out, text)
        engine = "llm"
    else:
        text = offline_feedback(meta, out)
        text += "\n---\n\n_Note: the LLM did not return a final answer in time, so the deterministic analysis is shown._\n"
        path = _write_feedback(out, text)
        engine = "offline-fallback"

    info = {
        "engine": engine,
        "model": cfg.model,
        "endpoint": cfg.resolved_base(),
        "actions": actions_log,
        "feedback": str(path),
    }
    _record_ai_meta(out, meta, info)
    util.audit("ai", run_dir=str(out), engine=engine, model=cfg.model, actions=len(actions_log))
    echo(f"feedback: {path}")
    return {"engine": engine, "feedback_path": str(path), "actions": actions_log, "text": path.read_text(encoding="utf-8")}
