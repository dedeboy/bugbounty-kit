from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import catalog, util
from .platform import PlatformInfo

GOOS = {"linux": "linux", "macos": "darwin", "windows": "windows", "android": "linux"}
RELEASE_OSES = {"linux", "macos", "windows", "android"}
RELEASE_ARCHES = {"amd64", "arm64"}
SYSTEM_PREF = ("pkg", "apt", "dnf", "yum", "pacman", "apk", "brew", "winget", "scoop", "choco")
ROOT_MANAGERS = {"apt", "dnf", "yum", "pacman", "apk"}


class InstallerError(Exception):
    pass


@dataclass
class InstallPlan:
    tool: str
    action: str  # "install" | "skip"
    kind: str  # go|pip|cargo|system|release|installed|unavailable
    method: dict = field(default_factory=dict)
    detail: str = ""
    commands: list = field(default_factory=list)
    env: dict = field(default_factory=dict)
    download: bool = False


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _system_manager_ok(manager: str, info: PlatformInfo) -> bool:
    if manager not in info.managers:
        return False
    if info.os == "windows" or manager in ("brew", "pkg"):
        return True
    if _is_root():
        return True
    return bool(shutil.which("sudo"))


def capabilities(info: PlatformInfo) -> dict:
    return {
        "go": bool(shutil.which("go")),
        "pip": True,
        "cargo": bool(shutil.which("cargo")),
        "release": info.os in RELEASE_OSES and info.arch in RELEASE_ARCHES,
        "managers": dict(info.managers),
    }


def choose_method(tool: catalog.Tool, info: PlatformInfo, caps: dict):
    """Return (kind, method, detail) for the best usable install method, or None."""
    for method in tool.methods:
        kind = method["kind"]
        if kind == "go" and caps["go"]:
            return kind, method, "go install"
        if kind == "pip":
            return kind, method, "managed python venv"
        if kind == "cargo" and caps["cargo"]:
            return kind, method, "cargo install"
        if kind == "system":
            packages = method["packages"]
            for manager in SYSTEM_PREF:
                if manager in packages and _system_manager_ok(manager, info):
                    return kind, method, f"{manager} package {packages[manager]}"
        if kind == "release" and caps["release"]:
            return kind, method, f"github release {method['repo']}"
    return None


def _pip_commands(method: dict) -> list:
    return [[str(util.venv_python()), "-m", "pip", "install", "--upgrade", "--disable-pip-version-check", method["package"]]]


def build_system_cmd(manager: str, package: str) -> list:
    if manager == "pkg":
        cmd = ["pkg", "install", "-y", package]
    elif manager == "apt":
        cmd = ["apt-get", "install", "-y", "--no-install-recommends", package]
    elif manager in ("dnf", "yum"):
        cmd = [manager, "install", "-y", package]
    elif manager == "pacman":
        cmd = ["pacman", "-S", "--noconfirm", package]
    elif manager == "apk":
        cmd = ["apk", "add", "--no-cache", package]
    elif manager == "brew":
        cmd = ["brew", "install", package]
    elif manager == "winget":
        cmd = ["winget", "install", "-e", "--id", package, "--accept-source-agreements", "--accept-package-agreements"]
    elif manager == "scoop":
        cmd = ["scoop", "install", package]
    elif manager == "choco":
        cmd = ["choco", "install", "-y", package]
    else:
        raise InstallerError(f"unsupported package manager: {manager}")
    if manager in ROOT_MANAGERS and not _is_root():
        cmd = ["sudo", "-n"] + cmd
    return cmd


def plan_for(tool: catalog.Tool, info: PlatformInfo, caps: dict | None = None, ignore_installed: bool = False) -> InstallPlan:
    existing = util.which_tool(tool.name)
    if existing and not ignore_installed:
        return InstallPlan(tool.name, "skip", "installed", detail=existing)
    caps = caps or capabilities(info)
    chosen = choose_method(tool, info, caps)
    if not chosen:
        kinds = ", ".join(catalog.method_kinds(tool)) or "none"
        return InstallPlan(tool.name, "skip", "unavailable", detail=f"no usable method on {info.label} (candidates: {kinds})")
    kind, method, detail = chosen
    plan = InstallPlan(tool.name, "install", kind, method=method, detail=detail)
    if kind == "go":
        plan.env = {"GOBIN": str(util.bin_dir())}
        plan.commands = [[shutil.which("go") or "go", "install", method["path"]]]
    elif kind == "pip":
        plan.commands = _pip_commands(method)
    elif kind == "cargo":
        plan.env = {"CARGO_INSTALL_ROOT": str(util.bbkit_home() / "cargo")}
        plan.commands = [[shutil.which("cargo") or "cargo", "install", method["crate"]]]
    elif kind == "system":
        packages = method["packages"]
        for manager in SYSTEM_PREF:
            if manager in packages and _system_manager_ok(manager, info):
                plan.commands = [build_system_cmd(manager, packages[manager])]
                plan.detail = f"{manager}: {packages[manager]}"
                break
        if kind == "system" and not plan.commands:
            return InstallPlan(tool.name, "skip", "unavailable", detail=f"no usable system package manager on {info.label}")
    elif kind == "release":
        plan.download = True
    return plan


