from __future__ import annotations

import json
import re
from pathlib import Path

from . import util

SEV_RE = re.compile(r"\[(critical|high|medium|low|info)\]", re.IGNORECASE)
SEVERITIES = ("critical", "high", "medium", "low", "info")


def read_lines(path: Path) -> list:
    try:
        return [ln.strip() for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    except OSError:
        return []


def count_lines(path: Path) -> int:
    return len(read_lines(path))


def nuclei_breakdown(lines: list) -> dict:
    counts = {sev: 0 for sev in SEVERITIES}
    for line in lines:
        match = SEV_RE.search(line)
        if match:
            counts[match.group(1).lower()] += 1
    return counts


def build_summary(meta: dict, out_dir) -> str:
    out = Path(out_dir)
    steps = meta.get("steps", [])
    counts = meta.get("counts", {})
    scope_info = meta.get("scope") or {}
    platform = meta.get("platform") or {}

    md = []
    md.append(f"# Recon summary — {meta.get('target', '?')}")
    md.append("")
    md.append(f"- **Target:** `{meta.get('target', '?')}`")
    md.append(f"- **Started:** {meta.get('started_at', '?')}")
    md.append(f"- **Finished:** {meta.get('finished_at', '?')}")
    md.append(f"- **Platform:** {platform.get('label') or platform.get('os', '?')}")
    md.append(f"- **Output dir:** `{out}`")
    if scope_info.get("source"):
        verdict = "target is inside scope" if scope_info.get("matched") else "WARNING: scope not matched (--force)"
        md.append(f"- **Scope:** `{scope_info['source']}` — {verdict}")
    else:
        md.append("- **Scope:** no scope file supplied — only run this on targets you are authorized to test")
    md.append("")

    md.append("## Counts")
    md.append("")
    md.append("| Artifact | Count | File |")
    md.append("|---|---:|---|")
    rows = [
        ("Subdomains", "subdomains", "subs.txt"),
        ("Resolved (dnsx)", "resolved", "resolved.txt"),
        ("Live HTTP services", "live", "live.txt"),
        ("Collected URLs", "urls", "urls.txt"),
        ("Nuclei findings", "nuclei", "nuclei.txt"),
    ]
    for label, key, filename in rows:
        if (out / filename).exists() or key in counts:
            md.append(f"| {label} | {counts.get(key, 0)} | `{filename}` |")
    md.append("")

    md.append("## Tool runs")
    md.append("")
    md.append("| Stage | Tool | Status | Lines | Time | Note |")
    md.append("|---|---|---|---:|---:|---|")
    for step in steps:
        note = (step.get("note") or "").replace("|", "/")
        md.append(
            f"| {step.get('stage', '?')} | {step.get('tool') or '-'} | {step.get('status', '?')} "
            f"| {step.get('lines', 0)} | {step.get('duration_s', 0):.1f}s | {note} |"
        )
    md.append("")

    nuclei_lines = read_lines(out / "nuclei.txt")
    if nuclei_lines:
        breakdown = nuclei_breakdown(nuclei_lines)
        md.append("## Nuclei findings")
        md.append("")
        md.append(" · ".join(f"**{sev}**: {breakdown[sev]}" for sev in SEVERITIES))
        md.append("")
        for line in nuclei_lines[:40]:
            md.append(f"- `{line[:300]}`")
        if len(nuclei_lines) > 40:
            md.append(f"- … and {len(nuclei_lines) - 40} more in `nuclei.txt`")
        md.append("")

    md.append("## Next steps")
    md.append("")
    md.append("- Run `bb ai <this-dir>` for the AI analyst's prioritized feedback (`AI-FEEDBACK.md`).")
    md.append("- Manually verify every automated finding — scanners produce false positives.")
    md.append("- Only test targets inside the program's published scope and rules.")
    md.append("")

    text = "\n".join(md)
    (out / "summary.md").write_text(text, encoding="utf-8")
    return text


def load_meta(run_dir) -> dict:
    meta_path = Path(run_dir) / "meta.json"
    return json.loads(meta_path.read_text(encoding="utf-8"))
