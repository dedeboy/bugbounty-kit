from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import util

HOST_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))*\.?$",
    re.IGNORECASE,
)


def is_valid_host(host: str) -> bool:
    candidate = (host or "").lower().rstrip(".")
    if not candidate:
        return False
    try:
        ipaddress.ip_address(candidate)
        return True
    except ValueError:
        return bool(HOST_RE.match(candidate))


def is_valid_target(target: str) -> bool:
    if not target:
        return False
    if target.startswith("-") or any(ch in target for ch in "/\\*") or any(ch.isspace() for ch in target):
        return False
    return is_valid_host(target)


def normalize_entry(line: str):
    raw = line.strip()
    if not raw or raw.startswith("#"):
        return None
    raw = raw.split("#", 1)[0].strip()
    if not raw:
        return None
    raw = raw.split()[0]
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    raw = raw.split("/", 1)[0]
    if raw.count(":") == 1:
        raw = raw.split(":", 1)[0]
    raw = raw.lower().rstrip(".")
    return raw or None


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def valid_entry(entry: str) -> bool:
    if entry.startswith("*."):
        host = entry[2:]
        return "." in host and is_valid_host(host)
    if _is_ip(entry):
        return True
    return "." in entry and is_valid_host(entry)


@dataclass
class Scope:
    source: str
    entries: list = field(default_factory=list)
    invalid: list = field(default_factory=list)

    def allows(self, host: str) -> bool:
        target = (host or "").lower().rstrip(".")
        for entry in self.entries:
            if entry == target:
                return True
            if entry.startswith("*."):
                suffix = entry[1:]
                if target.endswith(suffix) and len(target) > len(suffix):
                    return True
        return False


def load_scope(path) -> Scope:
    scope_path = Path(path)
    text = scope_path.read_text(encoding="utf-8", errors="replace")
    scope = Scope(source=str(scope_path))
    for line in text.splitlines():
        entry = normalize_entry(line)
        if not entry:
            continue
        if valid_entry(entry):
            if entry not in scope.entries:
                scope.entries.append(entry)
        else:
            scope.invalid.append(entry)
    return scope


def default_scope_path():
    override = os.environ.get("BBKIT_SCOPE")
    if override:
        return Path(override).expanduser()
    return util.bbkit_home() / "scope.txt"


def resolve_scope(explicit=None) -> Scope | None:
    """Load the explicit scope file, else the default one if present. None if none exists."""
    path = Path(explicit).expanduser() if explicit else default_scope_path()
    if path.is_file():
        return load_scope(path)
    return None
