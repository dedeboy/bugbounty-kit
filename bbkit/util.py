from __future__ import annotations

import datetime as _dt
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def bbkit_home() -> Path:
    override = os.environ.get("BBKIT_HOME")
    return Path(override).expanduser() if override else Path.home() / ".bbkit"


def bin_dir() -> Path:
    return bbkit_home() / "bin"


def venv_dir() -> Path:
    return bbkit_home() / "venv"


def venv_scripts_dir() -> Path:
    return venv_dir() / ("Scripts" if os.name == "nt" else "bin")


def venv_python() -> Path:
    return venv_scripts_dir() / ("python.exe" if os.name == "nt" else "python")


def cargo_bin_dir() -> Path:
    return bbkit_home() / "cargo" / "bin"


def managed_dirs() -> list:
    return [bin_dir(), cargo_bin_dir(), venv_scripts_dir()]


def which_tool(name: str):
    suffixes = [".exe", ".cmd", ".bat", ""] if os.name == "nt" else [""]
    for directory in managed_dirs():
        for suffix in suffixes:
            candidate = directory / (name + suffix)
            if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
                return str(candidate)
    found = shutil.which(name)
    if found:
        from . import catalog

        if catalog.is_shadowed(name, found):
            return None
    return found


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp_slug() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def format_cmd(argv) -> str:
    argv = [str(a) for a in argv]
    if os.name == "nt":
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)


def append_jsonl(path: Path, record: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    except OSError:
        pass


def audit(event: str, **fields) -> None:
    record = {"ts": utc_now(), "event": event}
    record.update(fields)
    append_jsonl(bbkit_home() / "audit.jsonl", record)


class Style:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.enabled = bool(getattr(self.stream, "isatty", lambda: False)()) and not os.environ.get("NO_COLOR")

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, t: str) -> str:
        return self._wrap("1", t)

    def green(self, t: str) -> str:
        return self._wrap("32", t)

    def yellow(self, t: str) -> str:
        return self._wrap("33", t)

    def red(self, t: str) -> str:
        return self._wrap("31", t)

    def dim(self, t: str) -> str:
        return self._wrap("2", t)

    def cyan(self, t: str) -> str:
        return self._wrap("36", t)
