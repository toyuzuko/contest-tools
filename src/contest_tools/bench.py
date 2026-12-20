"""Local wall time and per-process peak RSS, including interpreter startup."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from contest_tools import cases, safety
from contest_tools.workspace import require_task_dir


def bench(args):
    try:
        from cplib.tools.benchmark import BenchmarkTarget, benchmark
    except ImportError as exc:
        raise SystemExit(f"Update ../cplib to use benchmarks: {exc}") from None
    task = require_task_dir(Path.cwd(), None)
    if args.repeat < 1 or args.timeout <= 0:
        raise SystemExit("repeat and timeout must be positive")
    files = cases.inputs(task, args.suite)
    interpreters = {platform.python_implementation(): sys.executable}
    # Search outside the active venv too, where python3 may just be a PyPy alias.
    for executable in (
        shutil.which("pypy3"),
        shutil.which("python3"),
        shutil.which("python3", path=os.defpath),
    ):
        if executable and executable not in interpreters.values():
            probe = subprocess.run(
                [executable, "-c", "import platform;print(platform.python_implementation())"],
                text=True,
                capture_output=True,
            )
            if probe.returncode == 0 and probe.stdout.strip() in ("CPython", "PyPy"):
                interpreters.setdefault(probe.stdout.strip(), executable)
    print(f"Inputs {len(files)}, repeat {args.repeat} (per process, including startup)")
    targets = []
    for script in args.scripts:
        path = (task / script).resolve()
        if not path.is_file():
            raise SystemExit(f"Script not found: {script}")
        safety.guard_script(args, task, path)
        targets.extend(BenchmarkTarget(str(path), executable) for executable in interpreters.values())
    names = {path: name for name, path in interpreters.items()}
    failed = False
    print("UNCHECKED: execution measurements only")
    for report in benchmark(targets, files, repeat=args.repeat, timeout=args.timeout):
        label = f"{names[report.target.python_executable]} {Path(report.target.solution).name}"
        if report.successes != len(report.trials):
            failed = True
            for trial in report.trials:
                if trial.verdict.name != "UNCHECKED":
                    print(f"{label}: {trial.verdict.name} {trial.input_path.name} {trial.diagnostic or ''}")
        if report.successes:
            rss = report.peak_rss_bytes
            memory = f"{rss / 1024**2:.1f} MiB" if rss is not None else "unavailable"
            print(
                f"{label}: median {report.median*1000:.2f} ms  min {report.minimum*1000:.2f} ms  "
                f"mean {report.mean*1000:.2f} ms  p95 {report.percentiles[95]*1000:.2f} ms  "
                f"max {report.maximum*1000:.2f} ms  peak RSS {memory}"
            )
    return int(failed)
