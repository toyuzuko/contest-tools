from __future__ import annotations

import argparse
import ast
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from contest_tools.ai import (
    AITestDirective,
    EXECUTION_CONFIRMATION,
    SUBMISSION_CONFIRMATION,
    add_generated_code_metadata,
    build_auxiliary_judge_prompt,
    build_execution_confirmation_message,
    build_problem_prompt,
    build_retry_prompt,
    build_submission_feedback,
    build_submission_confirmation_message,
    extract_code,
    extract_ai_test_directive,
    generate_solution,
    load_ai_config,
    load_ai_policy,
    require_ai_execution_flag,
    require_exact_confirmation,
    resolve_provider_and_model,
    validate_auxiliary_code,
    validate_generated_code,
)
from contest_tools.atcoder import fetch_contest_metadata, fetch_task_statements
from contest_tools.main_versions import (
    archived_file_path,
    delete_main_version,
    load_archive_index,
    purge_main_versions,
    resolve_main_version,
    save_main_version,
)
from contest_tools.submissions import (
    build_submission_state,
    extract_submission_url,
    fetch_submission_status,
    is_final_submission_status,
    latest_submission_state_path,
    load_latest_submission_state,
    save_latest_submission_state,
)
from contest_tools.templates import (
    OpenLayout,
    load_open_layout_config,
    load_open_layouts,
    load_submit_defaults,
    load_switch_layout_config,
    load_switch_layouts,
    load_template_bundle,
)
from contest_tools.workspace import (
    build_project_metadata,
    build_task_entry,
    discover_task_mapping,
    find_contest_dir,
    find_task_dir,
    find_workspace_root,
    load_metadata,
    normalize_label,
    require_contest_dir,
    require_task_dir,
    parse_task_labels,
    require_workspace_root,
    resolve_task_url,
    upsert_project_metadata,
    write_json,
)

