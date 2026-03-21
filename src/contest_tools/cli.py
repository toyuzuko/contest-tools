from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from contest_tools.atcoder import fetch_contest_metadata, fetch_task_statements
from contest_tools.templates import load_template_bundle
from contest_tools.workspace import (
    build_project_metadata,
    build_task_entry,
    discover_task_mapping,
    find_contest_dir,
    find_task_dir,
    find_workspace_root,
    normalize_label,
    require_contest_dir,
    require_task_dir,
    parse_task_labels,
    require_workspace_root,
    resolve_task_url,
    upsert_project_metadata,
    write_json,
)

CPLIB_IMPORT_RE = re.compile(r"from cplib\.[^\s]*\.[^\s]* import")


def write_file(path: Path, content: str, *, executable: bool = False, overwrite: bool = False) -> None:
    if path.exists() and not overwrite:
        return
    path.write_text(content, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def run_checked(cmd: list[str], *, cwd: Path | None = None) -> None:
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def run_oj_command(args: list[str], *, cwd: Path | None = None) -> None:
    run_checked([sys.executable, "-m", "onlinejudge_command.main", *args], cwd=cwd)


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


def _task_url_pairs_from_labels(contest_dir: Path, labels: list[str]) -> list[tuple[Path, str]]:
    mapping = discover_task_mapping(contest_dir)
    pairs: list[tuple[Path, str]] = []
    for raw_label in labels:
        label = normalize_label(raw_label)
        relative = mapping.get(label, label)
        task_dir = contest_dir / relative
        pairs.append((task_dir, resolve_task_url(contest_dir, task_dir)))
    return pairs


def _task_url_pairs_from_context(start: Path, labels: list[str] | None) -> list[tuple[Path, str]]:
    task_dir = find_task_dir(start)
    if task_dir is not None and not labels:
        contest_dir = task_dir.parent
        return [(task_dir, resolve_task_url(contest_dir, task_dir))]

    contest_dir = require_contest_dir(start, None)
    mapping = discover_task_mapping(contest_dir)
    selected = labels if labels else sorted(mapping.keys())
    return _task_url_pairs_from_labels(contest_dir, selected)


def ensure_task_scaffold(task_dir: Path, *, main_template: str) -> None:
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "test").mkdir(exist_ok=True)
    write_file(task_dir / "main.py", main_template, executable=True)


def ensure_random_test_templates(task_dir: Path, *, workspace_root: Path, overwrite: bool = False) -> None:
    templates = load_template_bundle(workspace_root)
    write_file(task_dir / "generator.py", templates.read("generator"), overwrite=overwrite)
    write_file(task_dir / "judge.py", templates.read("judge"), overwrite=overwrite)
    write_file(task_dir / "naive.py", templates.read("naive"), overwrite=overwrite)
    write_file(task_dir / "tester.py", templates.read("tester"), executable=True, overwrite=overwrite)


def write_problem_statements(task_dir: Path, task_url: str) -> None:
    statements = fetch_task_statements(task_url)
    write_file(task_dir / "problem.ja.md", statements["ja"], overwrite=True)
    write_file(task_dir / "problem.en.md", statements["en"], overwrite=True)


def clear_sample_files(task_dir: Path) -> None:
    test_dir = task_dir / "test"
    if not test_dir.is_dir():
        return
    for path in test_dir.glob("sample-*.*"):
        if path.is_file():
            path.unlink()


def download_task_samples(url: str, task_dir: Path) -> None:
    clear_sample_files(task_dir)
    run_oj_command(["download", url, "-d", "test"], cwd=task_dir)


