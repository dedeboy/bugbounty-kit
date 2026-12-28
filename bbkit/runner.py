from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass


@dataclass
class RunResult:
    argv: list
    rc: int
    stdout: str
    stderr: str
    duration_s: float


def run_command(argv, *, cwd=None, timeout=None, env=None, stdin_text=None, text=True):
    argv = [str(a) for a in argv]
    started = time.monotonic()
    try:
        if stdin_text is not None:
            proc = subprocess.run(
                argv,
                cwd=str(cwd) if cwd else None,
                input=stdin_text,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=text,
                errors="replace" if text else None,
                timeout=timeout,
                env=env,
            )
        else:
            proc = subprocess.run(
                argv,
                cwd=str(cwd) if cwd else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=text,
                errors="replace" if text else None,
                timeout=timeout,
                env=env,
            )
        duration = time.monotonic() - started
        return RunResult(argv, proc.returncode, proc.stdout or "", proc.stderr or "", duration)
    except FileNotFoundError:
        return RunResult(argv, 127, "", f"command not found: {argv[0]}", time.monotonic() - started)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return RunResult(argv, 124, out, err + f"\ntimeout after {timeout}s", time.monotonic() - started)
    except OSError as exc:
        return RunResult(argv, 126, "", str(exc), time.monotonic() - started)
