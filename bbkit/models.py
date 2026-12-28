from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import util
from .platform import PlatformInfo, detect

LLAMA_RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30"

MODELS = [
    {
        "id": "qwen2.5-coder-1.5b",
        "name": "Qwen2.5-Coder 1.5B Instruct",
        "quant": "Q4_K_M",
        "size_bytes": 1117320768,
        "size_label": "1.1 GB",
        "ram": "~2-3 GB",
        "recommended": True,
        "url": "https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/main/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
        "filename": "qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
    },
    {
        "id": "qwen2.5-coder-3b",
        "name": "Qwen2.5-Coder 3B Instruct",
        "quant": "Q4_K_M",
        "size_bytes": 2104932800,
        "size_label": "2.1 GB",
        "ram": "~3-5 GB",
        "recommended": False,
        "url": "https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF/resolve/main/qwen2.5-coder-3b-instruct-q4_k_m.gguf",
        "filename": "qwen2.5-coder-3b-instruct-q4_k_m.gguf",
    },
    {
        "id": "qwen2.5-coder-7b",
        "name": "Qwen2.5-Coder 7B Instruct",
        "quant": "Q4_K_M",
        "size_bytes": 4683073536,
        "size_label": "4.7 GB",
        "ram": "~6-9 GB",
        "recommended": False,
        "url": "https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF/resolve/main/qwen2.5-coder-7b-instruct-q4_k_m.gguf",
        "filename": "qwen2.5-coder-7b-instruct-q4_k_m.gguf",
    },
]

MODEL_MAP = {m["id"]: m for m in MODELS}

LLAMA_PATTERNS = {
    ("linux", "amd64"): r"^llama-b\d+-bin-ubuntu-x64\.tar\.gz$",
    ("linux", "arm64"): r"^llama-b\d+-bin-ubuntu-arm64\.tar\.gz$",
    ("macos", "arm64"): r"^llama-b\d+-bin-macos-arm64\.tar\.gz$",
    ("windows", "amd64"): r"^llama-b\d+-bin-win-cpu-x64\.zip$",
    ("windows", "arm64"): r"^llama-b\d+-bin-win-cpu-arm64\.zip$",
    ("android", "arm64"): r"^llama-b\d+-bin-android-arm64\.tar\.gz$",
}

SERVER_ALIAS = "bbkit-local"
DEFAULT_PORT = 8080
DEFAULT_CTX = 8192


class ModelsError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

def models_dir() -> Path:
    return util.bbkit_home() / "models"


def llama_root() -> Path:
    return util.bbkit_home() / "llama"


def server_filename() -> str:
    return "llama-server.exe" if os.name == "nt" else "llama-server"


def find_server() -> str | None:
    root = llama_root()
    if not root.is_dir():
        return None
    wanted = server_filename()
    candidates = []
    for path in root.rglob(wanted):
        if path.is_file() and (os.name == "nt" or os.access(path, os.X_OK)):
            candidates.append(path)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(candidates[0])


def model_path(model_id: str) -> Path:
    model = MODEL_MAP.get(model_id)
    if not model:
        raise ModelsError(f"unknown model {model_id!r}; available: {', '.join(MODEL_MAP)}")
    return models_dir() / model["filename"]


def model_downloaded(model_id: str) -> bool:
    path = model_path(model_id)
    model = MODEL_MAP[model_id]
    try:
        return path.is_file() and path.stat().st_size >= int(model["size_bytes"] * 0.99)
    except OSError:
        return False


def list_models() -> list:
    rows = []
    for model in MODELS:
        path = model_path(model["id"])
        size = path.stat().st_size if path.is_file() else 0
        rows.append({
            **{k: model[k] for k in ("id", "name", "quant", "size_label", "ram", "recommended")},
            "size_bytes": model["size_bytes"],
            "path": str(path),
            "downloaded": model_downloaded(model["id"]),
            "downloaded_bytes": size,
        })
    return rows


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #

