"""Local wall time and per-process peak RSS, including interpreter startup."""

from __future__ import annotations

import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

from contest_tools import cases, safety
from contest_tools.workspace import require_task_dir

# Collect RSS in a fresh parent per run so that previous children cannot
# inflate ru_maxrss. Keep the target process and its imports unmodified.
_MEASURE = """
import resource, subprocess, sys, time
start = time.perf_counter()
try:
    result = subprocess.run(sys.argv[1:3], stdout=subprocess.DEVNULL, timeout=float(sys.argv[3]))
except subprocess.TimeoutExpired:
    sys.exit(124)
if result.returncode:
    sys.exit(1)
print(time.perf_counter()-start, resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
"""


def measure(command, file, timeout):
    start = time.perf_counter()
    with file.open("rb") as stream:
        if sys.platform == "win32":
            subprocess.run(command, stdin=stream, stdout=subprocess.DEVNULL, timeout=timeout, check=True)
            return time.perf_counter() - start, 0
        run = subprocess.run(
            [sys.executable, "-c", _MEASURE, *command, str(timeout)],
            stdin=stream,
            stdout=subprocess.PIPE,
            text=True,
            check=True,
        )
    elapsed, rss = run.stdout.split()
    return float(elapsed), int(rss) / (1024**2 if sys.platform == "darwin" else 1024)


def bench(args):
    task = require_task_dir(Path.cwd(), None)
    if args.repeat < 1 or args.timeout <= 0:
        raise SystemExit("repeat and timeout must be positive")
    files = cases.inputs(task, args.suite)
    interpreters = {platform.python_implementation(): sys.executable}
    # Search outside the active venv too, where python3 may just be a PyPy alias.
    for executable in (shutil.which("pypy3"), shutil.which("python3"), shutil.which("python3", path=os.defpath)):
        if executable and executable not in interpreters.values():
            probe = subprocess.run(
                [executable, "-c", "import platform;print(platform.python_implementation())"],
                text=True,
                capture_output=True,
            )
            if probe.returncode == 0 and probe.stdout.strip() in ("CPython", "PyPy"):
                interpreters.setdefault(probe.stdout.strip(), executable)
    print(f"Inputs {len(files)}, repeat {args.repeat} (per process, including startup)")
    failed = False
    for script in args.scripts:
        path = (task / script).resolve()
        if not path.is_file():
            raise SystemExit(f"Script not found: {script}")
        safety.guard_script(args, task, path)
        for name, executable in interpreters.items():
            try:
                samples = [
                    measure([executable, str(path)], file, args.timeout) for file in files for _ in range(args.repeat)
                ]
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                failed = True
                print(f"{name} {script}: failed or timed out ({getattr(exc, 'returncode', 'timeout')})")
                continue
            times, rss = zip(*samples)
            memory = f"{max(rss):.1f} MiB" if max(rss) else "unavailable"
            print(
                f"{name} {script}: median {statistics.median(times)*1000:.2f} ms  "
                f"max {max(times)*1000:.2f} ms  peak RSS {memory}"
            )
    return int(failed)