def command_new(args: argparse.Namespace) -> int:
    workspace_root = require_workspace_root(Path.cwd(), args.workspace)
    templates = load_template_bundle(workspace_root)
    contest_id = args.contest_id
    contest, fetched_tasks = fetch_contest_metadata(contest_id)
    fetched_by_label = {normalize_label(task["label"]): task for task in fetched_tasks}
    labels = parse_task_labels(args.tasks, contest_id) if args.tasks is not None else [task["label"] for task in fetched_tasks]
    contest_dir = workspace_root / "contests" / contest_id
    contest_dir.mkdir(parents=True, exist_ok=True)
    task_entries: list[dict] = []
    created_tasks: list[tuple[Path, str]] = []

    for label in labels:
        normalized = normalize_label(label)
        task_dir = contest_dir / label
        ensure_task_scaffold(task_dir, main_template=templates.read("main"))
        if args.random_test_templates:
            ensure_random_test_templates(task_dir, workspace_root=workspace_root)
        fetched = fetched_by_label.get(normalized)
        task_entries.append(
            build_task_entry(
                contest_id,
                normalized,
                label,
                task_id=None if fetched is None else fetched["id"],
                title=None if fetched is None else fetched["title"],
                url=None if fetched is None else fetched["url"],
            )
        )
        created_tasks.append((task_dir, task_entries[-1]["url"]))

    metadata_path = contest_dir / "contest.cp.json"
    metadata = build_project_metadata(contest, task_entries)
    write_json(metadata_path, metadata)

    if args.statements:
        for task_dir, task_url in created_tasks:
            write_problem_statements(task_dir, task_url)

    if args.tests:
        for task_dir, task_url in created_tasks:
            download_task_samples(task_url, task_dir)

    print(f"Created scaffold for {contest_id} in {contest_dir}")
    print(f"Updated metadata: {metadata_path.name}")
    return 0


def command_add(args: argparse.Namespace) -> int:
    contest_dir = require_contest_dir(Path.cwd(), args.contest_dir)
    workspace_root = require_workspace_root(contest_dir, None)
    templates = load_template_bundle(workspace_root)
    mapping = discover_task_mapping(contest_dir)
    additions: dict[str, str] = {}
    task_pairs: list[tuple[Path, str]] = []

    for raw_label in args.labels:
        label = normalize_label(raw_label)
        relative = mapping.get(label, label)
        task_dir = contest_dir / relative
        ensure_task_scaffold(task_dir, main_template=templates.read("main"))
        if args.random_test_templates:
            ensure_random_test_templates(task_dir, workspace_root=workspace_root)
        additions[label] = relative
        task_pairs.append((task_dir, resolve_task_url(contest_dir, task_dir)))

    metadata_path = upsert_project_metadata(contest_dir, additions)
    if args.statements:
        for task_dir, task_url in task_pairs:
            write_problem_statements(task_dir, task_url)
    if args.tests:
        for task_dir, task_url in task_pairs:
            download_task_samples(task_url, task_dir)
    labels = ", ".join(args.labels)
    print(f"Ensured tasks {labels} in {contest_dir}")
    print(f"Updated metadata: {metadata_path.name}")
    return 0


def command_fetch(args: argparse.Namespace) -> int:
    task_pairs = _task_url_pairs_from_context(Path.cwd(), args.labels)
    if args.statements:
        for task_dir, task_url in task_pairs:
            write_problem_statements(task_dir, task_url)
    if args.tests:
        for task_dir, task_url in task_pairs:
            download_task_samples(task_url, task_dir)
    labels = ", ".join(task_dir.name for task_dir, _ in task_pairs)
    print(f"Fetched assets for {labels}")
    return 0