def _github_json(url: str):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "bbkit"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        raise ModelsError(f"GitHub API error: HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ModelsError(f"cannot reach GitHub: {exc}") from exc


def _download(url: str, dest: Path, progress=None, expected: int | None = None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    existing = tmp.stat().st_size if tmp.is_file() else 0
    headers = {"User-Agent": "bbkit"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and existing:
            tmp.replace(dest)
            return dest
        raise ModelsError(f"download failed: HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ModelsError(f"download failed: {exc}") from exc
    with resp:
        status = getattr(resp, "status", 200)
        content_length = int(resp.headers.get("Content-Length") or 0)
        if existing and status != 206:
            existing = 0
        total = (content_length + existing) if content_length else (expected or 0)
        mode = "ab" if existing and status == 206 else "wb"
        done = existing if mode == "ab" else 0
        if progress:
            progress(done, total)
        with tmp.open(mode) as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    tmp.replace(dest)
    return dest


def _validate_member(name: str, root: Path) -> Path:
    target = (root / name).resolve()
    root_resolved = root.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ModelsError(f"refusing unsafe archive path: {name}")
    return target


def safe_extract(archive: Path, dest: Path) -> None:
    """Extract zip/tar archives with path-traversal protection; skips links."""
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                target = _validate_member(info.filename, dest)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out)
        return
    if name.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar")):
        mode = "r:gz" if name.endswith((".tar.gz", ".tgz")) else ("r:xz" if name.endswith(".tar.xz") else ("r:bz2" if name.endswith(".tar.bz2") else "r:"))
        with tarfile.open(archive, mode) as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                target = _validate_member(member.name, dest)
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, target.open("wb") as out:
                    shutil.copyfileobj(src, out)
        return
    raise ModelsError(f"unsupported archive type: {archive.name}")


# --------------------------------------------------------------------------- #
# llama.cpp runtime
# --------------------------------------------------------------------------- #

def asset_pattern_for(info: PlatformInfo) -> str | None:
    return LLAMA_PATTERNS.get((info.os, info.arch))


def resolve_llama_asset(info: PlatformInfo | None = None) -> dict:
    info = info or detect()
    pattern = asset_pattern_for(info)
    if not pattern:
        raise ModelsError(f"no prebuilt llama.cpp runtime for {info.label}")
    releases = _github_json(LLAMA_RELEASES_API)
    if isinstance(releases, dict):
        releases = [releases]
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            if re.match(pattern, asset.get("name", "")):
                return {
                    "tag": release.get("tag_name", "unknown"),
                    "name": asset["name"],
                    "url": asset["browser_download_url"],
                    "size": int(asset.get("size") or 0),
                }
    raise ModelsError(f"no llama.cpp release asset matching {pattern} on {info.label}")


def select_llama_asset(releases: list, info: PlatformInfo) -> dict | None:
    pattern = asset_pattern_for(info)
    if not pattern:
        return None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            if re.match(pattern, asset.get("name", "")):
                return {
                    "tag": release.get("tag_name", "unknown"),
                    "name": asset["name"],
                    "url": asset["browser_download_url"],
                    "size": int(asset.get("size") or 0),
                }
    return None


def download_runtime(info: PlatformInfo | None = None, progress=None, force: bool = False) -> dict:
    info = info or detect()
    existing = find_server()
    if existing and not force:
        return {"server": existing, "downloaded": False}
    asset = resolve_llama_asset(info)
    dest = llama_root() / str(asset["tag"])
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / asset["name"]
    if not archive.is_file() or archive.stat().st_size != asset["size"]:
        if progress and asset["size"]:
            progress(0, asset["size"])
        _download(asset["url"], archive, progress=progress, expected=asset["size"])
    safe_extract(archive, dest)
    try:
        archive.unlink()
    except OSError:
        pass
    server = None
    for path in dest.rglob(server_filename()):
        if path.is_file():
            server = path
            break
    if not server:
        raise ModelsError(f"llama.cpp archive {asset['name']} did not contain {server_filename()}")
    if os.name != "nt":
        for candidate in [server, *dest.rglob("*.so*")]:
            if candidate.is_file():
                try:
                    candidate.chmod(candidate.stat().st_mode | 0o755)
                except OSError:
                    pass
    return {"server": str(server), "tag": asset["tag"], "asset": asset["name"], "downloaded": True}


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

def download_model(model_id: str, progress=None) -> dict:
    model = MODEL_MAP.get(model_id)
    if not model:
        raise ModelsError(f"unknown model {model_id!r}; available: {', '.join(MODEL_MAP)}")
    dest = model_path(model_id)
    expected = int(model["size_bytes"])
    if dest.is_file() and dest.stat().st_size >= int(expected * 0.99):
        if progress:
            progress(dest.stat().st_size, expected)
        return {"path": str(dest), "model": model_id, "downloaded": True, "skipped": True}
    _download(model["url"], dest, progress=progress, expected=expected)
    if not dest.is_file() or dest.stat().st_size < int(expected * 0.99):
        raise ModelsError(f"model download incomplete: {dest}")
    return {"path": str(dest), "model": model_id, "downloaded": True, "skipped": False}


# --------------------------------------------------------------------------- #
# Local llama-server management
# --------------------------------------------------------------------------- #

class LlamaServer:
    def __init__(self, port: int = DEFAULT_PORT):
        self.port = port

    @property
    def state_file(self) -> Path:
        return llama_root() / "server.json"

    @property
    def log_file(self) -> Path:
        return llama_root() / "server.log"

    def _read_state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _pid_alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        if os.name == "nt":
            try:
                import ctypes

                handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
                if not handle:
                    return False
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            except Exception:
                return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def status(self) -> dict:
        state = self._read_state()
        pid = int(state.get("pid") or 0)
        running = self._pid_alive(pid)
        return {
            "running": running,
            "pid": pid if running else None,
            "port": int(state.get("port") or self.port),
            "model": state.get("model", ""),
            "model_path": state.get("model_path", ""),
            "binary": state.get("binary", ""),
            "url": f"http://127.0.0.1:{int(state.get('port') or self.port)}/v1",
            "log": str(self.log_file),
        }

    def ai_config(self):
        from . import ai

        state = self.status()
        if not state["running"]:
            return None
        return ai.AIConfig(base_url=state["url"], api_key="local", model=SERVER_ALIAS, timeout=300, temperature=0.2)

    def start(self, model_id: str = "qwen2.5-coder-1.5b", port: int | None = None, ctx: int = DEFAULT_CTX, progress=None) -> dict:
        status = self.status()
        if status["running"]:
            if progress:
                progress(1, 1)
            return {**status, "started": False}
        port = int(port or self.port)
        info = detect()
        server = find_server()
        if not server:
            if progress:
                progress(0, 1)
            server = download_runtime(info, progress=progress)["server"]
        if not model_downloaded(model_id):
            download_model(model_id, progress=progress)
        model_file = model_path(model_id)
        llama_root().mkdir(parents=True, exist_ok=True)
        args = [
            server, "-m", str(model_file), "--host", "127.0.0.1", "--port", str(port),
            "-c", str(ctx), "--alias", SERVER_ALIAS,
        ]
        creation = 0
        if os.name == "nt":
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        log_handle = self.log_file.open("ab")
        try:
            proc = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=log_handle, stderr=subprocess.STDOUT,
                cwd=str(llama_root()), creationflags=creation,
            )
        except OSError as exc:
            log_handle.close()
            raise ModelsError(f"could not start llama-server: {exc}") from exc
        state = {
            "pid": proc.pid, "port": port, "model": model_id,
            "model_path": str(model_file), "binary": server,
            "started_at": util.utc_now(),
        }
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
        from . import ai

        cfg = ai.AIConfig(base_url=f"http://127.0.0.1:{port}/v1", api_key="local", model=SERVER_ALIAS, timeout=3)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                tail = self._log_tail()
                raise ModelsError(f"llama-server exited early (code {proc.returncode}).\n{tail}")
            try:
                ai.list_models(cfg)
                result = self.status()
                result["started"] = True
                return result
            except ai.AIError:
                time.sleep(0.5)
        raise ModelsError(f"llama-server did not become ready in time. See {self.log_file}")

    def _log_tail(self, limit: int = 1200) -> str:
        try:
            data = self.log_file.read_text(encoding="utf-8", errors="replace")
            return data[-limit:]
        except OSError:
            return ""

    def stop(self) -> dict:
        state = self._read_state()
        pid = int(state.get("pid") or 0)
        stopped = False
        if self._pid_alive(pid):
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                else:
                    os.kill(pid, signal.SIGTERM)
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline and self._pid_alive(pid):
                        time.sleep(0.2)
                    if self._pid_alive(pid):
                        os.kill(pid, signal.SIGKILL)
                stopped = True
            except OSError:
                pass
        try:
            self.state_file.unlink()
        except OSError:
            pass
        return {"running": False, "stopped": stopped}
