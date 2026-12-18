"""File-based test suites and cplib counterexamples."""

from __future__ import annotations

import ast
import re
import runpy
import subprocess
import sys
import time
from contextlib import chdir
from pathlib import Path

from contest_tools import safety
from contest_tools.workspace import require_task_dir, write_json


def inputs(task, suite):
    pattern = {"samples": "sample-*", "custom": "custom-*"}.get(suite, "*")
    paths = sorted((task / "test").glob(pattern + ".in"))
    if not paths:
        raise SystemExit(f"No {suite} inputs found in {task / 'test'}")
    return paths


def select_tests(task, args):
    if getattr(args, "suite", "all") == "all":
        return []
    paths = [args.case_path] if args.suite == "single" else inputs(task, args.suite)
    result = []
    for path in paths:
        output = path.with_suffix(".out")
        if not output.is_file() and not args.judge_command:
            raise SystemExit(f"Missing expected output: {output}")
        result.append(str(path))
        if output.is_file():
            result.append(str(output))
    return result


def watch(args, run):
    if args.submit or args.watch or args.ahc or args.interactive_judge:
        raise SystemExit("--on-save only supports local batch tests without --submit or --watch")
    path = Path(args.script).resolve()
    args.on_save = False
    args.copy = False
    print(f"Watching {path} (Ctrl+C to stop)")
    previous = None
    try:
        while True:
            if path.is_file():
                stat = path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
                if stamp != previous:
                    previous = stamp
                    try:
                        run(args)
                    except (subprocess.CalledProcessError, SystemExit, OSError) as exc:
                        print(f"Test failed: {exc}", file=sys.stderr)
            time.sleep(0.3)
    except KeyboardInterrupt:
        return 0


def add(task, data, expected):
    folder = task / "test"
    folder.mkdir(exist_ok=True)
    number = 1 + max((int(p.stem[7:]) for p in folder.glob("custom-*.*") if p.stem[7:].isdecimal()), default=0)
    path = folder / f"custom-{number:03}.in"
    path.write_text(data)
    path.with_suffix(".out").write_text(expected)
    print(f"Added case {number}: {path}")


def multiline(label):
    print(f"{label} (end with a single '.' on its own line)")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            raise SystemExit("Incomplete case, cancelled") from None
        if line == ".":
            return "".join(lines)
        lines.append(line + "\n")


def command_case(args, *, run):
    task = require_task_dir(Path.cwd(), args.task_dir)
    if args.action == "add":
        data = args.input.read_text() if args.input else multiline("Input")
        expected = args.expected.read_text() if args.expected else multiline("Expected output")
        add(task, data, expected)
    elif args.action == "list":
        for path in sorted((task / "test").glob("custom-*.in")):
            print(path.stem[7:], path.name, "paired" if path.with_suffix(".out").exists() else "missing output")
    else:
        if args.number is None or args.number < 1:
            raise SystemExit("provide a positive custom case number")
        path = task / f"test/custom-{args.number:03}.in"
        if not path.is_file():
            raise SystemExit(f"Unknown custom case: {args.number}")
        if args.action == "delete":
            path.unlink()
            path.with_suffix(".out").unlink(missing_ok=True)
        else:
            with chdir(task):
                return run(path, args)
    return 0


def configured_seed(tester):
    # Don't import a custom tester a second time just to read its seed.
    try:
        tree = ast.parse(tester.read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "CONFIG" for t in node.targets
            ):
                if isinstance(node.value, ast.Call):
                    return next((ast.literal_eval(k.value) for k in node.value.keywords if k.arg == "random_seed"), 0)
                return ast.literal_eval(node.value).get("random_seed", 0)
    except (SyntaxError, ValueError, AttributeError):
        pass
    return None


def log_files(task):
    return {p: p.stat().st_mtime_ns for p in (task / "log").glob("case_*.log")}