def command_random_init(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    workspace_root = require_workspace_root(task_dir, None)
    ensure_random_test_templates(task_dir, workspace_root=workspace_root, overwrite=args.force)
    print(f"Ensured random-test templates in {task_dir}")
    return 0


def load_tester_config(tester_path: Path) -> dict[str, object]:
    module_name = f"contest_tools_tester_{tester_path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, tester_path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"failed to load tester module: {tester_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = getattr(module, "CONFIG", None)
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise SystemExit(f"CONFIG must be a dict in {tester_path}")
    return dict(config)


def command_random_test(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    tester_name = args.script or "tester.py"
    tester_path = (task_dir / tester_name).resolve()
    if not tester_path.is_file():
        raise SystemExit(f"random test runner not found: {tester_path}; run `ct random init` first")

    overrides: dict[str, object] = {}
    if args.cases is not None:
        overrides["num_of_cases"] = args.cases
    if args.seed is not None:
        overrides["random_seed"] = args.seed
    if args.timeout is not None:
        overrides["timeout"] = args.timeout
    if args.verbose:
        overrides["verbose"] = True
    if args.stop_on_failure:
        overrides["stop_on_failure"] = True
    if args.naive_script:
        overrides["naive_script"] = True

    if not overrides:
        run_checked([sys.executable, tester_path.name], cwd=tester_path.parent)
        return 0

    from cplib.tools.tester import run_tester

    config = load_tester_config(tester_path)
    config.update(overrides)
    prev_cwd = Path.cwd()
    try:
        os.chdir(tester_path.parent)
        run_tester(**config)
    finally:
        os.chdir(prev_cwd)
    return 0


def command_random(args: argparse.Namespace) -> int:
    if args.action in (None, "init"):
        if args.script is not None:
            raise SystemExit("`ct random init` does not accept a script argument")
        return command_random_init(args)
    if args.action == "test":
        return command_random_test(args)
    raise SystemExit(f"unknown random action: {args.action}")


def command_doctor(_: argparse.Namespace) -> int:
    checks: list[tuple[str, bool, str]] = []

    workspace_root = find_workspace_root(Path.cwd())
    checks.append(("workspace", workspace_root is not None, "found contests/ workspace root" if workspace_root else "failed to locate workspace root"))

    try:
        import cplib  # noqa: F401

        checks.append(("cplib", True, "import ok"))
    except Exception as exc:  # pragma: no cover - diagnostic path
        checks.append(("cplib", False, f"import failed: {exc}"))

    try:
        import onlinejudge_command.main  # noqa: F401

        checks.append(("oj", True, "import ok"))
    except Exception as exc:  # pragma: no cover - diagnostic path
        checks.append(("oj", False, f"import failed: {exc}"))

    expander = locate_cplib_expander(Path.cwd())
    checks.append(("cplib-expander", expander is not None, str(expander) if expander is not None else "not found"))

    pbcopy = shutil.which("pbcopy")
    checks.append(("pbcopy", pbcopy is not None, pbcopy or "not available"))

    if workspace_root is not None:
        try:
            templates = load_template_bundle(workspace_root)
            details = "built-in defaults"
            if templates.overrides:
                details = ", ".join(f"{name}={path}" for name, path in sorted(templates.overrides.items()))
            checks.append(("templates", True, details))
        except SystemExit as exc:
            checks.append(("templates", False, str(exc)))

    for name, ok, detail in checks:
        status = "OK" if ok else "NG"
        print(f"[{status}] {name}: {detail}")

    critical_failures = [ok for name, ok, _detail in checks if name != "pbcopy"]
    return 0 if all(critical_failures) else 1


def command_open(args: argparse.Namespace) -> int:
    contest_dir = require_contest_dir(Path.cwd(), args.contest_dir)
    mapping = discover_task_mapping(contest_dir)
    label = normalize_label(args.label)
    relative = mapping.get(label, label)
    target = contest_dir / relative
    if args.file is not None:
        target = target / args.file
    if not target.exists():
        raise SystemExit(f"path not found: {target}")
    print(target)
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
        sys.executable,
        "-m",
        "onlinejudge_command.main",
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


def command_submit(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    contest_dir = task_dir.parent

    script_path = (task_dir / args.script).resolve()
    if not script_path.is_file():
        raise SystemExit(f"script not found: {script_path}")

    submit_path = script_path
    if has_cplib_imports(script_path):
        output_path = task_dir / args.output
        expand_args = argparse.Namespace(script=str(script_path), output=str(output_path), copy=False)
        command_expand(expand_args)
        submit_path = output_path.resolve()

    url = args.url or resolve_task_url(contest_dir, task_dir)

    cmd = [sys.executable, "-m", "onlinejudge_command.main", "submit"]
    if args.language is not None:
        cmd.extend(["--language", args.language])
    if args.guess:
        cmd.append("--guess")
    else:
        cmd.append("--no-guess")
    cmd.extend(["--guess-python-version", args.python_version])
    cmd.extend(["--guess-python-interpreter", args.python_interpreter])
    cmd.extend(["--wait", str(args.wait)])
    if args.open:
        cmd.append("--open")
    else:
        cmd.append("--no-open")
    if args.yes:
        cmd.append("--yes")
    cmd.extend([url, submit_path.name])

    if args.dry_run:
        print(f"Resolved task URL: {url}")
        print(f"Resolved submit file: {submit_path}")
        print("Dry run command:")
        print(" ".join(cmd))
        return 0

    print(f"Resolved task URL: {url}")
    print(f"Resolved submit file: {submit_path}")
    run_checked(cmd, cwd=submit_path.parent)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ct")
    subparsers = parser.add_subparsers(dest="command", required=True)

    new_parser = subparsers.add_parser("new", help="create a new contest scaffold")
    new_parser.add_argument("contest_id")
    new_parser.add_argument("--workspace")
    new_parser.add_argument("--tasks", help="comma-separated task labels")
    new_parser.add_argument("--statements", action=argparse.BooleanOptionalAction, default=True)
    new_parser.add_argument("--tests", action=argparse.BooleanOptionalAction, default=True)
    new_parser.add_argument("--random-test-templates", action=argparse.BooleanOptionalAction, default=False)
    new_parser.set_defaults(func=command_new)

    add_parser = subparsers.add_parser("add", help="add task scaffolds inside an existing contest")
    add_parser.add_argument("labels", nargs="+")
    add_parser.add_argument("--contest-dir")
    add_parser.add_argument("--statements", action=argparse.BooleanOptionalAction, default=True)
    add_parser.add_argument("--tests", action=argparse.BooleanOptionalAction, default=True)
    add_parser.add_argument("--random-test-templates", action=argparse.BooleanOptionalAction, default=False)
    add_parser.set_defaults(func=command_add)

    fetch_parser = subparsers.add_parser("fetch", help="refresh statements and/or sample cases for tasks")
    fetch_parser.add_argument("labels", nargs="*")
    fetch_parser.add_argument("--statements", action=argparse.BooleanOptionalAction, default=True)
    fetch_parser.add_argument("--tests", action=argparse.BooleanOptionalAction, default=True)
    fetch_parser.set_defaults(func=command_fetch)

    random_parser = subparsers.add_parser("random", help="initialize or run random-test helpers")
    random_parser.add_argument("action", nargs="?", choices=["init", "test"], default="init")
    random_parser.add_argument("script", nargs="?")
    random_parser.add_argument("--task-dir")
    random_parser.add_argument("--force", action="store_true")
    random_parser.add_argument("--cases", type=int)
    random_parser.add_argument("--seed", type=int)
    random_parser.add_argument("--timeout", type=float)
    random_parser.add_argument("--verbose", action="store_true")
    random_parser.add_argument("--stop-on-failure", action="store_true")
    random_parser.add_argument("--naive-script", action="store_true")
    random_parser.set_defaults(func=command_random)

    doctor_parser = subparsers.add_parser("doctor", help="check local contest-tools environment")
    doctor_parser.set_defaults(func=command_doctor)

    open_parser = subparsers.add_parser("open", help="print the path to a task directory or file")
    open_parser.add_argument("label")
    open_parser.add_argument("--contest-dir")
    open_parser.add_argument("--file")
    open_parser.set_defaults(func=command_open)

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

    submit_parser = subparsers.add_parser("submit", help="submit the current task with oj")
    submit_parser.add_argument("script", nargs="?", default="main.py")
    submit_parser.add_argument("--task-dir")
    submit_parser.add_argument("--url")
    submit_parser.add_argument("--output", default="submit.py")
    submit_parser.add_argument("--language")
    submit_parser.add_argument("--python-version", choices=["2", "3", "auto", "all"], default="auto")
    submit_parser.add_argument("--python-interpreter", choices=["cpython", "pypy", "all"], default="pypy")
    submit_parser.add_argument("--wait", type=float, default=0.0)
    submit_parser.add_argument("--open", action=argparse.BooleanOptionalAction, default=False)
    submit_parser.add_argument("--yes", action=argparse.BooleanOptionalAction, default=True)
    submit_parser.add_argument("--guess", action=argparse.BooleanOptionalAction, default=True)
    submit_parser.add_argument("--dry-run", action="store_true")
    submit_parser.set_defaults(func=command_submit)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
