from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import __version__, ai, catalog, util
from .platform import detect


def _on_path(directory: Path) -> bool:
    parts = [os.path.normcase(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return os.path.normcase(str(directory)) in parts


def collect() -> dict:
    info = detect()
    installed, missing = [], []
    for tool in catalog.TOOLS:
        path = util.which_tool(tool.name)
        if path:
            installed.append({"name": tool.name, "category": tool.category, "path": path})
        else:
            missing.append({"name": tool.name, "category": tool.category})
    ai_ok, ai_detail = ai.quick_check()
    shadowed = []
    for name in catalog.SHADOW_RISK:
        raw = shutil.which(name)
        if raw and catalog.is_shadowed(name, raw):
            shadowed.append({"name": name, "path": raw})
    return {
        "bbkit": __version__,
        "shadowed": shadowed,
        "platform": info.to_dict(),
        "python": {"executable": sys.executable, "version": info.python_version},
        "paths": {
            "home": str(util.bbkit_home()),
            "bin": str(util.bin_dir()),
            "venv": str(util.venv_dir()),
            "managed_on_path": _on_path(util.bin_dir()),
            "venv_on_path": _on_path(util.venv_scripts_dir()),
        },
        "helpers": {
            "go": bool(info.helpers.get("go")),
            "cargo": bool(info.helpers.get("cargo")),
            "pipx": bool(info.helpers.get("pipx")),
            "git": bool(info.helpers.get("git")),
            "curl": bool(info.helpers.get("curl")),
            "sudo": bool(info.helpers.get("sudo")),
        },
        "package_managers": sorted(info.managers),
        "tools": {
            "installed": installed,
            "missing": missing,
            "total": len(catalog.TOOLS),
        },
        "ai": {"ok": ai_ok, "detail": ai_detail},
    }


def render(data: dict) -> str:
    style = util.Style()
    info = data["platform"]
    lines = []
    lines.append(style.bold(f"bbkit {data['bbkit']} doctor"))
    lines.append("")
    lines.append(f"platform : {info['os']}/{info['family']}/{info['arch']} ({info['machine']})")
    if info.get("is_termux"):
        lines.append("           Termux detected — use scripts/bootstrap-termux.sh")
    if info.get("is_ish"):
        lines.append("           iSH detected — Go tools are not available; use a Linux box/VPS for full scans")
    lines.append(f"python   : {data['python']['version']} ({data['python']['executable']})")
    managers = ", ".join(data["package_managers"]) or "none"
    lines.append(f"managers : {managers}")
    helpers = ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in data["helpers"].items())
    lines.append(f"helpers  : {helpers}")
    lines.append("")
    lines.append(f"home     : {data['paths']['home']}")
    lines.append(f"bin      : {data['paths']['bin']} (on PATH: {'yes' if data['paths']['managed_on_path'] else 'no'})")
    lines.append(f"venv     : {data['paths']['venv']} (on PATH: {'yes' if data['paths']['venv_on_path'] else 'no'})")
    if not (data["paths"]["managed_on_path"] and data["paths"]["venv_on_path"]):
        lines.append(style.yellow("           run `bb env` and add the directories to PATH, or run scripts/install.sh"))
    lines.append("")
    for item in data.get("shadowed", []):
        lines.append(
            style.yellow(
                f"warning  : {item['name']} on PATH ({item['path']}) is the wrong binary (shadow) — "
                f"ignored; `bb install {item['name']}` puts the real one in {data['paths']['bin']}"
            )
        )
    tools = data["tools"]
    lines.append(f"tools    : {len(tools['installed'])}/{tools['total']} installed — {len(tools['missing'])} missing")
    if tools["missing"]:
        by_cat = {}
        for item in tools["missing"]:
            by_cat.setdefault(item["category"], []).append(item["name"])
        for cat in catalog.CATEGORY_ORDER:
            if cat in by_cat:
                lines.append(f"           {cat:8s}: {', '.join(by_cat[cat])}")
        lines.append("           install with: bb install --all   (or bb install --category <cat>)")
    lines.append("")
    ai_ok = data["ai"]["ok"]
    color = style.green if ai_ok else style.yellow
    lines.append(f"AI brain : {color('ready' if ai_ok else 'offline (deterministic analyzer will be used)')} — {data['ai']['detail']}")
    if not ai_ok:
        lines.append("           local LLM: `ollama serve` or `llama-server -m <model>.gguf --port 8080` then")
        lines.append("           export BBKIT_AI_BASE_URL=http://127.0.0.1:11434/v1 BBKIT_AI_MODEL=<model>")
    return "\n".join(lines)