def ensure_venv() -> None:
    if util.venv_python().exists():
        return
    try:
        util.venv_dir().parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [sys.executable, "-m", "venv", str(util.venv_dir())],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallerError(f"could not create venv: {exc}") from exc
    if proc.returncode != 0:
        raise InstallerError(
            "could not create the managed python venv. Debian/Ubuntu: install the `python3-venv` package. "
            f"stderr: {(proc.stderr or '').strip()[-400:]}"
        )


def _latest_release(repo: str) -> dict:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "bbkit"})
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        raise InstallerError(f"GitHub API error for {repo}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise InstallerError(f"cannot reach GitHub for {repo}: {exc}") from exc


def select_asset(assets: list, template: str, goos: str, goarch: str):
    rx = catalog.asset_regex(template, goos, goarch)
    for asset in assets:
        if rx.match(asset.get("name", "")):
            return asset
    return None


def _extract_binary(archive: Path, binary: str) -> bytes:
    names = {binary, binary + ".exe"}
    text = archive.name.lower()
    if text.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.namelist():
                if Path(member).name in names:
                    return zf.read(member)
    elif text.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar")):
        mode = "r:gz" if text.endswith((".tar.gz", ".tgz")) else ("r:xz" if text.endswith(".tar.xz") else "r:")
        with tarfile.open(archive, mode) as tf:
            for member in tf.getmembers():
                if member.isfile() and Path(member.name).name in names:
                    handle = tf.extractfile(member)
                    if handle is not None:
                        return handle.read()
    raise InstallerError(f"binary {binary!r} not found inside {archive.name}")


def install_release(plan: InstallPlan, info: PlatformInfo, log=print) -> Path:
    method = plan.method
    binary = method.get("binary") or plan.tool
    goos = GOOS.get(info.os)
    if not goos:
        raise InstallerError(f"release downloads unsupported on {info.os}")
    release_data = _latest_release(method["repo"])
    asset = select_asset(release_data.get("assets", []), method["asset"], goos, info.arch)
    if not asset:
        available = ", ".join(a.get("name", "?") for a in release_data.get("assets", [])[:12])
        raise InstallerError(
            f"no release asset matching {method['asset']!r} for {goos}/{info.arch} "
            f"in {method['repo']} (available: {available})"
        )
    url = asset["browser_download_url"]
    log(f"download {asset['name']} ({asset.get('size', 0)} bytes)")
    req = urllib.request.Request(url, headers={"User-Agent": "bbkit"})
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://github.com/"):
        req.add_header("Authorization", f"Bearer {token}")
    with tempfile.TemporaryDirectory(prefix="bbkit-dl-") as tmp:
        archive = Path(tmp) / asset["name"]
        digest = hashlib.sha256()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, archive.open("wb") as out:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    out.write(chunk)
        except (urllib.error.URLError, OSError) as exc:
            raise InstallerError(f"download failed: {exc}") from exc
        data = _extract_binary(archive, binary)
    util.bin_dir().mkdir(parents=True, exist_ok=True)
    filename = binary + (".exe" if info.os == "windows" else "")
    target = util.bin_dir() / filename
    target.write_bytes(data)
    if info.os != "windows":
        target.chmod(0o755)
    log(f"saved {target} (sha256 {digest.hexdigest()[:16]}…)")
    return target


def execute_plan(plan: InstallPlan, info: PlatformInfo, dry_run: bool = False, log=print) -> dict:
    result = {"tool": plan.tool, "kind": plan.kind, "detail": plan.detail, "status": "", "error": ""}
    if plan.action == "skip":
        result["status"] = "unavailable" if plan.kind != "installed" else "installed"
        return result
    if dry_run:
        for argv in plan.commands:
            log("$ " + util.format_cmd(argv))
        if plan.download:
            template = plan.method["asset"]
            log(f"# download {plan.method['repo']} asset matching {template} ({GOOS.get(info.os)}/{info.arch})")
        result["status"] = "dry-run"
        return result
    try:
        if plan.kind == "pip":
            ensure_venv()
        env = os.environ.copy()
        env.update(plan.env)
        if plan.kind == "system":
            env.setdefault("DEBIAN_FRONTEND", "noninteractive")
        for argv in plan.commands:
            proc = subprocess.run(
                [str(a) for a in argv],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                timeout=1800,
            )
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip()[-600:]
                raise InstallerError(f"command failed ({proc.returncode}): {' '.join(map(str, argv))}\n{tail}")
        if plan.download:
            install_release(plan, info, log=log)
        found = util.which_tool(plan.tool)
        if not found:
            raise InstallerError(f"install finished but `{plan.tool}` is still not on PATH")
        result["status"] = "installed"
        result["detail"] = found
    except (InstallerError, subprocess.SubprocessError, OSError) as exc:
        result["status"] = "failed"
        result["error"] = str(exc)
    util.audit("install", tool=plan.tool, kind=plan.kind, status=result["status"], detail=result["detail"])
    return result


def update_plan(tool: catalog.Tool, info: PlatformInfo) -> InstallPlan:
    path = util.which_tool(tool.name)
    if not path:
        return InstallPlan(tool.name, "skip", "unavailable", detail="not installed")
    managed = any(Path(path).resolve().is_relative_to(d.resolve()) for d in util.managed_dirs() if d.exists())
    if not managed:
        return InstallPlan(tool.name, "skip", "unmanaged", detail=path)
    return plan_for(tool, info, ignore_installed=True)
