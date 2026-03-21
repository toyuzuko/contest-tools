from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from contest_tools import templates
from contest_tools.workspace import (
    build_generated_metadata,
    parse_task_labels,
    require_workspace_root,
    write_json,
)

CPLIB_IMPORT_RE = re.compile(r"from cplib\.[^\s]*\.[^\s]* import")


def write_file_if_missing(path: Path, content: str, *, executable: bool = False) -> None:
    if path.exists():
        return
    path.write_text(content, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def run_checked(cmd: list[str], *, cwd: Path | None = None) -> None:
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def has_cplib_imports(path: Path) -> bool:
    return bool(CPLIB_IMPORT_RE.search(path.read_text(encoding="utf-8")))


def locate_cplib_expander(start: Path) -> Path | None:
    env = os.environ.get("CPLIB_EXPANDER")
    if env:
        path = Path(env).expanduser()
        if path.is_file():
            return path

    candidates: list[Path] = []
    for base in [start.resolve(), *start.resolve().parents]:
        candidates.append(base / "cplib" / "expander" / "cplib-expander.sh")
        candidates.append(base.parent / "cplib" / "expander" / "cplib-expander.sh")
    repo_root = Path(__file__).resolve().parents[2]
    candidates.append(repo_root.parent / "cplib" / "expander" / "cplib-expander.sh")

    seen: set[Path] = set()
    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate.is_file():
            return candidate
    return None


def copy_to_clipboard(path: Path) -> None:
    pbcopy = shutil.which("pbcopy")
    if pbcopy is None:
        return
    with path.open("rb") as fh:
        result = subprocess.run([pbcopy], stdin=fh, check=False)
    if result.returncode != 0:
        print(f"Warning: failed to copy {path.name} to clipboard")
        return
    print(f"Copied {path.name} to clipboard")


def command_new(args: argparse.Namespace) -> int:
    workspace_root = require_workspace_root(Path.cwd(), args.workspace)
    contest_id = args.contest_id
    labels = parse_task_labels(args.tasks, contest_id)
    contest_dir = workspace_root / "contests" / contest_id
    contest_dir.mkdir(parents=True, exist_ok=True)

    for label in labels:
        task_dir = contest_dir / label
        task_dir.mkdir(exist_ok=True)
        (task_dir / "test").mkdir(exist_ok=True)
        write_file_if_missing(task_dir / "main.py", templates.MAIN_TEMPLATE, executable=True)
        if not args.no_test_templates:
            write_file_if_missing(task_dir / "generator.py", templates.GENERATOR_TEMPLATE)
            write_file_if_missing(task_dir / "judge.py", templates.JUDGE_TEMPLATE)
            write_file_if_missing(task_dir / "naive.py", templates.NAIVE_TEMPLATE)
            write_file_if_missing(task_dir / "tester.py", templates.TESTER_TEMPLATE, executable=True)

    metadata_path = contest_dir / "contest.cp.json"
    if not metadata_path.exists():
        write_json(metadata_path, build_generated_metadata(contest_id, labels))

    print(f"Created scaffold for {contest_id} in {contest_dir}")
    return 0


def command_expand(args: argparse.Namespace) -> int:
    script_path = Path(args.script).resolve()
    if not script_path.is_file():
        raise SystemExit(f"script not found: {script_path}")

    output_path = Path(args.output).resolve()
    if script_path == output_path:
        raise SystemExit("input and output must be different")

    if has_cplib_imports(script_path):
        expander = locate_cplib_expander(script_path.parent)
        if expander is None:
            raise SystemExit("failed to locate cplib-expander.sh; set CPLIB_EXPANDER or place ../cplib next to the workspace")
        run_checked([str(expander), str(script_path), str(output_path)], cwd=script_path.parent)
    else:
        shutil.copyfile(script_path, output_path)
        print(f"Copied {script_path.name} to {output_path.name} (no cplib imports found)")

    if args.copy:
        copy_to_clipboard(output_path)
    return 0


def command_test(args: argparse.Namespace) -> int:
    script_path = Path(args.script).resolve()
    if not script_path.is_file():
        raise SystemExit(f"script not found: {script_path}")

    script_to_test = script_path
    generated_submit = False
    if has_cplib_imports(script_path):
        generated_submit = True
        output_path = script_path.with_name(args.output)
        expand_args = argparse.Namespace(script=str(script_path), output=str(output_path), copy=False)
        command_expand(expand_args)
        script_to_test = output_path

    cmd = [
        "oj",
        "t",
        "-c",
        f"{sys.executable} {script_to_test.name}",
        "-t",
        str(args.timeout),
        "-N",
    ]
    if args.error is not None:
        cmd.extend(["-e", args.error])

    run_checked(cmd, cwd=script_to_test.parent)

    if args.copy:
        copy_to_clipboard(script_to_test)
    if generated_submit:
        print(f"Tested expanded artifact: {script_to_test.name}")
    return 0


def command_submit(_: argparse.Namespace) -> int:
    raise SystemExit("ct submit is not implemented yet; keep using the legacy acc-based submission flow for now")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ct")
    subparsers = parser.add_subparsers(dest="command", required=True)

    new_parser = subparsers.add_parser("new", help="create a new contest scaffold")
    new_parser.add_argument("contest_id")
    new_parser.add_argument("--workspace")
    new_parser.add_argument("--tasks", help="comma-separated task labels")
    new_parser.add_argument("--no-test-templates", action="store_true")
    new_parser.set_defaults(func=command_new)

    expand_parser = subparsers.add_parser("expand", help="expand cplib imports for submission")
    expand_parser.add_argument("script", nargs="?", default="main.py")
    expand_parser.add_argument("--output", default="submit.py")
    expand_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    expand_parser.set_defaults(func=command_expand)

    test_parser = subparsers.add_parser("test", help="run sample tests with oj")
    test_parser.add_argument("script", nargs="?", default="main.py")
    test_parser.add_argument("-e", "--error")
    test_parser.add_argument("-t", "--timeout", type=float, default=2.0)
    test_parser.add_argument("--output", default="submit.py")
    test_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    test_parser.set_defaults(func=command_test)

    submit_parser = subparsers.add_parser("submit", help="placeholder for future submission support")
    submit_parser.set_defaults(func=command_submit)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
