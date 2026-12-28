from __future__ import annotations

import os
import platform as _platform
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

ARCH_MAP = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "arm",
    "armv8l": "arm",
    "arm": "arm",
    "i386": "386",
    "i686": "386",
    "x86": "386",
}

PACKAGE_MANAGERS = ("pkg", "apt", "dnf", "yum", "pacman", "apk", "brew", "winget", "scoop", "choco")
HELPER_TOOLS = ("go", "pipx", "cargo", "git", "curl", "jq", "docker", "gem", "sudo")


def normalize_arch(machine: str) -> str:
    return ARCH_MAP.get((machine or "").lower(), (machine or "unknown").lower())


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _parse_os_release() -> dict:
    data = {}
    for line in _read("/etc/os-release").splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


@dataclass
class PlatformInfo:
    os: str
    arch: str
    machine: str
    family: str
    release: str
    package_manager: str | None
    is_wsl: bool
    is_termux: bool
    is_ish: bool
    managers: dict = field(default_factory=dict)
    helpers: dict = field(default_factory=dict)
    python: str = ""
    python_version: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def label(self) -> str:
        bits = [self.os, self.family, self.arch]
        if self.is_wsl:
            bits.append("wsl")
        return "/".join(bits)


def detect() -> PlatformInfo:
    machine = _platform.machine() or "unknown"
    arch = normalize_arch(machine)
    release = _platform.release() or ""
    proc_version = _read("/proc/version")
    os_release = _parse_os_release()

    termux = bool(os.environ.get("TERMUX_VERSION")) or "com.termux" in os.environ.get("PREFIX", "")
    ish = "ish" in release.lower() or "ish" in proc_version.lower().split()
    wsl = "microsoft" in proc_version.lower() or bool(os.environ.get("WSL_DISTRO_NAME"))
    android_app = any(k in os.environ for k in ("ANDROID_ARGUMENT", "ANDROID_PRIVATE", "ANDROID_BOOTLOGO"))

    sysname = sys.platform
    if sysname == "win32":
        os_name, family = "windows", "windows"
    elif sysname == "darwin":
        if machine.lower().startswith(("iphone", "ipad")) or "ios" in release.lower():
            os_name, family = "ios", "ios"
        else:
            os_name, family = "macos", "macos"
    else:
        distro_id = (os_release.get("ID") or "").lower()
        distro_like = (os_release.get("ID_LIKE") or "").lower()
        if termux:
            os_name, family = "android", "termux"
        elif android_app:
            os_name, family = "android", "android-app"
        elif ish:
            os_name, family = "ios", "ish"
        else:
            os_name = "android" if "android" in distro_id else "linux"
            known = {"debian", "ubuntu", "alpine", "fedora", "rhel", "centos", "rocky", "arch", "manjaro", "void", "mint", "kali"}
            family = distro_id if distro_id in known else (distro_like.split()[0] if distro_like else (distro_id or "linux"))

    managers = {}
    for manager in PACKAGE_MANAGERS:
        path = shutil.which(manager)
        if path:
            managers[manager] = path
    package_manager = next((m for m in PACKAGE_MANAGERS if m in managers), None)

    helpers = {}
    for helper in HELPER_TOOLS:
        helpers[helper] = shutil.which(helper)
    helpers["python"] = sys.executable

    return PlatformInfo(
        os=os_name,
        arch=arch,
        machine=machine,
        family=family,
        release=release,
        package_manager=package_manager,
        is_wsl=wsl,
        is_termux=termux,
        is_ish=ish,
        managers=managers,
        helpers=helpers,
        python=sys.executable,
        python_version=_platform.python_version(),
    )
