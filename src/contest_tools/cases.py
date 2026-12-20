"""File-based test suites and cplib counterexamples."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from contextlib import chdir
from pathlib import Path

from contest_tools import safety
from contest_tools.workspace import require_task_dir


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
    number = 1 + max(
        (int(p.stem[7:]) for p in folder.glob("custom-*.*") if p.stem[7:].isdecimal()), default=0
    )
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
            print(
                path.stem[7:], path.name, "paired" if path.with_suffix(".out").exists() else "missing output"
            )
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
    if not info:
        raise SystemExit("Unknown saved failure")
    from cplib.tools.tester import Tester, TesterError
    from contest_tools import testing

    config = info.get("replay", {})
    allowed = {"use_spj", *testing.REPLAY_OPTIONS, *testing.HELPER_PATHS}
    if (
        not isinstance(config, dict)
        or config.keys() - allowed
        or any(
            not isinstance(config[key], str)
            or Path(config[key]).name != config[key]
            or not config[key].endswith(".py")
            for key in testing.HELPER_PATHS
            if key in config
        )
    ):
        raise SystemExit("Invalid replay settings")
    if args.judge or args.compare or not args.auto_judge:
        config.pop("use_spj", None)
    config.update(testing.overrides(args))
    if info.get("mode") == "interactive" or info.get("status") == "GENERATOR_ERROR":
        if args.action != "replay" or info.get("case_seed") is None:
            raise SystemExit("This failure requires replay with a saved case seed")
        config.update(interactive=info.get("mode") == "interactive", random_seed=info["seed"])
        if info.get("mode") == "stress":
            config["mode"] = "stress"
        tester = Tester(**testing.configure(task, args, config))
        with testing.isolated_random():
            case = tester.run_case(info["case"], case_seed=info["case_seed"])
        print(testing.describe(case))
        return int(case.verdict.name != "AC")
    if not (folder / "input.txt").is_file():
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
    if expected is None and info.get("status") != "REFERENCE_ERROR":
        config["mode"] = "stress"
    tester = Tester(**testing.configure(task, args, config))
    if info.get("status") == "REFERENCE_ERROR":
        try:
            expected = tester.run_reference(data)
        except TesterError as exc:
            print(f"REFERENCE_ERROR: {exc}")
            return 1
    current = tester.run_input(data, expected_output=expected)
    print(f"seed={info['seed']} case={info['case']} {testing.describe(current)}")
    if args.action == "replay":
        return int(current.verdict.name != "AC")
    if current.verdict.name != info["status"] or current.verdict.name not in ("WA", "RE", "TLE"):
        raise SystemExit("Original solver failure no longer reproduced")
    if expected is None or not Path(tester.generator_path).is_file() or not Path(tester.naive_path).is_file():
        raise SystemExit(
            "Shrink requires generator.is_valid_input(data), naive.solve(data) and expected output"
        )
    try:
        if tester.validate_input(data) is not True or tester.run_reference(data) != expected:
            raise SystemExit("Verify generator.is_valid_input and naive.solve on the saved case")
        budget = 100
        while budget:
            for candidate in candidates(data):
                budget -= 1
                if tester.validate_input(candidate) is True:
                    answer = tester.run_reference(candidate)
                    result = tester.run_input(candidate, expected_output=answer)
                    if result.verdict == current.verdict:
                        data, expected = candidate, answer
                        break
                if not budget:
                    break
            else:
                break
    except TesterError as exc:
        raise SystemExit(str(exc)) from None
    (folder / "reduced.in").write_text(data)
    (folder / "reduced.out").write_text(expected)
    print(f"Saved {folder / 'reduced.in'} ({len(data)} characters). Original retained.")
    return 0