def collect(task, previous, seed):
    for file, mtime in sorted(log_files(task).items()):
        if previous.get(file) == mtime:
            continue
        text = file.read_text()
        match = re.match(r"Case #(\d+)\nExecution time: .*?\nResult: (WA|RE|TLE)\n", text)
        if not match:
            continue
        case, status = match.groups()
        root = safety.local(task) / "failures"
        root.mkdir(exist_ok=True)
        number = 1 + max((int(p.name) for p in root.iterdir() if p.name.isdecimal()), default=0)
        folder = root / f"{number:03}"
        folder.mkdir()
        (folder / "case.log").write_text(text)
        write_json(folder / "info.json", dict(seed=seed, case=int(case), status=status))
        # cplib logs concatenate segments without an extra newline.
        parts = re.split(r"\[(input|expected|output|error)\]\n", text[match.end() :].removesuffix("\n"))
        for key, value in zip(parts[1::2], parts[2::2]):
            (folder / f"{key}.txt").write_text(value)
        print(f"Saved failure {number} ({status}, seed={seed}, case={case})")


def candidates(data):
    lines = data.splitlines(keepends=True)
    for i in reversed(range(len(lines))):
        yield "".join(lines[:i] + lines[i + 1 :])
    for match in re.finditer(r"(?<!\S)-?\d+(?!\S)", data):
        n = int(match[0])
        for value in (0, 1, n // 2):
            if abs(value) < abs(n):
                yield data[: match.start()] + str(value) + data[match.end() :]


def failure(args):
    task = require_task_dir(Path.cwd(), args.task_dir)
    if not args.script or not args.script.isdecimal():
        raise SystemExit("provide the saved failure number")
    folder = task / f".ct-local/failures/{int(args.script):03}"
    info = safety.read_state(folder / "info.json")
    if not info or not (folder / "input.txt").is_file():
        raise SystemExit("No saved non-interactive input for that failure")
    source = folder / "input.txt"
    expected_path = folder / "expected.txt"
    if (folder / "reduced.in").is_file():
        source, expected_path = folder / "reduced.in", folder / "reduced.out"
    data = source.read_text()
    expected = expected_path.read_text() if expected_path.exists() else None
    if args.action == "promote":
        if expected is None:
            raise SystemExit("Cannot promote without expected output")
        add(task, data, expected)
        return 0
    safety.guard_script(args, task, task / "main.py")
    with chdir(task):
        judge = runpy.run_path("judge.py") if Path("judge.py").exists() else {}

        def verdict(inp, answer):
            try:
                proc = subprocess.run(
                    [sys.executable, "main.py"], input=inp, capture_output=True, text=True, timeout=args.timeout or 2
                )
            except subprocess.TimeoutExpired:
                return "TLE"
            if proc.returncode:
                return "RE"
            if answer is None:
                if "is_valid" not in judge:
                    raise SystemExit("Missing expected output or judge.is_valid")
                ok = judge["is_valid"](inp, proc.stdout)
            elif "is_accepted" in judge:
                ok = judge["is_accepted"](inp, proc.stdout, answer)
            else:
                ok = proc.stdout == answer
            return "AC" if ok else "WA"

        current = verdict(data, expected)
        print(f"seed={info['seed']} case={info['case']} {current}")
        if args.action == "replay":
            return int(current != "AC")
        if current != info["status"]:
            raise SystemExit("Original failure no longer reproduced")
        generator = runpy.run_path("generator.py") if Path("generator.py").exists() else {}
        valid = generator.get("is_valid_input")
        if not valid or not Path("naive.py").is_file() or expected is None:
            raise SystemExit("Shrink requires generator.is_valid_input(data), naive.solve(data) and expected output")
        solve = runpy.run_path("naive.py").get("solve")
        if not solve or not valid(data) or solve(data) != expected:
            raise SystemExit("Verify generator.is_valid_input and naive.solve on the saved case")
        budget = 100
        while budget:
            for candidate in candidates(data):
                budget -= 1
                if valid(candidate):
                    answer = solve(candidate)
                    if verdict(candidate, answer) == current:
                        data, expected = candidate, answer
                        break
                if not budget:
                    break
            else:
                break
        (folder / "reduced.in").write_text(data)
        (folder / "reduced.out").write_text(expected)
        print(f"Saved {folder / 'reduced.in'} ({len(data)} characters). Original retained.")
    return 0