def write_file(path: Path, content: str, *, executable: bool = False, overwrite: bool = False) -> None:
    if path.exists() and not overwrite:
        return
    path.write_text(content, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def run_checked(cmd: list[str], *, cwd: Path | None = None) -> None:
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def run_checked_live(cmd: list[str], *, cwd: Path | None = None) -> str:
    print("Running:", " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    chunks: list[str] = []
    for line in proc.stdout:
        print(line, end="")
        chunks.append(line)
    returncode = proc.wait()
    output = "".join(chunks)
    if returncode != 0:
        raise subprocess.CalledProcessError(returncode, cmd, output=output)
    return output


def run_passthrough(cmd: list[str], *, cwd: Path | None = None) -> int:
    print("Running:", " ".join(cmd))
    completed = subprocess.run(cmd, cwd=cwd, check=False)
    return completed.returncode


def run_oj_command(args: list[str], *, cwd: Path | None = None) -> None:
    run_checked([sys.executable, "-m", "onlinejudge_command.main", *args], cwd=cwd)


def get_default_oj_cookie_path() -> Path:
    from onlinejudge_command import utils as oj_utils

    return Path(oj_utils.default_cookie_path)


def has_cplib_imports(path: Path) -> bool:
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return "cplib" in source

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module and (node.module == "cplib" or node.module.startswith("cplib.")):
                return True
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "cplib" or alias.name.startswith("cplib."):
                    return True

    return False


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


def run_optional_launcher(args: list[str], *, tool_name: str) -> None:
    executable = shutil.which(args[0])
    if executable is None:
        raise SystemExit(f"{tool_name} launcher not found: {args[0]}")
    run_checked([executable, *args[1:]])


def _split_open_target(target: str) -> tuple[str | None, str]:
    contest_id, separator, label = target.rpartition("/")
    if not separator:
        return None, target
    if not contest_id or not label:
        raise SystemExit(f"invalid open target: {target}")
    return contest_id, label


def _resolve_open_contest_dir(start: Path, contest_dir_arg: str | None, inline_contest_id: str | None) -> Path:
    if contest_dir_arg is not None:
        return require_contest_dir(start, contest_dir_arg)
    if inline_contest_id is None:
        return require_contest_dir(start, None)

    workspace_root = require_workspace_root(start, None)
    contest_dir = workspace_root / "contests" / inline_contest_id
    if not contest_dir.is_dir():
        raise SystemExit(f"contest directory not found: {contest_dir}")
    return contest_dir


def _resolve_open_task_dir(start: Path, contest_dir_arg: str | None, label: str | None) -> tuple[Path, Path]:
    if label is None:
        task_dir = find_task_dir(start)
        if task_dir is None:
            raise SystemExit("label is required unless `ct open` is run inside a task directory")
        return task_dir.parent, task_dir

    inline_contest_dir_arg, label = _split_open_target(label)
    if contest_dir_arg is not None and inline_contest_dir_arg is not None:
        raise SystemExit("cannot combine --contest-dir with contest/label open target")

    contest_dir = _resolve_open_contest_dir(start, contest_dir_arg, inline_contest_dir_arg)
    mapping = discover_task_mapping(contest_dir)
    normalized = normalize_label(label)
    relative = mapping.get(normalized, normalized)
    return contest_dir, contest_dir / relative


def _build_open_layout_context(contest_dir: Path, task_dir: Path, target: Path) -> dict[str, str]:
    return {
        "contest_dir": str(contest_dir),
        "task_dir": str(task_dir),
        "target": str(target),
        "task_label": task_dir.name,
        "main_py": str(task_dir / "main.py"),
        "submit_py": str(task_dir / "submit.py"),
        "problem_ja_md": str(task_dir / "problem.ja.md"),
        "problem_en_md": str(task_dir / "problem.en.md"),
        "generator_py": str(task_dir / "generator.py"),
        "judge_py": str(task_dir / "judge.py"),
        "naive_py": str(task_dir / "naive.py"),
        "tester_py": str(task_dir / "tester.py"),
        "nvim_server": os.environ.get("NVIM", ""),
    }


_LAYOUT_PLACEHOLDER_PATTERN = re.compile(r"\{([^{}]+)\}")


def _expand_layout_part(part: str, context: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        placeholder = match.group(1)
        if placeholder.startswith("env:"):
            env_name = placeholder.removeprefix("env:")
            if not env_name:
                raise SystemExit("invalid layout placeholder: env variable name must not be empty")
            value = os.environ.get(env_name)
            if value is None:
                raise SystemExit(f"required environment variable is not set: {env_name}")
            return value
        value = context.get(placeholder)
        if value is None:
            raise SystemExit(f"unknown open layout placeholder: {placeholder}")
        return value

    return _LAYOUT_PLACEHOLDER_PATTERN.sub(replace, part)


def _format_open_layout_command(layout: OpenLayout, context: dict[str, str]) -> list[str]:
    return [_expand_layout_part(part, context) for part in layout.command]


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


def _build_ai_batch_task_dirs(contest_dir: Path) -> list[Path]:
    metadata, _ = load_metadata(contest_dir)
    if metadata is not None:
        task_dirs: list[Path] = []
        seen: set[Path] = set()
        for task in metadata.get("tasks", []):
            directory = task.get("directory", {})
            path = directory.get("path")
            if not isinstance(path, str) or not path:
                continue
            task_dir = (contest_dir / path).resolve()
            if task_dir in seen or not task_dir.is_dir():
                continue
            seen.add(task_dir)
            task_dirs.append(task_dir)
        if task_dirs:
            return task_dirs

    task_dirs: list[Path] = []
    for _label, path in sorted(discover_task_mapping(contest_dir).items()):
        task_dir = (contest_dir / path).resolve()
        if task_dir.is_dir():
            task_dirs.append(task_dir)
    return task_dirs


def _run_ai_batch_for_tasks(
    *,
    contest_id: str,
    task_dirs: list[Path],
    test: bool,
    submit: bool,
    watch: bool,
    retry_on_verdict: bool,
    watch_interval: float | None,
    provider: str | None,
    model: str | None,
    output: str | None,
    allow_ai_submit: bool,
    error: str | None,
    timeout: float,
    expand_output: str,
    copy: bool,
    submit_url: str | None,
    submit_language: str | None,
    submit_python_version: str | None,
    submit_python_interpreter: str | None,
    submit_wait: float | None,
    submit_open: bool | None,
    submit_yes: bool | None,
    submit_guess: bool | None,
    submit_dry_run: bool,
) -> tuple[int, list[tuple[str, str]]]:
    mode_parts = ["generate"]
    if test:
        mode_parts.append("test")
    if submit:
        mode_parts.append("submit")

    succeeded_tasks: list[str] = []
    failed_tasks: list[tuple[str, str]] = []
    for task_dir in task_dirs:
        print()
        print(f"=== AI Batch Start: {task_dir.name} ({'/'.join(mode_parts)}) ===")
        ai_args = argparse.Namespace(
            task_dir=str(task_dir),
            provider=provider,
            model=model,
            output=output,
            allow_ai=True,
            confirm_execute=EXECUTION_CONFIRMATION,
            test=test,
            submit=submit,
            allow_ai_submit=allow_ai_submit,
            confirm_submit=SUBMISSION_CONFIRMATION if submit else None,
            error=error,
            timeout=timeout,
            watch=watch,
            retry_on_verdict=retry_on_verdict,
            watch_interval=watch_interval,
            expand_output=expand_output,
            copy=copy,
            submit_url=submit_url,
            submit_language=submit_language,
            submit_python_version=submit_python_version,
            submit_python_interpreter=submit_python_interpreter,
            submit_wait=submit_wait,
            submit_open=submit_open,
            submit_yes=submit_yes,
            submit_guess=submit_guess,
            submit_dry_run=submit_dry_run,
            all=False,
            contest_dir=None,
        )
        try:
            result = command_ai_solve(ai_args)
            if result != 0:
                failed_tasks.append((task_dir.name, f"AI solve returned exit code {result}"))
                print(f"=== AI Batch Failed: {task_dir.name} ===")
                print(f"AI solve returned exit code {result}")
                print(f"Skipping {task_dir.name} and continuing")
                continue
            succeeded_tasks.append(task_dir.name)
            print(f"=== AI Batch Success: {task_dir.name} ===")
        except subprocess.CalledProcessError as exc:
            detail = exc.output.strip() if isinstance(exc.output, str) and exc.output.strip() else str(exc)
            failed_tasks.append((task_dir.name, detail))
            print(f"=== AI Batch Failed: {task_dir.name} ===")
            print(detail)
            print(f"Skipping {task_dir.name} and continuing")
        except SystemExit as exc:
            detail = str(exc) or f"SystemExit({exc.code})"
            failed_tasks.append((task_dir.name, detail))
            print(f"=== AI Batch Failed: {task_dir.name} ===")
            print(detail)
            print(f"Skipping {task_dir.name} and continuing")

    print()
    print(f"AI batch summary for {contest_id}:")
    print(f"  succeeded: {len(succeeded_tasks)}")
    print(f"  failed: {len(failed_tasks)}")
    if succeeded_tasks:
        print("  solved tasks: " + ", ".join(succeeded_tasks))
    if failed_tasks:
        for task_name, detail in failed_tasks:
            first_line = detail.splitlines()[0]
            print(f"  failed task {task_name}: {first_line}")
        print("Some tasks failed and were skipped")
    return (1 if failed_tasks else 0), failed_tasks


def command_new(args: argparse.Namespace) -> int:
    workspace_root = require_workspace_root(Path.cwd(), args.workspace)
    templates = load_template_bundle(workspace_root)
    contest_id = args.contest_id
    failed_tasks: list[tuple[str, str]] = []
    result = 0
    if args.ai_solve_all:
        require_ai_execution_flag(args.allow_ai)
        if not args.statements:
            raise SystemExit("`ct new --ai-solve-all` requires statements to be enabled")
        if (args.test or args.submit) and not args.tests:
            raise SystemExit("`ct new --ai-solve-all --test` requires tests to be enabled")
        if args.submit and not args.test:
            raise SystemExit("`ct new --ai-solve-all --submit` also requires --test")
        if args.retry_on_verdict and not args.submit:
            raise SystemExit("`ct new --ai-solve-all --retry-on-verdict` requires --submit")
        if args.submit and args.ai_submission != "allowed":
            raise SystemExit("`ct new --ai-solve-all --submit` requires --ai-submission allowed")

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
    ai_policy = None
    if args.ai_submission is not None or args.ai_notes is not None:
        submission = args.ai_submission or "unknown"
        ai_policy = {"submission": submission}
        if args.ai_notes is not None:
            ai_policy["notes"] = args.ai_notes

    metadata = build_project_metadata(contest, task_entries, ai_policy=ai_policy)
    write_json(metadata_path, metadata)

    if args.statements:
        for task_dir, task_url in created_tasks:
            write_problem_statements(task_dir, task_url)

    if args.tests:
        for task_dir, task_url in created_tasks:
            download_task_samples(task_url, task_dir)

    if args.ai_solve_all:
        require_exact_confirmation(
            "\n".join(
                [
                    f"Contest: {contest_id}",
                    f"Tasks: {len(created_tasks)}",
                    "This command will generate AI-written solutions for every created task.",
                ]
            ),
            EXECUTION_CONFIRMATION,
            provided=args.ai_confirm_execute_all,
            option_name="--ai-confirm-execute-all",
        )
        if args.submit:
            require_exact_confirmation(
                "\n".join(
                    [
                        f"Contest: {contest_id}",
                        f"Tasks: {len(created_tasks)}",
                        "This command will submit AI-written solutions for every created task.",
                        "If the contest does not allow AI use, your account may be penalized.",
                    ]
                ),
                SUBMISSION_CONFIRMATION,
                provided=args.ai_confirm_submit_all,
                option_name="--ai-confirm-submit-all",
            )
        result, failed_tasks = _run_ai_batch_for_tasks(
            contest_id=contest_id,
            task_dirs=[task_dir for task_dir, _task_url in created_tasks],
            test=args.test,
            submit=args.submit,
            watch=args.watch,
            retry_on_verdict=args.retry_on_verdict,
            watch_interval=args.watch_interval,
            provider=None,
            model=None,
            output=None,
            allow_ai_submit=args.submit,
            error=None,
            timeout=2.0,
            expand_output="submit.py",
            copy=True,
            submit_url=None,
            submit_language=None,
            submit_python_version=None,
            submit_python_interpreter=None,
            submit_wait=None,
            submit_open=None,
            submit_yes=None,
            submit_guess=None,
            submit_dry_run=False,
        )

    print(f"Created scaffold for {contest_id} in {contest_dir}")
    print(f"Updated metadata: {metadata_path.name}")
    if args.ai_solve_all and failed_tasks:
        return result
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


def command_auth_check(args: argparse.Namespace) -> int:
    return run_passthrough(
        [
            sys.executable,
            "-m",
            "onlinejudge_command.main",
            "login",
            args.url,
            "--check",
        ]
    )


def command_auth_login(args: argparse.Namespace) -> int:
    run_checked(
        [
            sys.executable,
            "-m",
            "onlinejudge_command.main",
            "login",
            args.url,
            "--use-browser",
            args.use_browser,
        ]
    )
    return 0


def command_auth_import_cookie(args: argparse.Namespace) -> int:
    executable = shutil.which("aclogin")
    if executable is None:
        raise SystemExit("aclogin is not installed; install it first or use `ct auth login`")

    cookie_path = Path(args.cookie_path).expanduser() if args.cookie_path is not None else get_default_oj_cookie_path()
    run_checked(
        [
            executable,
            "--tools",
            "oj",
            "--oj-cookie-path",
            str(cookie_path),
        ]
    )
    return 0


def command_open(args: argparse.Namespace) -> int:
    contest_dir, task_dir = _resolve_open_task_dir(Path.cwd(), args.contest_dir, args.label)
    target = task_dir
    if args.file is not None:
        target = target / args.file
    if not target.exists():
        raise SystemExit(f"path not found: {target}")

    layout = None
    workspace_root = require_workspace_root(task_dir, None)
    open_layout_config = load_open_layout_config(workspace_root)
    layout_name = args.layout or open_layout_config.default_layout
    if layout_name is not None:
        layout = open_layout_config.layouts.get(layout_name)
        if layout is None:
            raise SystemExit(f"open layout not found: {layout_name}")

    print_path = args.print_path
    if print_path is None:
        print_path = layout.print_path if layout is not None and layout.print_path is not None else True

    if print_path:
        print(target)

    if layout is not None:
        context = _build_open_layout_context(contest_dir, task_dir, target)
        run_checked(_format_open_layout_command(layout, context), cwd=task_dir)
        return 0

    if args.reveal:
        run_optional_launcher(["open", "-R", str(target)], tool_name="Finder reveal")

    if args.open_target:
        run_optional_launcher(["open", str(target)], tool_name="open")

    if args.code:
        run_optional_launcher(["code", str(target)], tool_name="VS Code")

    return 0


def command_switch(args: argparse.Namespace) -> int:
    contest_dir, task_dir = _resolve_open_task_dir(Path.cwd(), args.contest_dir, args.label)
    workspace_root = require_workspace_root(task_dir, None)
    switch_layout_config = load_switch_layout_config(workspace_root)
    layout_name = args.layout or switch_layout_config.default_layout
    if layout_name is None:
        raise SystemExit("switch layout is required; pass --layout or configure switch.default_layout")
    layout = switch_layout_config.layouts.get(layout_name)
    if layout is None:
        raise SystemExit(f"switch layout not found: {layout_name}")

    command = _format_open_layout_command(layout, _build_open_layout_context(contest_dir, task_dir, task_dir))
    run_checked(command, cwd=task_dir)
    return 0


def command_main_save(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    script_path = (task_dir / args.script).resolve()
    save_name = args.name
    if save_name is None:
        save_name = prompt_optional_name("Saved name (optional; press Enter for unnamed):")
    entry = save_main_version(task_dir, script_path, name=save_name)
    print(f"Saved {script_path.name} as {entry['id']} ({entry['name'] or 'unnamed'})")
    return 0


def prompt_yes_no(message: str, *, default: bool = False) -> bool:
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"{message} {suffix} ").strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    if answer in {"y", "yes"}:
        return True
    if answer in {"n", "no"}:
        return False
    raise SystemExit(f"invalid answer: {answer}")


def prompt_optional_name(message: str) -> str | None:
    try:
        answer = input(f"{message} ").strip()
    except EOFError:
        return None
    return answer or None


def maybe_save_current_main(task_dir: Path, script_path: Path, *, save_mode: str, save_name: str | None) -> None:
    if not script_path.exists():
        return

    should_save = False
    if save_mode == "always":
        should_save = True
    elif save_mode == "never":
        should_save = False
    else:
        should_save = prompt_yes_no(f"Save current {script_path.name} before replacing it?", default=False)

    if should_save:
        if save_name is None and save_mode == "ask":
            save_name = prompt_optional_name("Saved name (optional; press Enter for unnamed):")
        entry = save_main_version(task_dir, script_path, name=save_name)
        print(f"Archived current {script_path.name} as {entry['id']} ({entry['name'] or 'unnamed'})")
    elif save_mode == "never":
        return
    else:
        print(f"Discarding current {script_path.name}")


def command_main_new(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    script_path = (task_dir / args.script).resolve()
    workspace_root = require_workspace_root(task_dir, None)
    templates = load_template_bundle(workspace_root)

    maybe_save_current_main(task_dir, script_path, save_mode=args.save_current, save_name=None)

    script_path.write_text(templates.read("main"), encoding="utf-8")
    script_path.chmod(0o755)
    print(f"Created fresh {script_path.name}")
    return 0


def command_main_list(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    entries = load_archive_index(task_dir)
    script_path = task_dir / args.script
    if script_path.exists():
        print(f"current\t-\t-\t{script_path}")
    if not entries:
        print("saved\t-\t-\t(no saved versions)")
        return 0

    for entry in entries:
        name = entry.get("name") or "-"
        print(f"saved\t{entry['id']}\t{name}\t{archived_file_path(task_dir, entry)}")
    return 0


def command_main_delete(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    deleted = delete_main_version(task_dir, args.selector)
    print(f"Deleted saved {args.script} version {deleted['id']} ({deleted.get('name') or 'unnamed'})")
    return 0


def command_main_purge(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    if not args.yes:
        confirmed = prompt_yes_no(f"Delete all saved {args.script} versions?", default=False)
        if not confirmed:
            print("Cancelled purge")
            return 0

    deleted_count = purge_main_versions(task_dir)
    print(f"Deleted {deleted_count} saved {args.script} version(s)")
    return 0


def command_main_use(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    script_path = (task_dir / args.script).resolve()
    selected = resolve_main_version(task_dir, args.selector)

    maybe_save_current_main(task_dir, script_path, save_mode=args.save_current, save_name=args.save_as)

    shutil.copyfile(archived_file_path(task_dir, selected), script_path)
    script_path.chmod(0o755)
    print(f"Switched {script_path.name} to {selected['id']} ({selected.get('name') or 'unnamed'})")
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


def build_submit_args_from_test(args: argparse.Namespace, *, task_dir: Path, script_name: str) -> argparse.Namespace:
    return argparse.Namespace(
        script=script_name,
        task_dir=str(task_dir),
        url=args.submit_url,
        output=args.output,
        language=args.submit_language,
        python_version=args.submit_python_version,
        python_interpreter=args.submit_python_interpreter,
        wait=args.submit_wait,
        open=args.submit_open,
        yes=args.submit_yes,
        guess=args.submit_guess,
        dry_run=args.submit_dry_run,
        watch=args.watch,
        watch_interval=args.watch_interval,
    )


def resolve_submit_settings(task_dir: Path, args: argparse.Namespace) -> dict[str, object]:
    workspace_root = require_workspace_root(task_dir, None)
    defaults = load_submit_defaults(workspace_root)
    return {
        "language": args.language if args.language is not None else defaults.language,
        "python_version": args.python_version if args.python_version is not None else (defaults.python_version or "auto"),
        "python_interpreter": args.python_interpreter if args.python_interpreter is not None else (defaults.python_interpreter or "pypy"),
        "wait": args.wait if args.wait is not None else (defaults.wait if defaults.wait is not None else 0.0),
        "open": args.open if args.open is not None else (defaults.open if defaults.open is not None else False),
        "yes": args.yes if args.yes is not None else (defaults.yes if defaults.yes is not None else True),
        "guess": args.guess if args.guess is not None else (defaults.guess if defaults.guess is not None else True),
    }


def command_test(args: argparse.Namespace) -> int:
    if args.watch and not args.submit:
        raise SystemExit("`ct test --watch` requires --submit")
    if args.interactive_judge is not None and args.error is not None:
        raise SystemExit("`ct test --interactive-judge` cannot be used with --error")
    if args.interactive_judge is not None and args.judge_command is not None:
        raise SystemExit("`ct test --interactive-judge` cannot be used with --judge-command")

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

    if args.interactive_judge is not None:
        cmd = [
            sys.executable,
            "-m",
            "onlinejudge_command.main",
            "test-reactive",
            "-c",
            f"{sys.executable} {script_to_test.name}",
            args.interactive_judge,
        ]
    else:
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
        if args.judge_command is not None:
            cmd.extend(["--judge-command", args.judge_command])

    run_checked_live(cmd, cwd=script_to_test.parent)

    if args.copy:
        copy_to_clipboard(script_to_test)
    if generated_submit:
        print(f"Tested expanded artifact: {script_to_test.name}")
    if args.submit:
        print("All sample tests passed; invoking submit flow")
        submit_args = build_submit_args_from_test(args, task_dir=script_to_test.parent, script_name=script_to_test.name)
        command_submit(submit_args)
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
    settings = resolve_submit_settings(task_dir, args)

    cmd = [sys.executable, "-m", "onlinejudge_command.main", "submit"]
    if settings["language"] is not None:
        cmd.extend(["--language", str(settings["language"])])
    if settings["guess"]:
        cmd.append("--guess")
    else:
        cmd.append("--no-guess")
    cmd.extend(["--guess-python-version", str(settings["python_version"])])
    cmd.extend(["--guess-python-interpreter", str(settings["python_interpreter"])])
    cmd.extend(["--wait", str(settings["wait"])])
    if settings["open"]:
        cmd.append("--open")
    else:
        cmd.append("--no-open")
    if settings["yes"]:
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
    output = run_checked_live(cmd, cwd=submit_path.parent)
    submission_url = extract_submission_url(output)
    if submission_url is not None:
        state = build_submission_state(
            submission_url=submission_url,
            task_url=url,
            submit_file=str(submit_path),
        )
        state_path = save_latest_submission_state(task_dir, state)
        print(f"Saved latest submission state: {state_path}")
        if args.watch:
            status_data = _watch_submission_until_final(task_dir, interval=args.watch_interval)
            return 0 if str(status_data["status"]) == "AC" else 1
    else:
        print("Warning: failed to detect submission URL from submit output")
    return 0


def command_ai_solve(args: argparse.Namespace) -> int:
    if getattr(args, "all", False):
        require_ai_execution_flag(args.allow_ai)
        contest_dir = require_contest_dir(Path.cwd(), getattr(args, "contest_dir", None))
        contest_id = contest_dir.name
        if args.submit and not args.test:
            raise SystemExit("`ct ai solve --all --submit` also requires --test")
        if args.retry_on_verdict and not args.submit:
            raise SystemExit("`ct ai solve --all --retry-on-verdict` requires --submit")

        task_dirs = _build_ai_batch_task_dirs(contest_dir)
        require_exact_confirmation(
            "\n".join(
                [
                    f"Contest: {contest_id}",
                    f"Tasks: {len(task_dirs)}",
                    "This command will generate AI-written solutions for every task in the contest directory.",
                ]
            ),
            EXECUTION_CONFIRMATION,
            provided=args.confirm_execute,
            option_name="--confirm-execute",
        )
        if args.submit:
            require_exact_confirmation(
                "\n".join(
                    [
                        f"Contest: {contest_id}",
                        f"Tasks: {len(task_dirs)}",
                        "This command will submit AI-written solutions for every task in the contest directory.",
                        "If the contest does not allow AI use, your account may be penalized.",
                    ]
                ),
                SUBMISSION_CONFIRMATION,
                provided=args.confirm_submit,
                option_name="--confirm-submit",
            )

        result, _failed_tasks = _run_ai_batch_for_tasks(
            contest_id=contest_id,
            task_dirs=task_dirs,
            test=args.test,
            submit=args.submit,
            watch=args.watch,
            retry_on_verdict=args.retry_on_verdict,
            watch_interval=args.watch_interval,
            provider=args.provider,
            model=args.model,
            output=args.output,
            allow_ai_submit=args.allow_ai_submit,
            error=args.error,
            timeout=args.timeout,
            expand_output=args.expand_output,
            copy=args.copy,
            submit_url=args.submit_url,
            submit_language=args.submit_language,
            submit_python_version=args.submit_python_version,
            submit_python_interpreter=args.submit_python_interpreter,
            submit_wait=args.submit_wait,
            submit_open=args.submit_open,
            submit_yes=args.submit_yes,
            submit_guess=args.submit_guess,
            submit_dry_run=args.submit_dry_run,
        )
        return result

    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    contest_dir = task_dir.parent
    workspace_root = require_workspace_root(task_dir, None)
    config = load_ai_config(workspace_root)
    if args.retry_on_verdict and not args.submit:
        raise SystemExit("AI verdict retry requires --submit")

    require_ai_execution_flag(args.allow_ai)
    provider, model = resolve_provider_and_model(config, provider=args.provider, model=args.model)
    require_exact_confirmation(
        build_execution_confirmation_message(
            contest_id=contest_dir.name,
            task_name=task_dir.name,
            provider=provider,
            model=model,
        ),
        EXECUTION_CONFIRMATION,
        provided=args.confirm_execute,
        option_name="--confirm-execute",
    )

    output_name = args.output or config.output
    output_path = (task_dir / output_name).resolve()
    prompt = build_problem_prompt(task_dir)
    if args.submit:
        if not args.allow_ai_submit:
            raise SystemExit("AI submission requires --allow-ai-submit")

        policy = load_ai_policy(contest_dir)
        if policy.submission != "allowed":
            raise SystemExit(
                "AI submission is blocked unless contest.cp.json sets ai_policy.submission = \"allowed\" after you verify the contest rules"
            )

        require_exact_confirmation(
            build_submission_confirmation_message(
                contest_id=contest_dir.name,
                task_name=task_dir.name,
                policy=policy,
            ),
            SUBMISSION_CONFIRMATION,
            provided=args.confirm_submit,
            option_name="--confirm-submit",
        )

    total_submission_attempts = config.max_submission_attempts if args.retry_on_verdict else 1
    for submission_attempt in range(1, total_submission_attempts + 1):
        test_failed_exc: subprocess.CalledProcessError | None = None
        test_directive = AITestDirective()
        for attempt in range(1, config.max_attempts + 1):
            if provider == "ollama":
                base_url = config.ollama.base_url
                think = config.ollama.think
            else:
                base_url = config.openai.base_url
                think = "n/a"
            print(
                "Sending AI request:"
                f" provider={provider}"
                f" model={model}"
                f" url={base_url}"
                f" prompt_chars={len(prompt)}"
                f" think={think}"
                f" timeout={config.request_timeout}"
                f" attempt={attempt}/{config.max_attempts}"
                f" submission_attempt={submission_attempt}/{total_submission_attempts}"
            )
            response = generate_solution(provider=provider, model=model, prompt=prompt, config=config)
            print("Received AI response")
            if response.timed_out:
                if attempt >= config.max_attempts:
                    raise SystemExit("AI generation timed out before producing a complete response")
                print("AI generation timed out; regenerating with partial output and timeout feedback")
                prompt = build_retry_prompt(
                    build_problem_prompt(task_dir),
                    previous_code=response.text,
                    feedback=(
                        "The previous generation timed out before completion.\n"
                        "Reduce comment-heavy thinking or step-by-step reasoning inside the code.\n"
                        "Keep comments minimal and only when they are necessary."
                    ),
                    attempt=attempt,
                    failure_label="generation timeout",
                )
                continue
            directive, plain_source = extract_ai_test_directive(extract_code(response.text))
            source = add_generated_code_metadata(
                plain_source,
                provider=provider,
                model=model,
                contest_id=contest_dir.name,
                task_name=task_dir.name,
                directive=directive,
            )
            print("Validating generated code")
            issues = validate_generated_code(source)
            if issues:
                print("Generated code failed safety checks:")
                for issue in issues:
                    print(f"  {issue}")
                if attempt >= config.max_attempts:
                    raise SystemExit("generated code failed safety checks:\n- " + "\n- ".join(issues))
                print("Regenerating with safety feedback")
                prompt = build_retry_prompt(
                    build_problem_prompt(task_dir),
                    previous_code=source,
                    feedback="\n".join(f"- {issue}" for issue in issues),
                    attempt=attempt,
                    failure_label="safety checks",
                )
                continue

            print(f"Writing generated code to {output_path}")
            output_path.write_text(source, encoding="utf-8")
            output_path.chmod(0o755)
            print(f"Generated AI solution: {output_path}")
            test_directive = directive

            if args.test or args.submit:
                if directive.mode == "special_judge":
                    _generate_ai_auxiliary_file(
                        task_dir=task_dir,
                        path=task_dir / "spj.py",
                        mode="special_judge",
                        provider=provider,
                        model=model,
                        config=config,
                        solution_source=plain_source,
                    )
                elif directive.mode == "interactive":
                    _generate_ai_auxiliary_file(
                        task_dir=task_dir,
                        path=task_dir / "interactive_judge.py",
                        mode="interactive",
                        provider=provider,
                        model=model,
                        config=config,
                        solution_source=plain_source,
                    )

            if not args.test and not args.submit:
                return 0

            test_args = argparse.Namespace(
                script=str(output_path),
                error=args.error or test_directive.error,
                timeout=args.timeout,
                judge_command=(f"{sys.executable} spj.py" if test_directive.mode == "special_judge" else None),
                interactive_judge=(f"{sys.executable} interactive_judge.py" if test_directive.mode == "interactive" else None),
                output=args.expand_output,
                copy=args.copy,
                submit=False,
                watch=False,
                watch_interval=2.0,
                submit_url=None,
                submit_language=None,
                submit_python_version=None,
                submit_python_interpreter=None,
                submit_wait=None,
                submit_open=None,
                submit_yes=None,
                submit_guess=None,
                submit_dry_run=False,
            )
            try:
                command_test(test_args)
                test_failed_exc = None
                break
            except subprocess.CalledProcessError as exc:
                test_failed_exc = exc
                if attempt >= config.max_attempts:
                    raise
                print("Sample tests failed; regenerating with test feedback")
                prompt = build_retry_prompt(
                    build_problem_prompt(task_dir),
                    previous_code=source,
                    feedback=exc.output or "",
                    attempt=attempt,
                    failure_label="sample tests",
                )

        if test_failed_exc is not None:
            raise test_failed_exc

        if not args.submit:
            return 0

        submit_args = argparse.Namespace(
            script=output_path.name,
            task_dir=str(task_dir),
            url=args.submit_url,
            output=args.expand_output,
            language=args.submit_language,
            python_version=args.submit_python_version,
            python_interpreter=args.submit_python_interpreter,
            wait=args.submit_wait,
            open=args.submit_open,
            yes=args.submit_yes,
            guess=args.submit_guess,
            dry_run=args.submit_dry_run,
        )
        submit_result = command_submit(submit_args)
        if args.submit_dry_run:
            return submit_result
        if not args.watch and not args.retry_on_verdict:
            return submit_result

        status_data = _watch_submission_until_final(task_dir, interval=args.watch_interval or config.watch_interval)
        final_status = str(status_data["status"])
        if final_status == "AC":
            return 0
        if not args.retry_on_verdict or final_status not in config.submission_retry_verdicts or submission_attempt >= total_submission_attempts:
            return 1
        print(f"Submission verdict {final_status}; regenerating with submission feedback")
        prompt = build_retry_prompt(
            build_problem_prompt(task_dir),
            previous_code=output_path.read_text(encoding="utf-8"),
            feedback=build_submission_feedback(status_data),
            attempt=submission_attempt,
            failure_label="hidden judge verdict",
        )

    return 1


def _resolve_submission_target(args: argparse.Namespace) -> tuple[Path | None, str]:
    task_dir = require_task_dir(Path.cwd(), args.task_dir) if args.task_dir is not None else find_task_dir(Path.cwd())
    if args.url is not None:
        return task_dir, args.url
    if task_dir is None:
        raise SystemExit("failed to locate task directory; specify --task-dir or --url")
    state = load_latest_submission_state(task_dir)
    submission_url = state.get("submission_url")
    if not isinstance(submission_url, str) or not submission_url:
        raise SystemExit("latest submission state is missing submission_url")
    return task_dir, submission_url


def _print_submission_status(status_data: dict[str, object]) -> None:
    print(f"Submission: {status_data['submission_url']}")
    print(f"Status: {status_data['status']}")
    if status_data.get("score"):
        print(f"Score: {status_data['score']}")
    if status_data.get("exec_time"):
        print(f"Execution Time: {status_data['exec_time']}")
    if status_data.get("memory"):
        print(f"Memory: {status_data['memory']}")


def _watch_submission_until_final(task_dir: Path, *, interval: float) -> dict[str, object]:
    latest_state = load_latest_submission_state(task_dir)
    submission_url = latest_state.get("submission_url")
    if not isinstance(submission_url, str) or not submission_url:
        raise SystemExit("latest submission state is missing submission_url")

    last_status: str | None = None
    while True:
        status_data = fetch_submission_status(submission_url)
        latest_state.update(status_data)
        save_latest_submission_state(task_dir, latest_state)

        current_status = str(status_data["status"])
        if current_status != last_status:
            _print_submission_status(status_data)
            last_status = current_status

        if bool(status_data.get("finished")) or is_final_submission_status(current_status):
            return status_data
        time.sleep(interval)


def _generate_ai_auxiliary_file(
    *,
    task_dir: Path,
    path: Path,
    mode: str,
    provider: str,
    model: str,
    config,
    solution_source: str,
) -> None:
    prompt = build_auxiliary_judge_prompt(task_dir, solution_source=solution_source, mode=mode)
    for attempt in range(1, config.max_attempts + 1):
        response = generate_solution(provider=provider, model=model, prompt=prompt, config=config)
        if response.timed_out:
            if attempt >= config.max_attempts:
                raise SystemExit(f"AI generation timed out before producing {path.name}")
            prompt = build_retry_prompt(
                build_auxiliary_judge_prompt(task_dir, solution_source=solution_source, mode=mode),
                previous_code=response.text,
                feedback="The previous auxiliary judge generation timed out. Keep the script concise.",
                attempt=attempt,
                failure_label="auxiliary generation timeout",
            )
            continue

        auxiliary_source = extract_code(response.text)
        issues = validate_auxiliary_code(auxiliary_source)
        if issues:
            if attempt >= config.max_attempts:
                raise SystemExit(f"generated {path.name} failed safety checks:\n- " + "\n- ".join(issues))
            prompt = build_retry_prompt(
                build_auxiliary_judge_prompt(task_dir, solution_source=solution_source, mode=mode),
                previous_code=auxiliary_source,
                feedback="\n".join(f"- {issue}" for issue in issues),
                attempt=attempt,
                failure_label="auxiliary safety checks",
            )
            continue

        path.write_text(auxiliary_source, encoding="utf-8")
        path.chmod(0o755)
        print(f"Generated AI auxiliary file: {path}")
        return

    raise SystemExit(f"failed to generate {path.name}")


def command_status(args: argparse.Namespace) -> int:
    task_dir, submission_url = _resolve_submission_target(args)
    status_data = fetch_submission_status(submission_url)
    if task_dir is not None:
        latest_state = load_latest_submission_state(task_dir) if latest_submission_state_path(task_dir).is_file() else {}
        latest_state.update(status_data)
        save_latest_submission_state(task_dir, latest_state)
    _print_submission_status(status_data)
    return 0


def command_watch(args: argparse.Namespace) -> int:
    task_dir, submission_url = _resolve_submission_target(args)
    last_status: str | None = None
    while True:
        status_data = fetch_submission_status(submission_url)
        if task_dir is not None:
            latest_state = load_latest_submission_state(task_dir) if latest_submission_state_path(task_dir).is_file() else {}
            latest_state.update(status_data)
            save_latest_submission_state(task_dir, latest_state)

        current_status = str(status_data["status"])
        if current_status != last_status:
            _print_submission_status(status_data)
            last_status = current_status

        if bool(status_data.get("finished")) or is_final_submission_status(current_status):
            return 0 if current_status == "AC" else 1
        time.sleep(args.interval)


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
    new_parser.add_argument("--ai-submission", choices=["allowed", "forbidden", "unknown"])
    new_parser.add_argument("--ai-notes")
    new_parser.add_argument("--allow-ai", action="store_true")
    new_parser.add_argument("--ai-solve-all", action="store_true")
    new_parser.add_argument("--test", action=argparse.BooleanOptionalAction, default=False)
    new_parser.add_argument("--submit", action=argparse.BooleanOptionalAction, default=False)
    new_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    new_parser.add_argument("--retry-on-verdict", action="store_true")
    new_parser.add_argument("--watch-interval", type=float)
    new_parser.add_argument("--ai-confirm-execute-all")
    new_parser.add_argument("--ai-confirm-submit-all")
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

    auth_parser = subparsers.add_parser("auth", help="check or refresh AtCoder login state for oj")
    auth_subparsers = auth_parser.add_subparsers(dest="auth_command", required=True)

    auth_check_parser = auth_subparsers.add_parser("check", help="check whether oj can access AtCoder with the current cookie")
    auth_check_parser.add_argument("--url", default="https://atcoder.jp/")
    auth_check_parser.set_defaults(func=command_auth_check)

    auth_login_parser = auth_subparsers.add_parser("login", help="run oj login for AtCoder")
    auth_login_parser.add_argument("--url", default="https://atcoder.jp/")
    auth_login_parser.add_argument("--use-browser", choices=("always", "auto", "never"), default="always")
    auth_login_parser.set_defaults(func=command_auth_login)

    auth_import_cookie_parser = auth_subparsers.add_parser("import-cookie", help="import REVEL_SESSION into oj cookie.jar via aclogin")
    auth_import_cookie_parser.add_argument("--cookie-path")
    auth_import_cookie_parser.set_defaults(func=command_auth_import_cookie)

    main_parser = subparsers.add_parser("main", help="save, list, delete, and switch main.py implementations")
    main_subparsers = main_parser.add_subparsers(dest="main_command", required=True)

    main_save_parser = main_subparsers.add_parser("save", help="save the current main.py without replacing it")
    main_save_parser.add_argument("name", nargs="?")
    main_save_parser.add_argument("--task-dir")
    main_save_parser.add_argument("--script", default="main.py")
    main_save_parser.set_defaults(func=command_main_save)

    main_new_parser = main_subparsers.add_parser("new", help="create a fresh main.py, optionally saving the current one first")
    main_new_parser.add_argument("--task-dir")
    main_new_parser.add_argument("--script", default="main.py")
    main_new_parser.add_argument("--save-current", choices=("ask", "always", "never"), default="ask")
    main_new_parser.set_defaults(func=command_main_new)

    main_list_parser = main_subparsers.add_parser("list", help="list saved main.py implementations")
    main_list_parser.add_argument("--task-dir")
    main_list_parser.add_argument("--script", default="main.py")
    main_list_parser.set_defaults(func=command_main_list)

    main_delete_parser = main_subparsers.add_parser("delete", help="delete one saved main.py implementation")
    main_delete_parser.add_argument("selector")
    main_delete_parser.add_argument("--task-dir")
    main_delete_parser.add_argument("--script", default="main.py")
    main_delete_parser.set_defaults(func=command_main_delete)

    main_purge_parser = main_subparsers.add_parser("purge", help="delete all saved main.py implementations")
    main_purge_parser.add_argument("--task-dir")
    main_purge_parser.add_argument("--script", default="main.py")
    main_purge_parser.add_argument("--yes", action="store_true")
    main_purge_parser.set_defaults(func=command_main_purge)

    main_use_parser = main_subparsers.add_parser("use", help="switch main.py to a saved implementation, optionally saving the current one first")
    main_use_parser.add_argument("selector")
    main_use_parser.add_argument("--save-as")
    main_use_parser.add_argument("--task-dir")
    main_use_parser.add_argument("--script", default="main.py")
    main_use_parser.add_argument("--save-current", choices=("ask", "always", "never"), default="ask")
    main_use_parser.set_defaults(func=command_main_use)

    open_parser = subparsers.add_parser("open", help="print the path to a task directory or file")
    open_parser.add_argument("label", nargs="?")
    open_parser.add_argument("--contest-dir")
    open_parser.add_argument("--file")
    open_parser.add_argument("--layout")
    open_parser.add_argument("--print-path", action=argparse.BooleanOptionalAction, default=None)
    open_parser.add_argument("--open", dest="open_target", action=argparse.BooleanOptionalAction, default=False)
    open_parser.add_argument("--reveal", action=argparse.BooleanOptionalAction, default=False)
    open_parser.add_argument("--code", action=argparse.BooleanOptionalAction, default=False)
    open_parser.set_defaults(func=command_open)

    switch_parser = subparsers.add_parser("switch", help="switch an existing editor/session to another task via a configured layout")
    switch_parser.add_argument("label")
    switch_parser.add_argument("--contest-dir")
    switch_parser.add_argument("--layout")
    switch_parser.set_defaults(func=command_switch)

    expand_parser = subparsers.add_parser("expand", help="expand cplib imports for submission")
    expand_parser.add_argument("script", nargs="?", default="main.py")
    expand_parser.add_argument("--output", default="submit.py")
    expand_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    expand_parser.set_defaults(func=command_expand)

    ai_parser = subparsers.add_parser("ai", help="generate an AI-written solution with guarded execution")
    ai_subparsers = ai_parser.add_subparsers(dest="ai_command", required=True)

    ai_solve_parser = ai_subparsers.add_parser("solve", help="generate a Python solution from the fetched problem statement")
    ai_solve_parser.add_argument("--all", action="store_true")
    ai_solve_parser.add_argument("--contest-dir")
    ai_solve_parser.add_argument("--task-dir")
    ai_solve_parser.add_argument("--provider", choices=["openai", "ollama"])
    ai_solve_parser.add_argument("--model")
    ai_solve_parser.add_argument("--output")
    ai_solve_parser.add_argument("--allow-ai", action="store_true")
    ai_solve_parser.add_argument("--confirm-execute")
    ai_solve_parser.add_argument("--test", action=argparse.BooleanOptionalAction, default=False)
    ai_solve_parser.add_argument("--submit", action=argparse.BooleanOptionalAction, default=False)
    ai_solve_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    ai_solve_parser.add_argument("--retry-on-verdict", action="store_true")
    ai_solve_parser.add_argument("--watch-interval", type=float)
    ai_solve_parser.add_argument("--allow-ai-submit", action="store_true")
    ai_solve_parser.add_argument("--confirm-submit")
    ai_solve_parser.add_argument("-e", "--error")
    ai_solve_parser.add_argument("-t", "--timeout", type=float, default=2.0)
    ai_solve_parser.add_argument("--expand-output", default="submit.py")
    ai_solve_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    ai_solve_parser.add_argument("--submit-url")
    ai_solve_parser.add_argument("--submit-language")
    ai_solve_parser.add_argument("--submit-python-version", choices=["2", "3", "auto", "all"])
    ai_solve_parser.add_argument("--submit-python-interpreter", choices=["cpython", "pypy", "all"])
    ai_solve_parser.add_argument("--submit-wait", type=float)
    ai_solve_parser.add_argument("--submit-open", action=argparse.BooleanOptionalAction, default=None)
    ai_solve_parser.add_argument("--submit-yes", action=argparse.BooleanOptionalAction, default=None)
    ai_solve_parser.add_argument("--submit-guess", action=argparse.BooleanOptionalAction, default=None)
    ai_solve_parser.add_argument("--submit-dry-run", action="store_true")
    ai_solve_parser.set_defaults(func=command_ai_solve)

    test_parser = subparsers.add_parser("test", help="run sample tests with oj")
    test_parser.add_argument("script", nargs="?", default="main.py")
    test_parser.add_argument("-e", "--error")
    test_parser.add_argument("-t", "--timeout", type=float, default=2.0)
    test_parser.add_argument("--judge-command")
    test_parser.add_argument("--interactive-judge")
    test_parser.add_argument("--output", default="submit.py")
    test_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    test_parser.add_argument("--submit", action=argparse.BooleanOptionalAction, default=False)
    test_parser.add_argument("--submit-url")
    test_parser.add_argument("--submit-language")
    test_parser.add_argument("--submit-python-version", choices=["2", "3", "auto", "all"])
    test_parser.add_argument("--submit-python-interpreter", choices=["cpython", "pypy", "all"])
    test_parser.add_argument("--submit-wait", type=float)
    test_parser.add_argument("--submit-open", action=argparse.BooleanOptionalAction, default=None)
    test_parser.add_argument("--submit-yes", action=argparse.BooleanOptionalAction, default=None)
    test_parser.add_argument("--submit-guess", action=argparse.BooleanOptionalAction, default=None)
    test_parser.add_argument("--submit-dry-run", action="store_true")
    test_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    test_parser.add_argument("--watch-interval", type=float, default=2.0)
    test_parser.set_defaults(func=command_test)

    submit_parser = subparsers.add_parser("submit", help="submit the current task with oj")
    submit_parser.add_argument("script", nargs="?", default="main.py")
    submit_parser.add_argument("--task-dir")
    submit_parser.add_argument("--url")
    submit_parser.add_argument("--output", default="submit.py")
    submit_parser.add_argument("--language")
    submit_parser.add_argument("--python-version", choices=["2", "3", "auto", "all"])
    submit_parser.add_argument("--python-interpreter", choices=["cpython", "pypy", "all"])
    submit_parser.add_argument("--wait", type=float)
    submit_parser.add_argument("--open", action=argparse.BooleanOptionalAction, default=None)
    submit_parser.add_argument("--yes", action=argparse.BooleanOptionalAction, default=None)
    submit_parser.add_argument("--guess", action=argparse.BooleanOptionalAction, default=None)
    submit_parser.add_argument("--dry-run", action="store_true")
    submit_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    submit_parser.add_argument("--watch-interval", type=float, default=2.0)
    submit_parser.set_defaults(func=command_submit)

    status_parser = subparsers.add_parser("status", help="show the latest saved submission status")
    status_parser.add_argument("--task-dir")
    status_parser.add_argument("--url")
    status_parser.set_defaults(func=command_status)

    watch_parser = subparsers.add_parser("watch", help="poll the latest saved submission until it finishes")
    watch_parser.add_argument("--task-dir")
    watch_parser.add_argument("--url")
    watch_parser.add_argument("--interval", type=float, default=2.0)
    watch_parser.set_defaults(func=command_watch)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except subprocess.CalledProcessError as exc:
        return exc.returncode or 1


if __name__ == "__main__":
    sys.exit(main())
