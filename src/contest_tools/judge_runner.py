"""Bound an individual generated checker run, including when invoked by oj."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ERROR_MARKER = "CT_JUDGE_ERROR"


def run(script: Path, files: list[str]) -> int:
    try:
        # Keep workspace files and provider credentials out of the default execution context.
        with TemporaryDirectory(prefix="ct-spj-") as tmp:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(script.resolve()), *files],
                cwd=tmp,
                env={},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=5,
            )
    except (OSError, subprocess.TimeoutExpired):
        return 2
    if proc.returncode not in (0, 1) or b"Traceback (most recent call last)" in proc.stderr:
        return 2
    return proc.returncode


if __name__ == "__main__":
    status = run(Path(sys.argv[1]), sys.argv[2:])
    if status == 2:
        print(ERROR_MARKER, file=sys.stderr)
    sys.exit(status)


def check(script: Path, data: str, output: str, expected: str) -> bool:
    """Adapt the three-file special judge to cplib's is_accepted callback."""
    with TemporaryDirectory(prefix="ct-spj-inputs-") as tmp:
        files = [Path(tmp) / name for name in ("input", "output", "expected")]
        for file, text in zip(files, (data, output, expected)):
            file.write_text(text, encoding="utf-8")
        status = run(script, list(map(str, files)))
    if status == 2:
        raise RuntimeError("spj.py crashed or timed out")
    return status == 0
