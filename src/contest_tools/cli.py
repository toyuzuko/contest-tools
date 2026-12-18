from __future__ import annotations

import argparse
import ast
import concurrent.futures
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from functools import partial
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from contest_tools import bench, cases, practice, records, safety
from contest_tools.ai import (
    AI_PROVIDERS,
    AITestDirective,
    EXECUTION_CONFIRMATION,
    SUBMISSION_CONFIRMATION,
    SYSTEM_PROMPT,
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
    list_provider_models,
    load_ai_config,
    load_ai_policy,
    require_ai_execution_flag,
    require_exact_confirmation,
    resolve_provider,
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
from contest_tools.network import MAX_RATE_LIMIT_RETRIES, download_slot, wait_for_rate_limit
from contest_tools.shell import run_shell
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
    SubmitDefaults,
    load_contests_dir,
    load_open_layout_config,
    load_submit_defaults,
    load_switch_layout_config,
    load_template_bundle,
)
from contest_tools.workspace import (
    build_project_metadata,
    build_task_entry,
    contest_path,
    discover_task_mapping,
    find_task_dir,
    find_workspace_root,
    load_metadata,
    normalize_label,
    parse_task_labels,
    require_contest_dir,
    require_task_dir,
    require_workspace_root,
    resolve_open_task_dir,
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
    # Configured layouts can contain expanded environment variables.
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
    run_checked_live([sys.executable, "-m", "onlinejudge_command.main", *args], cwd=cwd)


def _is_no_sample_download_error(exc: subprocess.CalledProcessError) -> bool:
    output = exc.output
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    if not isinstance(output, str):
        return False
    return re.search(r"\b(?:sample not found|no sample cases? found|sample cases? not found)\b", output, re.IGNORECASE) is not None


def _is_rate_limit_download_error(exc: subprocess.CalledProcessError) -> bool:
    # oj prints requests' HTTPError; do not match a task URL merely containing 429.
    for output in (exc.output, exc.stderr):
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        if isinstance(output, str) and re.search(
            r"\b(?:429\s+Client Error|HTTP(?:\s+Error)?\s+429|429\s+Too Many Requests)\b",
            output,
            re.IGNORECASE,
        ):
            return True
    return False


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
        path = Path(env).expanduser().resolve()
        return path if path.is_file() and os.access(path, os.X_OK) else None

    start = start.resolve()
    repo_root = Path(__file__).resolve().parents[2]
    for base in dict.fromkeys([start, *start.parents, repo_root.parent]):
        root = base / "cplib"
        for relative_path in ("expander.sh", "expander/cplib-expander.sh"):
            candidate = root / relative_path
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate.resolve()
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
_AHC_SCORE_PATTERN = re.compile(r"Score\s*=\s*([+-]?(?:\d+(?:\.\d+)?(?:[eE][+-]?\d+)?))")
_AHC_METRIC_PREFIX = "ct-ahc:"
_AHC_DEFAULT_COLUMNS = ("case", "score", "elapsed")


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


def _sample_files(directory: Path) -> set[Path]:
    return {
        path for path in directory.glob("sample-*")
        if path.is_file() and re.fullmatch(r"sample-[0-9]+\.(in|out)", path.name)
    }


def download_task_samples(url: str, task_dir: Path) -> None:
    test_dir = task_dir / "test"
    test_dir.mkdir(exist_ok=True)
    retry = 0
    while True:
        try:
            with TemporaryDirectory(dir=task_dir, prefix=".ct-samples-") as temp:
                staging = Path(temp)
                with download_slot(url):
                    run_oj_command(["download", url, "-d", str(staging), "-f", "sample-%i.%e"], cwd=task_dir)
                samples = _sample_files(staging)
                if not any(path.suffix == ".in" for path in samples):
                    raise SystemExit(f"oj produced no sample inputs for {url}")
                stale = _sample_files(test_dir)
                for path in samples:
                    target = test_dir / path.name
                    path.replace(target)
                    stale.discard(target)
                for path in stale:
                    path.unlink()
            return
        except subprocess.CalledProcessError as exc:
            if _is_rate_limit_download_error(exc):
                if retry >= MAX_RATE_LIMIT_RETRIES:
                    raise
                wait_for_rate_limit(url, retry)
                retry += 1
            elif _is_no_sample_download_error(exc):
                for path in _sample_files(test_dir):
                    path.unlink()
                print(f"No sample cases found for {url}")
                return
            else:
                raise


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
            if task_dir.parent != contest_dir or task_dir in seen or not task_dir.is_dir():
                continue
            seen.add(task_dir)
            task_dirs.append(task_dir)
        if task_dirs:
            return task_dirs

    task_dirs: list[Path] = []
    for _label, path in sorted(discover_task_mapping(contest_dir).items()):
        task_dir = (contest_dir / path).resolve()
        if task_dir.parent == contest_dir and task_dir.is_dir():
            task_dirs.append(task_dir)
    return task_dirs


def _run_ai_batch_for_tasks(
    *,
    mode: str,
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
    parallel: int,
) -> tuple[int, list[tuple[str, str]]]:
    mode_parts = ["generate"]
    if test:
        mode_parts.append("test")
    if submit:
        mode_parts.append("submit")

    max_workers = _resolve_ai_batch_parallelism(parallel, task_count=len(task_dirs))
    results: list[_AIBatchTaskResult] = []
    if max_workers == 1:
        for index, task_dir in enumerate(task_dirs):
            result = _run_ai_batch_task(
                index=index,
                task_dir=task_dir,
                mode=mode,
                mode_label="/".join(mode_parts),
                provider=provider,
                model=model,
                output=output,
                test=test,
                submit=submit,
                watch=watch,
                retry_on_verdict=retry_on_verdict,
                watch_interval=watch_interval,
                allow_ai_submit=allow_ai_submit,
                error=error,
                timeout=timeout,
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
            )
            print(result.log, end="")
            results.append(result)
    else:
        original_stdout = sys.stdout
        original_stderr = sys.stderr
        stdout_proxy = _ThreadLocalTextStreamProxy(original_stdout)
        stderr_proxy = _ThreadLocalTextStreamProxy(original_stderr)
        sys.stdout = stdout_proxy
        sys.stderr = stderr_proxy
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(
                        _run_ai_batch_task,
                        index=index,
                        task_dir=task_dir,
                        mode=mode,
                        mode_label="/".join(mode_parts),
                        provider=provider,
                        model=model,
                        output=output,
                        test=test,
                        submit=submit,
                        watch=watch,
                        retry_on_verdict=retry_on_verdict,
                        watch_interval=watch_interval,
                        allow_ai_submit=allow_ai_submit,
                        error=error,
                        timeout=timeout,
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
                        stdout_proxy=stdout_proxy,
                        stderr_proxy=stderr_proxy,
                    )
                    for index, task_dir in enumerate(task_dirs)
                ]
                for future in concurrent.futures.as_completed(futures):
                    result = future.result()
                    print(result.log, end="")
                    results.append(result)
        finally:
            sys.stdout = original_stdout
            sys.stderr = original_stderr

    results.sort(key=lambda result: result.index)
    succeeded_tasks = [result.task_name for result in results if result.succeeded]
    failed_tasks = [(result.task_name, result.detail) for result in results if not result.succeeded]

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


@dataclass(frozen=True)
class _AIBatchTaskResult:
    index: int
    task_name: str
    succeeded: bool
    detail: str
    log: str


class _ThreadLocalTextStreamProxy:
    def __init__(self, default_stream) -> None:
        self._default_stream = default_stream
        self._local = threading.local()

    def push_target(self, stream) -> None:
        stack = getattr(self._local, "stack", None)
        if stack is None:
            stack = []
            self._local.stack = stack
        stack.append(stream)

    def pop_target(self) -> None:
        stack = getattr(self._local, "stack", None)
        if stack:
            stack.pop()

    def _target(self):
        stack = getattr(self._local, "stack", None)
        if stack:
            return stack[-1]
        return self._default_stream

    def write(self, data: str) -> int:
        return self._target().write(data)

    def flush(self) -> None:
        self._target().flush()

    def isatty(self) -> bool:
        target = self._target()
        isatty = getattr(target, "isatty", None)
        if callable(isatty):
            return bool(isatty())
        return False

    @property
    def encoding(self):
        return getattr(self._default_stream, "encoding", None)

    def __getattr__(self, name: str):
        return getattr(self._default_stream, name)


@contextmanager
def _capture_thread_output(stdout_proxy: _ThreadLocalTextStreamProxy, stderr_proxy: _ThreadLocalTextStreamProxy):
    buffer = StringIO()
    stdout_proxy.push_target(buffer)
    stderr_proxy.push_target(buffer)
    try:
        yield buffer
    finally:
        stderr_proxy.pop_target()
        stdout_proxy.pop_target()


def _resolve_ai_batch_parallelism(parallel: int, *, task_count: int) -> int:
    if parallel < 0:
        raise SystemExit("--parallel must be 0 or greater")
    if task_count <= 1:
        return 1
    if parallel == 0:
        cpu_count = os.cpu_count() or 1
        return max(1, min(task_count, cpu_count))
    return max(1, min(task_count, parallel))


def _build_ai_batch_args(
    *,
    mode: str,
    task_dir: Path,
    provider: str | None,
    model: str | None,
    output: str | None,
    test: bool,
    submit: bool,
    watch: bool,
    retry_on_verdict: bool,
    watch_interval: float | None,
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
    parallel: int = 1,
) -> argparse.Namespace:
    return argparse.Namespace(
        task_dir=str(task_dir),
        provider=provider,
        model=model,
        output=output,
        mode=mode,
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
        parallel=parallel,
        all=False,
        contest_dir=None,
    )


def _run_ai_batch_task(
    *,
    index: int,
    task_dir: Path,
    mode: str,
    mode_label: str,
    provider: str | None,
    model: str | None,
    output: str | None,
    test: bool,
    submit: bool,
    watch: bool,
    retry_on_verdict: bool,
    watch_interval: float | None,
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
    stdout_proxy: _ThreadLocalTextStreamProxy | None = None,
    stderr_proxy: _ThreadLocalTextStreamProxy | None = None,
) -> _AIBatchTaskResult:
    buffer = StringIO()
    if stdout_proxy is not None and stderr_proxy is not None:
        capture_context = _capture_thread_output(stdout_proxy, stderr_proxy)
    else:
        capture_context = nullcontext(buffer)
    with capture_context as captured_buffer:
        buffer = captured_buffer
        redirect_context = nullcontext()
        if stdout_proxy is None or stderr_proxy is None:
            redirect_context = redirect_stdout(buffer)
        with redirect_context:
            stderr_context = nullcontext()
            if stdout_proxy is None or stderr_proxy is None:
                stderr_context = redirect_stderr(buffer)
            with stderr_context:
                print()
                print(f"=== AI Batch Start: {task_dir.name} ({mode_label}) ===")
                ai_args = _build_ai_batch_args(
                    mode=mode,
                    task_dir=task_dir,
                    provider=provider,
                    model=model,
                    output=output,
                    test=test,
                    submit=submit,
                    watch=watch,
                    retry_on_verdict=retry_on_verdict,
                    watch_interval=watch_interval,
                    allow_ai_submit=allow_ai_submit,
                    error=error,
                    timeout=timeout,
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
                    parallel=1,
                )
                try:
                    result = command_ai_solve(ai_args)
                    if result != 0:
                        detail = f"AI solve returned exit code {result}"
                        print(f"=== AI Batch Failed: {task_dir.name} ===")
                        print(detail)
                        print(f"Skipping {task_dir.name} and continuing")
                        return _AIBatchTaskResult(
                            index=index,
                            task_name=task_dir.name,
                            succeeded=False,
                            detail=detail,
                            log=buffer.getvalue(),
                        )
                    print(f"=== AI Batch Success: {task_dir.name} ===")
                    return _AIBatchTaskResult(
                        index=index,
                        task_name=task_dir.name,
                        succeeded=True,
                        detail="",
                        log=buffer.getvalue(),
                    )
                except subprocess.CalledProcessError as exc:
                    detail = exc.output.strip() if isinstance(exc.output, str) and exc.output.strip() else str(exc)
                    print(f"=== AI Batch Failed: {task_dir.name} ===")
                    print(detail)
                    print(f"Skipping {task_dir.name} and continuing")
                    return _AIBatchTaskResult(
                        index=index,
                        task_name=task_dir.name,
                        succeeded=False,
                        detail=detail,
                        log=buffer.getvalue(),
                    )
                except SystemExit as exc:
                    detail = str(exc) or f"SystemExit({exc.code})"
                    print(f"=== AI Batch Failed: {task_dir.name} ===")
                    print(detail)
                    print(f"Skipping {task_dir.name} and continuing")
                    return _AIBatchTaskResult(
                        index=index,
                        task_name=task_dir.name,
                        succeeded=False,
                        detail=detail,
                        log=buffer.getvalue(),
                    )


def command_new(args: argparse.Namespace) -> int:
    workspace_root = require_workspace_root(Path.cwd(), args.workspace)
    templates = load_template_bundle(workspace_root)
    contest_id = args.contest_id
    contest_dir = contest_path(workspace_root, contest_id, for_new=True)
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
        if safety.mode_for(args, contest_dir) == "contest":
            raise SystemExit("AI OFF: choose a verified mode before --ai-solve-all")

    contest, fetched_tasks = fetch_contest_metadata(contest_id)
    fetched_by_label = {normalize_label(task["label"]): task for task in fetched_tasks}
    labels = parse_task_labels(args.tasks, contest_id) if args.tasks is not None else [task["label"] for task in fetched_tasks]
    contest_dir.mkdir(parents=True, exist_ok=True)
    task_entries: list[dict] = []
    created_tasks: list[tuple[Path, str]] = []

    for label in labels:
        normalized = normalize_label(label)
        task_dir = contest_dir / label
        if task_dir.resolve().parent != contest_dir.resolve() or task_dir.is_symlink():
            raise SystemExit(f"invalid task directory: {label}")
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
    old = safety.read_state(metadata_path)
    ai_policy = old.get("ai_policy")
    if args.ai_submission is not None or args.ai_notes is not None or args.ai_execution is not None:
        ai_policy = dict(ai_policy or {})
        ai_policy["submission"] = args.ai_submission or ai_policy.get("submission", "unknown")
        if args.ai_execution is not None:
            ai_policy["execution"] = args.ai_execution
        if args.ai_notes is not None:
            ai_policy["notes"] = args.ai_notes

    metadata = build_project_metadata(contest, task_entries, ai_policy=ai_policy)
    if not contest_dir.is_relative_to(workspace_root):
        metadata["workspace_root"] = os.path.relpath(workspace_root, contest_dir)
    write_json(metadata_path, metadata)
    if args.ai_solve_all:
        mode = safety.mode_for(args, contest_dir)
        safety.require_ai(contest_dir, mode)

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
            mode=mode,
            contest_id=contest_id,
            task_dirs=[task_dir for task_dir, _task_url in created_tasks],
            test=args.test,
            submit=args.submit,
            watch=args.watch,
            retry_on_verdict=args.retry_on_verdict,
            watch_interval=args.watch_interval,
            provider=args.provider,
            model=args.model,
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
            parallel=args.parallel,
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

    previous = cases.log_files(tester_path.parent)
    if (tester_path.parent / "main.py").exists():
        safety.guard_script(args, tester_path.parent, tester_path.parent / "main.py")
    if not overrides:
        try:
            run_checked([sys.executable, tester_path.name], cwd=tester_path.parent)
        finally:
            cases.collect(tester_path.parent, previous, cases.configured_seed(tester_path))
        return 0

    from cplib.tools.tester import run_tester

    config = load_tester_config(tester_path)
    config.update(overrides)
    prev_cwd = Path.cwd()
    try:
        os.chdir(tester_path.parent)
        return 0 if run_tester(**config) else 1
    finally:
        os.chdir(prev_cwd)
        cases.collect(tester_path.parent, previous, config.get("random_seed", 0))


def command_random(args: argparse.Namespace) -> int:
    if args.action in (None, "init"):
        if args.script is not None:
            raise SystemExit("`ct random init` does not accept a script argument")
        return command_random_init(args)
    if args.action == "test":
        return command_random_test(args)
    return cases.failure(args)


def command_doctor(_: argparse.Namespace) -> int:
    checks: list[tuple[str, bool, str]] = []

    workspace_root = find_workspace_root(Path.cwd())
    if workspace_root is None:
        checks.append(("workspace", False, "failed to locate workspace root"))
    else:
        try:
            checks.append(("workspace", True, f"{workspace_root} (contests: {load_contests_dir(workspace_root)})"))
        except SystemExit as exc:
            checks.append(("workspace", False, str(exc)))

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
    checks.append(("cplib-expander", expander is not None, str(expander) if expander is not None else "not found or not executable"))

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
        status = "OK" if ok else ("SKIP" if name == "pbcopy" else "NG")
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


def _launch_layout(layout: OpenLayout, contest_dir: Path, task_dir: Path, target: Path, args: argparse.Namespace) -> None:
    context = _build_open_layout_context(contest_dir, task_dir, target)
    command = safety.editor_command(_format_open_layout_command(layout, context), contest_dir, args)
    try:
        run_checked(command, cwd=task_dir)
    except (OSError, ValueError):
        # Even the executable path may come from an environment variable.
        raise SystemExit("Could not launch editor. Check the layout and executable path.") from None


def command_open(args: argparse.Namespace) -> int:
    contest_dir, task_dir = resolve_open_task_dir(Path.cwd(), args.contest_dir, args.label)
    target = task_dir
    if args.file is not None:
        target = target / args.file
    if not target.exists():
        raise SystemExit(f"path not found: {target}")

    layout = None
    workspace_root = require_workspace_root(task_dir, None)
    open_layout_config = load_open_layout_config(workspace_root)
    layout_name = args.layout
    if layout_name is None and not (args.code or args.open_target or args.reveal):
        layout_name = open_layout_config.default_layout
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
        _launch_layout(layout, contest_dir, task_dir, target, args)
        return 0

    if args.reveal:
        if sys.platform == "darwin":
            run_optional_launcher(["open", "-R", str(target)], tool_name="Finder reveal")
        else:
            run_optional_launcher(["xdg-open", str(target.parent)], tool_name="xdg-open")

    if args.open_target:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        run_optional_launcher([opener, str(target)], tool_name=opener)

    if args.code:
        run_optional_launcher(safety.editor_command(["code", str(target)], contest_dir, args), tool_name="VS Code")

    return 0


def command_switch(args: argparse.Namespace) -> int:
    contest_dir, task_dir = resolve_open_task_dir(Path.cwd(), args.contest_dir, args.label)
    workspace_root = require_workspace_root(task_dir, None)
    switch_layout_config = load_switch_layout_config(workspace_root)
    layout_name = args.layout or switch_layout_config.default_layout
    if layout_name is None:
        raise SystemExit("switch layout is required; pass --layout or configure switch.default_layout")
    layout = switch_layout_config.layouts.get(layout_name)
    if layout is None:
        raise SystemExit(f"switch layout not found: {layout_name}")

    _launch_layout(layout, contest_dir, task_dir, task_dir, args)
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
            raise SystemExit("failed to locate an executable cplib expander.sh; check CPLIB_EXPANDER or place ../cplib next to the workspace")
        flags = []
        if args.include_original:
            flags.append("--include-original")
        if args.strip_comments:
            flags.append("--strip-comments")
        run_checked([str(expander), *flags, str(script_path), str(output_path)], cwd=script_path.parent)
    else:
        shutil.copyfile(script_path, output_path)
        print(f"Copied {script_path.name} to {output_path.name} (no cplib imports found)")

    if output_path.is_file() and safety.generated(script_path.parent, script_path):
        data = output_path.read_bytes()
        if safety.MARKER not in data:
            output_path.write_bytes(safety.MARKER + b"\n" + data)
        safety.remember_generated(output_path.parent, output_path)
    if args.copy:
        safety.guard_script(args, script_path.parent, script_path)
        copy_to_clipboard(output_path)
    return 0


def _expand_for_run(args: argparse.Namespace, script_path: Path, output_path: Path) -> Path:
    expand_args = argparse.Namespace(
        script=str(script_path),
        output=str(output_path),
        copy=False,
        include_original=args.include_original,
        strip_comments=args.strip_comments,
    )
    command_expand(expand_args)
    return output_path


def _prepare_test_script(args: argparse.Namespace, script_path: Path) -> Path:
    if args.no_expand:
        if args.include_original or args.strip_comments:
            raise SystemExit("--no-expand cannot be combined with --include-original or --strip-comments")
        if args.submit and has_cplib_imports(script_path):
            raise SystemExit("--no-expand cannot be combined with --submit for a script that imports cplib")
        return script_path
    if not has_cplib_imports(script_path):
        return script_path
    return _expand_for_run(args, script_path, script_path.with_name(args.output))


def build_submit_args_from_test(
    args: argparse.Namespace, *, task_dir: Path, script_path: Path, expand_output: str
) -> argparse.Namespace:
    return argparse.Namespace(
        mode=safety.mode_for(args, task_dir.parent),
        original=getattr(args, "original", script_path),
        script=script_path.name if script_path.parent == task_dir else str(script_path),
        task_dir=str(task_dir),
        url=args.submit_url,
        output=expand_output,
        include_original=False,
        strip_comments=False,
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


def resolve_submit_settings(defaults: SubmitDefaults, args: argparse.Namespace) -> dict[str, object]:
    return {
        "language": args.language if args.language is not None else defaults.language,
        "python_version": args.python_version if args.python_version is not None else (defaults.python_version or "auto"),
        "python_interpreter": args.python_interpreter if args.python_interpreter is not None else (defaults.python_interpreter or "pypy"),
        "wait": args.wait if args.wait is not None else (defaults.wait if defaults.wait is not None else 0.0),
        "open": args.open if args.open is not None else (defaults.open if defaults.open is not None else False),
        "yes": args.yes if args.yes is not None else (defaults.yes if defaults.yes is not None else True),
        "guess": args.guess if args.guess is not None else (defaults.guess if defaults.guess is not None else True),
    }


@dataclass(frozen=True)
class _AHCTestCaseResult:
    index: int
    case_name: str
    input_path: str
    output_path: str
    score: float | None
    score_text: str | None
    elapsed_seconds: float
    succeeded: bool
    detail: str
    stderr_path: str | None
    visualizer_log_path: str | None
    html_path: str | None
    web_visualizer_output_path: str | None
    metrics: dict[str, str]


def _resolve_ahc_tools_dir(task_dir: Path, raw: str) -> Path:
    tools_dir = Path(raw).expanduser()
    if not tools_dir.is_absolute():
        tools_dir = task_dir / tools_dir
    tools_dir = tools_dir.resolve()
    if not tools_dir.is_dir():
        raise SystemExit(f"AHC tools directory not found: {tools_dir}")
    return tools_dir


def _resolve_ahc_input_dir(task_dir: Path, tools_dir: Path, raw: str | None) -> Path:
    if raw is None:
        input_dir = tools_dir / "in"
    else:
        input_dir = Path(raw).expanduser()
        if not input_dir.is_absolute():
            input_dir = tools_dir / input_dir
    input_dir = input_dir.resolve()
    if not input_dir.is_dir():
        raise SystemExit(f"AHC input directory not found: {input_dir}")
    return input_dir


def _resolve_ahc_output_dir(task_dir: Path, raw: str | None) -> Path:
    if raw is not None:
        output_dir = Path(raw).expanduser()
        if not output_dir.is_absolute():
            output_dir = task_dir / output_dir
        return output_dir.resolve()

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    milliseconds = int((time.time() % 1) * 1000)
    return (task_dir / ".ct-ahc" / "runs" / f"{timestamp}-{milliseconds:03d}").resolve()


def _resolve_ahc_visualizer_binary(tools_dir: Path) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    candidates = [
        tools_dir / "target" / "release" / f"vis{suffix}",
        tools_dir / f"vis{suffix}",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    cargo = shutil.which("cargo")
    if cargo is None:
        raise SystemExit(
            "failed to locate AHC visualizer; expected tools/target/release/vis or tools/vis, or install cargo to build it"
        )
    if not (tools_dir / "Cargo.toml").is_file():
        raise SystemExit(f"AHC tools directory does not contain Cargo.toml: {tools_dir}")

    run_checked([cargo, "build", "-r", "--bin", "vis"], cwd=tools_dir)
    built = tools_dir / "target" / "release" / f"vis{suffix}"
    if not built.is_file():
        raise SystemExit(f"failed to build AHC visualizer binary: {built}")
    return built.resolve()


def _extract_ahc_score(output: str) -> tuple[str, float] | None:
    match = _AHC_SCORE_PATTERN.search(output)
    if match is None:
        return None
    score_text = match.group(1)
    return score_text, float(score_text)


def _normalize_ahc_objective(raw: str) -> str:
    normalized = raw.strip().lower()
    mapping = {
        "max": "maximize",
        "maximize": "maximize",
        "min": "minimize",
        "minimize": "minimize",
    }
    objective = mapping.get(normalized)
    if objective is None:
        raise SystemExit(f"invalid AHC objective: {raw}")
    return objective


def _parse_ahc_metrics(stderr_text: str, *, prefix: str) -> dict[str, str]:
    metrics: dict[str, str] = {}
    if not prefix:
        return metrics

    for line in stderr_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith(prefix):
            continue
        payload = stripped[len(prefix) :].strip()
        if not payload:
            continue
        for token in shlex.split(payload):
            key, separator, value = token.partition("=")
            if not separator or not key:
                continue
            metrics[key] = value
    return metrics


def _resolve_ahc_columns(raw: str | None) -> list[str]:
    if raw is None:
        return list(_AHC_DEFAULT_COLUMNS)

    columns: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        column = part.strip()
        if not column or column in seen:
            continue
        seen.add(column)
        columns.append(column)
    if not columns:
        raise SystemExit("--columns must not be empty")
    return columns


def _format_ahc_elapsed(seconds: float) -> str:
    return f"{seconds:.3f}s"


def _format_ahc_score(score: float) -> str:
    if score.is_integer():
        return str(int(score))
    return f"{score:.6f}".rstrip("0").rstrip(".")


def _format_ahc_score_text(result: _AHCTestCaseResult) -> str:
    if result.score is None:
        return "FAIL" if not result.succeeded else "-"
    return result.score_text or _format_ahc_score(result.score)


def _ahc_column_value(result: _AHCTestCaseResult, column: str) -> str:
    if column == "case":
        return result.case_name
    if column == "status":
        return "ok" if result.succeeded else "failed"
    if column == "score":
        return _format_ahc_score_text(result)
    if column == "elapsed":
        return _format_ahc_elapsed(result.elapsed_seconds)
    if column == "detail":
        return result.detail
    if column == "input":
        return result.input_path
    if column == "output":
        return result.output_path
    return result.metrics.get(column, "")


def _ahc_column_is_numeric(column: str, values: list[str]) -> bool:
    if column in {"score", "elapsed"}:
        return True
    non_empty = [value for value in values if value]
    if not non_empty:
        return False
    return all(_AHC_SCORE_PATTERN.fullmatch(value) is not None for value in non_empty)


def _render_ahc_result_table(results: list[_AHCTestCaseResult], columns: list[str]) -> str:
    rows = [{column: _ahc_column_value(result, column) for column in columns} for result in results]
    widths = {column: max(len(column), *(len(row[column]) for row in rows)) for column in columns}
    right_aligned = {column for column in columns if _ahc_column_is_numeric(column, [row[column] for row in rows])}

    def format_cell(column: str, value: str) -> str:
        width = widths[column]
        if column in right_aligned:
            return value.rjust(width)
        return value.ljust(width)

    lines = [
        "  ".join(format_cell(column, column) for column in columns),
        "  ".join("-" * widths[column] for column in columns),
    ]
    for row in rows:
        lines.append("  ".join(format_cell(column, row[column]) for column in columns))
    return "\n".join(lines)


def _select_ahc_best_and_worst(
    results: list[_AHCTestCaseResult], *, objective: str
) -> tuple[_AHCTestCaseResult, _AHCTestCaseResult]:
    if objective == "maximize":
        best = max(results, key=lambda result: result.score if result.score is not None else float("-inf"))
        worst = min(results, key=lambda result: result.score if result.score is not None else float("inf"))
    else:
        best = min(results, key=lambda result: result.score if result.score is not None else float("inf"))
        worst = max(results, key=lambda result: result.score if result.score is not None else float("-inf"))
    return best, worst


def _prepare_ahc_web_visualizer_outputs_dir(run_dir: Path) -> Path:
    outputs_dir = run_dir / "web-vis" / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    return outputs_dir


def _write_ahc_web_visualizer_note(run_dir: Path, *, url: str | None, outputs_dir: Path) -> Path:
    note_path = run_dir / "web-vis" / "README.txt"
    lines = [
        "AHC web visualizer helper",
        "",
        f"Outputs directory: {outputs_dir}",
        "",
        "Current AtCoder web visualizers usually support either pasting output or selecting a directory with 'Select File'.",
        "The generated output files are named after the seed/case so the visualizer can switch seeds automatically.",
    ]
    if url is not None:
        lines.extend(["", f"Visualizer URL: {url}"])
    note_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return note_path


def _open_ahc_web_visualizer(url: str) -> None:
    if not webbrowser.open(url, new=2):
        print(f"Warning: failed to open web visualizer: {url}")


def _run_ahc_case(
    *,
    index: int,
    input_path: Path,
    task_dir: Path,
    script_path: Path,
    visualizer_path: Path,
    run_dir: Path,
    timeout: float,
    metric_prefix: str,
    web_visualizer_outputs_dir: Path | None,
) -> _AHCTestCaseResult:
    case_name = input_path.stem
    case_dir = run_dir / case_name
    case_dir.mkdir(parents=True, exist_ok=True)
    output_path = case_dir / "out.txt"
    stderr_path = case_dir / "stderr.txt"
    visualizer_log_path = case_dir / "vis.stdout.txt"
    html_path = case_dir / "vis.html"

    def build_result(
        *,
        succeeded: bool,
        detail: str,
        elapsed_seconds: float,
        score: float | None = None,
        score_text: str | None = None,
        stderr_text: str | None = None,
        visualizer_output: str | None = None,
    ) -> _AHCTestCaseResult:
        metrics = _parse_ahc_metrics(stderr_text or "", prefix=metric_prefix)
        if stderr_text is not None:
            stderr_path.write_text(stderr_text, encoding="utf-8")
        if visualizer_output is not None:
            visualizer_log_path.write_text(visualizer_output, encoding="utf-8")
        web_visualizer_output_path: str | None = None
        if web_visualizer_outputs_dir is not None and output_path.is_file():
            destination = web_visualizer_outputs_dir / f"{case_name}.txt"
            shutil.copyfile(output_path, destination)
            web_visualizer_output_path = str(destination)
        return _AHCTestCaseResult(
            index=index,
            case_name=case_name,
            input_path=str(input_path),
            output_path=str(output_path),
            score=score,
            score_text=score_text,
            elapsed_seconds=elapsed_seconds,
            succeeded=succeeded,
            detail=detail,
            stderr_path=str(stderr_path) if stderr_text is not None else None,
            visualizer_log_path=str(visualizer_log_path) if visualizer_output is not None else None,
            html_path=str(html_path) if html_path.is_file() else None,
            web_visualizer_output_path=web_visualizer_output_path,
            metrics=metrics,
        )

    started_at = time.perf_counter()
    try:
        with input_path.open("r", encoding="utf-8") as input_fh, output_path.open("w", encoding="utf-8") as output_fh:
            solution = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=task_dir,
                stdin=input_fh,
                stdout=output_fh,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
                check=False,
            )
    except subprocess.TimeoutExpired as exc:
        elapsed = time.perf_counter() - started_at
        stderr_text = exc.stderr if isinstance(exc.stderr, str) else None
        return build_result(
            succeeded=False,
            detail=f"solution timed out after {timeout:.3f}s",
            elapsed_seconds=elapsed,
            stderr_text=stderr_text,
        )

    elapsed = time.perf_counter() - started_at
    stderr_text = solution.stderr or ""
    if solution.returncode != 0:
        return build_result(
            succeeded=False,
            detail=f"solution exited with code {solution.returncode}",
            elapsed_seconds=elapsed,
            stderr_text=stderr_text,
        )

    visualizer = subprocess.run(
        [str(visualizer_path), str(input_path), str(output_path)],
        cwd=case_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    elapsed = time.perf_counter() - started_at
    visualizer_output = visualizer.stdout or ""
    if visualizer.returncode != 0:
        return build_result(
            succeeded=False,
            detail=f"visualizer exited with code {visualizer.returncode}",
            elapsed_seconds=elapsed,
            stderr_text=stderr_text,
            visualizer_output=visualizer_output,
        )

    parsed = _extract_ahc_score(visualizer_output)
    if parsed is None:
        return build_result(
            succeeded=False,
            detail="failed to parse score from visualizer output",
            elapsed_seconds=elapsed,
            stderr_text=stderr_text,
            visualizer_output=visualizer_output,
        )

    score_text, score = parsed
    return build_result(
        succeeded=True,
        detail="",
        elapsed_seconds=elapsed,
        score=score,
        score_text=score_text,
        stderr_text=stderr_text,
        visualizer_output=visualizer_output,
    )


def _write_ahc_latest_state(task_dir: Path, *, run_dir: Path, summary_path: Path) -> None:
    latest_path = task_dir / ".ct-ahc" / "latest.json"
    latest_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(
        latest_path,
        {
            "mode": "ahc",
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "run_dir": str(run_dir),
            "summary": str(summary_path),
        },
    )


def _run_ahc_batch_test(args: argparse.Namespace, *, task_dir: Path, script_path: Path) -> int:
    tools_dir_arg = getattr(args, "tools_dir", getattr(args, "ahc_tools_dir", "tools"))
    input_dir_arg = getattr(args, "input_dir", getattr(args, "ahc_input_dir", None))
    output_dir_arg = getattr(args, "run_dir", getattr(args, "ahc_output_dir", None))
    objective = _normalize_ahc_objective(getattr(args, "objective", "maximize"))
    columns = _resolve_ahc_columns(getattr(args, "columns", None))
    metric_prefix = getattr(args, "metric_prefix", _AHC_METRIC_PREFIX)
    web_visualizer_url = getattr(args, "web_visualizer_url", None)
    open_web_visualizer = bool(getattr(args, "open_web_visualizer", False))
    command_label = getattr(args, "_ahc_command_label", "ct ahc run")

    if open_web_visualizer and not web_visualizer_url:
        raise SystemExit(f"`{command_label} --open-web-visualizer` requires --web-visualizer-url")

    tools_dir = _resolve_ahc_tools_dir(task_dir, tools_dir_arg)
    input_dir = _resolve_ahc_input_dir(task_dir, tools_dir, input_dir_arg)
    input_paths = sorted(path for path in input_dir.iterdir() if path.is_file())
    if not input_paths:
        raise SystemExit(f"AHC input directory is empty: {input_dir}")

    visualizer_path = _resolve_ahc_visualizer_binary(tools_dir)
    run_dir = _resolve_ahc_output_dir(task_dir, output_dir_arg)
    run_dir.mkdir(parents=True, exist_ok=True)
    web_visualizer_outputs_dir = _prepare_ahc_web_visualizer_outputs_dir(run_dir)
    web_visualizer_note = _write_ahc_web_visualizer_note(run_dir, url=web_visualizer_url, outputs_dir=web_visualizer_outputs_dir)

    worker_count = _resolve_ai_batch_parallelism(args.parallel, task_count=len(input_paths))
    print(f"AHC batch start: {len(input_paths)} case(s), parallel={worker_count}")
    print(f"Objective: {objective}")
    print(f"Input directory: {input_dir}")
    print(f"Visualizer: {visualizer_path}")
    print(f"Artifacts: {run_dir}")
    print(f"Web visualizer outputs: {web_visualizer_outputs_dir}")
    if web_visualizer_url is not None:
        print(f"Web visualizer URL: {web_visualizer_url}")

    started_at = time.perf_counter()
    results: list[_AHCTestCaseResult] = []
    if worker_count == 1:
        for done_count, input_path in enumerate(input_paths, start=1):
            result = _run_ahc_case(
                index=done_count - 1,
                input_path=input_path,
                task_dir=task_dir,
                script_path=script_path,
                visualizer_path=visualizer_path,
                run_dir=run_dir,
                timeout=args.timeout,
                metric_prefix=metric_prefix,
                web_visualizer_outputs_dir=web_visualizer_outputs_dir,
            )
            results.append(result)
            if result.succeeded:
                print(
                    f"[{done_count}/{len(input_paths)}] {result.case_name}: "
                    f"score={_format_ahc_score_text(result)} elapsed={result.elapsed_seconds:.3f}s"
                )
            else:
                print(f"[{done_count}/{len(input_paths)}] {result.case_name}: FAILED ({result.detail})")
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [
                executor.submit(
                    _run_ahc_case,
                    index=index,
                    input_path=input_path,
                    task_dir=task_dir,
                    script_path=script_path,
                    visualizer_path=visualizer_path,
                    run_dir=run_dir,
                    timeout=args.timeout,
                    metric_prefix=metric_prefix,
                    web_visualizer_outputs_dir=web_visualizer_outputs_dir,
                )
                for index, input_path in enumerate(input_paths)
            ]
            for done_count, future in enumerate(concurrent.futures.as_completed(futures), start=1):
                result = future.result()
                results.append(result)
                if result.succeeded:
                    print(
                        f"[{done_count}/{len(input_paths)}] {result.case_name}: "
                        f"score={_format_ahc_score_text(result)} elapsed={result.elapsed_seconds:.3f}s"
                    )
                else:
                    print(f"[{done_count}/{len(input_paths)}] {result.case_name}: FAILED ({result.detail})")

    results.sort(key=lambda result: result.index)
    total_elapsed = time.perf_counter() - started_at
    succeeded = [result for result in results if result.succeeded and result.score is not None]
    failed = [result for result in results if not result.succeeded]

    summary: dict[str, object] = {
        "mode": "ahc",
        "script": str(script_path),
        "input_dir": str(input_dir),
        "tools_dir": str(tools_dir),
        "visualizer": str(visualizer_path),
        "parallel": worker_count,
        "timeout": args.timeout,
        "run_dir": str(run_dir),
        "elapsed_seconds": total_elapsed,
        "objective": objective,
        "display_columns": columns,
        "metric_prefix": metric_prefix,
        "web_visualizer_url": web_visualizer_url,
        "web_visualizer_outputs_dir": str(web_visualizer_outputs_dir),
        "web_visualizer_note": str(web_visualizer_note),
        "cases": [
            {
                "case": result.case_name,
                "input": result.input_path,
                "output": result.output_path,
                "score": result.score,
                "score_text": result.score_text,
                "elapsed_seconds": result.elapsed_seconds,
                "status": "ok" if result.succeeded else "failed",
                "detail": result.detail,
                "stderr": result.stderr_path,
                "visualizer_log": result.visualizer_log_path,
                "html": result.html_path,
                "web_visualizer_output": result.web_visualizer_output_path,
                "metrics": result.metrics,
            }
            for result in results
        ],
    }
    if succeeded:
        total_score = sum(result.score for result in succeeded if result.score is not None)
        average_score = total_score / len(succeeded)
        best, worst = _select_ahc_best_and_worst(succeeded, objective=objective)
        summary["aggregate"] = {
            "objective": objective,
            "succeeded": len(succeeded),
            "failed": len(failed),
            "total_score": total_score,
            "average_score": average_score,
            "best": {"case": best.case_name, "score": best.score, "score_text": best.score_text},
            "worst": {"case": worst.case_name, "score": worst.score, "score_text": worst.score_text},
        }
    else:
        summary["aggregate"] = {
            "succeeded": 0,
            "failed": len(failed),
        }

    summary_path = run_dir / "summary.json"
    write_json(summary_path, summary)
    _write_ahc_latest_state(task_dir, run_dir=run_dir, summary_path=summary_path)

    print()
    print("AHC results:")
    print(_render_ahc_result_table(results, columns))
    print()
    print("AHC summary:")
    print(f"  objective: {objective}")
    print(f"  succeeded: {len(succeeded)}")
    print(f"  failed: {len(failed)}")
    if succeeded:
        total_score = sum(result.score for result in succeeded if result.score is not None)
        average_score = total_score / len(succeeded)
        best, worst = _select_ahc_best_and_worst(succeeded, objective=objective)
        print(f"  total score: {_format_ahc_score(total_score)}")
        print(f"  average score: {_format_ahc_score(average_score)}")
        print(f"  best: {best.case_name} ({best.score_text})")
        print(f"  worst: {worst.case_name} ({worst.score_text})")
    if failed:
        for result in failed:
            print(f"  failed case {result.case_name}: {result.detail}")
    print(f"  elapsed: {total_elapsed:.3f}s")
    print(f"  web visualizer outputs: {web_visualizer_outputs_dir}")
    if web_visualizer_url is not None:
        print(f"  web visualizer: {web_visualizer_url}")
    print(f"  summary: {summary_path}")
    if open_web_visualizer:
        _open_ahc_web_visualizer(web_visualizer_url)
    return 1 if failed else 0


def command_ahc_run(args: argparse.Namespace) -> int:
    command_label = getattr(args, "_ahc_command_label", "ct ahc run")
    if args.watch and not args.submit:
        raise SystemExit(f"`{command_label} --watch` requires --submit")

    start = Path.cwd()
    if args.task_dir is not None:
        task_dir = require_task_dir(start, args.task_dir)
        script_path = (task_dir / args.script).resolve()
    else:
        script_path = Path(args.script).resolve()
        task_dir = find_task_dir(script_path.parent) or find_task_dir(start)
        if task_dir is None:
            raise SystemExit(f"`{command_label}` requires a task directory or --task-dir")
    if not script_path.is_file():
        raise SystemExit(f"script not found: {script_path}")

    safety.guard_script(args, task_dir, script_path)
    args.original = script_path
    script_to_test = _prepare_test_script(args, script_path)
    record = records.test_record(task_dir, script_path, script_to_test, "ahc")
    args._ahc_command_label = command_label
    result = _run_ahc_batch_test(args, task_dir=task_dir, script_path=script_to_test)
    records.record_result(task_dir, record, result == 0)
    if args.copy:
        copy_to_clipboard(script_to_test)
    if script_to_test != script_path:
        print(f"Tested expanded artifact: {script_to_test.name}")
    if result == 0 and args.submit:
        if command_label == "ct test --ahc":
            print("AHC batch completed without failures; invoking submit flow")
        else:
            print("AHC run completed without failures; invoking submit flow")
        submit_args = build_submit_args_from_test(
            args, task_dir=task_dir, script_path=script_to_test, expand_output=args.output
        )
        return command_submit(submit_args)
    return result


def run_single_case(path: Path, options: argparse.Namespace) -> int:
    args = build_parser().parse_args(["test", "--no-copy"])
    args.mode = safety.mode_for(options, path.parent.parent.parent)
    args.suite = "single"
    args.case_path = path
    return command_test(args)


def command_test(args: argparse.Namespace) -> int:
    if getattr(args, "on_save", False):
        if args.no_expand and (args.include_original or args.strip_comments):
            raise SystemExit("--no-expand cannot be combined with expansion flags")
        if not Path(args.script).is_file():
            raise SystemExit(f"script not found: {args.script}")
        return cases.watch(args, command_test)
    if getattr(args, "suite", "all") != "all" and (args.ahc or args.interactive_judge):
        raise SystemExit("case filters require a non-interactive sample test")
    if getattr(args, "suite", "all") == "custom" and args.submit:
        raise SystemExit("--custom-only cannot be combined with --submit")
    ahc_mode = getattr(args, "ahc", False)
    parallel = getattr(args, "parallel", 1)
    if args.watch and not args.submit:
        raise SystemExit("`ct test --watch` requires --submit")
    if parallel != 1 and not ahc_mode:
        raise SystemExit("`ct test --parallel` requires --ahc")
    if args.interactive_judge is not None and args.error is not None:
        raise SystemExit("`ct test --interactive-judge` cannot be used with --error")
    if args.interactive_judge is not None and args.judge_command is not None:
        raise SystemExit("`ct test --interactive-judge` cannot be used with --judge-command")
    if ahc_mode and args.error is not None:
        raise SystemExit("`ct test --ahc` cannot be used with --error")
    if ahc_mode and args.judge_command is not None:
        raise SystemExit("`ct test --ahc` cannot be used with --judge-command")
    if ahc_mode and args.interactive_judge is not None:
        raise SystemExit("`ct test --ahc` cannot be used with --interactive-judge")

    script_path = Path(args.script).resolve()
    if not script_path.is_file():
        raise SystemExit(f"script not found: {script_path}")

    if ahc_mode:
        ahc_args = argparse.Namespace(
            mode=safety.mode_for(args, script_path.parent.parent),
            script=args.script,
            task_dir=None,
            parallel=parallel,
            tools_dir=args.ahc_tools_dir,
            input_dir=args.ahc_input_dir,
            run_dir=args.ahc_output_dir,
            objective="maximize",
            columns=None,
            metric_prefix=_AHC_METRIC_PREFIX,
            web_visualizer_url=None,
            open_web_visualizer=False,
            timeout=args.timeout,
            output=args.output,
            no_expand=args.no_expand,
            include_original=args.include_original,
            strip_comments=args.strip_comments,
            copy=args.copy,
            submit=args.submit,
            submit_url=args.submit_url,
            submit_language=args.submit_language,
            submit_python_version=args.submit_python_version,
            submit_python_interpreter=args.submit_python_interpreter,
            submit_wait=args.submit_wait,
            submit_open=args.submit_open,
            submit_yes=args.submit_yes,
            submit_guess=args.submit_guess,
            submit_dry_run=args.submit_dry_run,
            watch=args.watch,
            watch_interval=args.watch_interval,
        )
        ahc_args._ahc_command_label = "ct test --ahc"
        return command_ahc_run(ahc_args)

    task_dir = script_path.parent
    safety.guard_script(args, task_dir, script_path)
    args.original = script_path
    script_to_test = _prepare_test_script(args, script_path)
    for judge in (args.interactive_judge, args.judge_command):
        if judge:
            for token in shlex.split(judge):
                if token.endswith(".py") and (task_dir / token).is_file():
                    safety.guard_script(args, task_dir, task_dir / token)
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

    cmd.extend(cases.select_tests(task_dir, args))
    suite = "interactive" if args.interactive_judge else getattr(args, "suite", "all")
    record = records.test_record(task_dir, script_path, script_to_test, suite)
    try:
        run_checked_live(cmd, cwd=script_to_test.parent)
    except (subprocess.CalledProcessError, KeyboardInterrupt):
        records.record_result(task_dir, record, False)
        raise
    if record["sha256"] != safety.digest(script_to_test.read_bytes()) or record["source_hash"] != safety.digest(script_path.read_bytes()):
        records.record_result(task_dir, record, False)
        raise SystemExit("File changed during test. Retest before submitting.")
    records.record_result(task_dir, record, True)

    if args.copy:
        copy_to_clipboard(script_to_test)
    if script_to_test != script_path:
        print(f"Tested expanded artifact: {script_to_test.name}")
    if args.submit:
        print("All sample tests passed; invoking submit flow")
        submit_args = build_submit_args_from_test(
            args, task_dir=script_to_test.parent, script_path=script_to_test, expand_output=args.output
        )
        return command_submit(submit_args)
    return 0


def command_submit(args: argparse.Namespace) -> int:
    verdict = _submit_and_watch(args)
    return 0 if verdict is None or verdict["status"] == "AC" else 1


def _checked_submission(args: argparse.Namespace):
    """Prepare and verify the exact source bytes without contacting the judge."""
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    contest_dir = task_dir.parent

    script_path = (task_dir / args.script).resolve()
    if not script_path.is_file():
        raise SystemExit(f"script not found: {script_path}")

    submit_path = script_path
    if has_cplib_imports(script_path):
        submit_path = _expand_for_run(args, script_path, task_dir / args.output).resolve()

    url = args.url or resolve_task_url(contest_dir, task_dir)
    original = getattr(args, "original", script_path)
    args.expanded = original != submit_path
    defaults = load_submit_defaults(require_workspace_root(task_dir, None))
    data, source = records.preflight(task_dir, original, submit_path, url, args, defaults.cplib_source_url)
    return task_dir, submit_path, url, data, source, defaults


def command_check(args: argparse.Namespace) -> int:
    _checked_submission(args)
    return 0


def _submit_and_watch(args: argparse.Namespace) -> dict[str, object] | None:
    """Return a verdict only when watching a real submission."""
    task_dir, submit_path, url, data, source, defaults = _checked_submission(args)
    settings = resolve_submit_settings(defaults, args)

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
        return None

    print(f"Resolved task URL: {url}")
    print(f"Resolved submit file: {submit_path}")
    # oj may wait for confirmation. Freeze the bytes we just checked so
    # an editor save cannot change the submission or its local snapshot.
    with TemporaryDirectory(prefix="ct-submit-") as temp:
        frozen = Path(temp) / submit_path.name
        frozen.write_bytes(data)
        cmd[-1] = str(frozen)
        output = run_checked_live(cmd, cwd=submit_path.parent)
    submission_url = extract_submission_url(output)
    if submission_url is None:
        records.snapshot(task_dir, {"task_url": url, "saved_at": safety.now().isoformat(),
                                    "status": "unconfirmed"}, data, source)
        if args.watch:
            raise SystemExit("Cannot watch this submission: oj did not report its URL. Check AtCoder before resubmitting.")
        print("Warning: failed to detect submission URL from submit output")
        return None

    state = build_submission_state(submission_url=submission_url, task_url=url, submit_file=str(submit_path))
    records.snapshot(task_dir, state, data, source)
    state_path = save_latest_submission_state(task_dir, state)
    print(f"Saved latest submission state: {state_path}")
    if args.watch:
        return _watch_submission_until_final(task_dir, state, interval=args.watch_interval)
    return None


def command_ai_current(args: argparse.Namespace) -> int:
    config = load_ai_config(find_workspace_root(Path.cwd()))
    provider, model = resolve_provider_and_model(config, provider=args.provider, model=args.model)
    print(f"Provider: {provider}\nModel: {model}")
    return 0


def command_ai_models(args: argparse.Namespace) -> int:
    config = load_ai_config(find_workspace_root(Path.cwd()))
    provider = resolve_provider(config, args.provider)
    for model in list_provider_models(config, provider):
        print(model)
    return 0


def command_ai_prompt(args: argparse.Namespace) -> int:
    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    print("# System prompt\n\n" + SYSTEM_PROMPT.rstrip())
    print("\n# User prompt\n\n" + build_problem_prompt(task_dir), end="")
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

        mode = safety.mode_for(args, contest_dir)
        safety.require_ai(contest_dir, mode)
        if args.submit and (not args.allow_ai_submit or load_ai_policy(contest_dir).submission != "allowed"):
            raise SystemExit("AI batch submission requires --allow-ai-submit and ai_policy.submission allowed")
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
            mode=mode,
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
            parallel=args.parallel,
        )
        return result

    task_dir = require_task_dir(Path.cwd(), args.task_dir)
    contest_dir = task_dir.parent
    workspace_root = require_workspace_root(task_dir, None)
    config = load_ai_config(workspace_root)
    if args.retry_on_verdict and not args.submit:
        raise SystemExit("AI verdict retry requires --submit")

    require_ai_execution_flag(args.allow_ai)
    mode = safety.mode_for(args, contest_dir)
    safety.require_ai(contest_dir, mode)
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
    if output_path.parent != task_dir:
        raise SystemExit("AI output must be inside the selected task")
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
            think = config.ollama.think if provider == "ollama" else "n/a"
            print(
                "Sending AI request:"
                f" provider={provider}"
                f" model={model}"
                f" prompt_chars={len(prompt)}"
                f" think={think}"
                f" timeout={config.request_timeout}"
                f" attempt={attempt}/{config.max_attempts}"
                f" submission_attempt={submission_attempt}/{total_submission_attempts}"
            )
            safety.require_ai(contest_dir, mode)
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
            safety.remember_generated(task_dir, output_path)
            output_path.chmod(0o755)
            print(f"Generated AI solution: {output_path}")
            test_directive = directive

            if args.test or args.submit:
                if directive.mode == "special_judge":
                    _generate_ai_auxiliary_file(
                        contest_mode=mode,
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
                        contest_mode=mode,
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
                mode=mode,
                script=str(output_path),
                error=args.error or test_directive.error,
                timeout=args.timeout,
                judge_command=(f"{sys.executable} spj.py" if test_directive.mode == "special_judge" else None),
                interactive_judge=(f"{sys.executable} interactive_judge.py" if test_directive.mode == "interactive" else None),
                output=args.expand_output,
                no_expand=False,
                include_original=False,
                strip_comments=False,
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

        submit_args = build_submit_args_from_test(
            args, task_dir=task_dir, script_path=output_path, expand_output=args.expand_output
        )
        submit_args.confirmed_ai = True
        submit_args.mode = mode
        submit_args.watch = args.watch or args.retry_on_verdict
        if submit_args.watch_interval is None:
            submit_args.watch_interval = config.watch_interval
        status_data = _submit_and_watch(submit_args)
        if status_data is None:
            return 0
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
        # A lookup by URL must never replace the latest unrelated submission.
        return None, args.url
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


def _watch_submission_until_final(task_dir: Path, latest_state: dict[str, object], *, interval: float) -> dict[str, object]:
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
    contest_mode: str,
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
        safety.require_ai(task_dir.parent, contest_mode)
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
        safety.remember_generated(task_dir, path)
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


def _add_expansion_options(parser: argparse.ArgumentParser, *, allow_skip: bool = False) -> None:
    if allow_skip:
        parser.add_argument("--no-expand", action="store_true", help="test the original script without expanding cplib imports")
    parser.add_argument("--include-original", action="store_true", help="include the original source as comments in the expanded file")
    parser.add_argument("--strip-comments", action="store_true", help="strip comments, docstrings and standalone strings from the expanded body")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ct")
    subparsers = parser.add_subparsers(dest="command", required=True)

    shell_parser = subparsers.add_parser("shell", aliases=["interactive"], help="work on multiple tasks without changing directories")
    shell_parser.add_argument("target", nargs="?", help="initial contest ID or contest/label")
    shell_parser.add_argument("--workspace")
    shell_parser.add_argument("--provider", choices=AI_PROVIDERS, help="AI provider for this session")
    shell_parser.add_argument("--model", help="AI model for this session")
    editor = shell_parser.add_mutually_exclusive_group()
    editor.add_argument("--layout", help="open layout to use for edit and open")
    editor.add_argument("--code", action="store_true", help="use VS Code for edit and open")
    shell_parser.set_defaults(func=partial(run_shell, parser=parser))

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
    new_parser.add_argument("--provider", choices=AI_PROVIDERS, help="AI provider for --ai-solve-all")
    new_parser.add_argument("--model", help="AI model for --ai-solve-all")
    new_parser.add_argument("--test", action=argparse.BooleanOptionalAction, default=False)
    new_parser.add_argument("--submit", action=argparse.BooleanOptionalAction, default=False)
    new_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    new_parser.add_argument("--retry-on-verdict", action="store_true")
    new_parser.add_argument("--watch-interval", type=float)
    new_parser.add_argument("--parallel", nargs="?", const=0, type=int, default=1)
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
    random_parser.add_argument("action", nargs="?", choices=["init", "test", "replay", "shrink", "promote"], default="init")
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
    _add_expansion_options(expand_parser)
    expand_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    expand_parser.set_defaults(func=command_expand)

    ai_parser = subparsers.add_parser("ai", help="generate an AI-written solution with guarded execution")
    ai_subparsers = ai_parser.add_subparsers(dest="ai_command", required=True)

    current_parser = ai_subparsers.add_parser("current", help="show the selected AI provider and model offline")
    current_parser.add_argument("--provider", choices=AI_PROVIDERS)
    current_parser.add_argument("--model")
    current_parser.set_defaults(func=command_ai_current)

    models_parser = ai_subparsers.add_parser("models", help="list models available from the selected provider")
    models_parser.add_argument("--provider", choices=AI_PROVIDERS)
    models_parser.set_defaults(func=command_ai_models)

    ai_prompt_parser = ai_subparsers.add_parser("prompt", help="preview resolved prompts without calling AI")
    ai_prompt_parser.add_argument("--task-dir")
    ai_prompt_parser.set_defaults(func=command_ai_prompt)

    ai_solve_parser = ai_subparsers.add_parser("solve", help="generate a Python solution from the fetched problem statement")
    ai_solve_parser.add_argument("--all", action="store_true")
    ai_solve_parser.add_argument("--contest-dir")
    ai_solve_parser.add_argument("--task-dir")
    ai_solve_parser.add_argument("--provider", choices=AI_PROVIDERS)
    ai_solve_parser.add_argument("--model")
    ai_solve_parser.add_argument("--output")
    ai_solve_parser.add_argument("--allow-ai", action="store_true")
    ai_solve_parser.add_argument("--confirm-execute")
    ai_solve_parser.add_argument("--test", action=argparse.BooleanOptionalAction, default=False)
    ai_solve_parser.add_argument("--submit", action=argparse.BooleanOptionalAction, default=False)
    ai_solve_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    ai_solve_parser.add_argument("--retry-on-verdict", action="store_true")
    ai_solve_parser.add_argument("--watch-interval", type=float)
    ai_solve_parser.add_argument("--parallel", nargs="?", const=0, type=int, default=1)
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

    ahc_parser = subparsers.add_parser("ahc", help="run AHC local batches and visualizer helpers")
    ahc_subparsers = ahc_parser.add_subparsers(dest="ahc_command", required=True)

    ahc_run_parser = ahc_subparsers.add_parser("run", help="run AHC inputs in parallel and aggregate scores")
    ahc_run_parser.add_argument("script", nargs="?", default="main.py")
    ahc_run_parser.add_argument("--task-dir")
    ahc_run_parser.add_argument("--parallel", nargs="?", const=0, type=int, default=1)
    ahc_run_parser.add_argument("--tools-dir", default="tools")
    ahc_run_parser.add_argument("--input-dir")
    ahc_run_parser.add_argument("--run-dir")
    ahc_run_parser.add_argument("--objective", choices=["max", "maximize", "min", "minimize"], default="maximize")
    ahc_run_parser.add_argument("--columns")
    ahc_run_parser.add_argument("--metric-prefix", default=_AHC_METRIC_PREFIX)
    ahc_run_parser.add_argument("--web-visualizer-url")
    ahc_run_parser.add_argument("--open-web-visualizer", action=argparse.BooleanOptionalAction, default=False)
    ahc_run_parser.add_argument("-t", "--timeout", type=float, default=2.0)
    ahc_run_parser.add_argument("--output", default="submit.py")
    _add_expansion_options(ahc_run_parser, allow_skip=True)
    ahc_run_parser.add_argument("--copy", action=argparse.BooleanOptionalAction, default=True)
    ahc_run_parser.add_argument("--submit", action=argparse.BooleanOptionalAction, default=False)
    ahc_run_parser.add_argument("--submit-url")
    ahc_run_parser.add_argument("--submit-language")
    ahc_run_parser.add_argument("--submit-python-version", choices=["2", "3", "auto", "all"])
    ahc_run_parser.add_argument("--submit-python-interpreter", choices=["cpython", "pypy", "all"])
    ahc_run_parser.add_argument("--submit-wait", type=float)
    ahc_run_parser.add_argument("--submit-open", action=argparse.BooleanOptionalAction, default=None)
    ahc_run_parser.add_argument("--submit-yes", action=argparse.BooleanOptionalAction, default=None)
    ahc_run_parser.add_argument("--submit-guess", action=argparse.BooleanOptionalAction, default=None)
    ahc_run_parser.add_argument("--submit-dry-run", action="store_true")
    ahc_run_parser.add_argument("--watch", action=argparse.BooleanOptionalAction, default=False)
    ahc_run_parser.add_argument("--watch-interval", type=float, default=2.0)
    ahc_run_parser.set_defaults(func=command_ahc_run)

    test_parser = subparsers.add_parser("test", help="run sample tests or AHC batches")
    test_parser.add_argument("script", nargs="?", default="main.py")
    test_parser.add_argument("--ahc", action="store_true")
    test_parser.add_argument("--parallel", nargs="?", const=0, type=int, default=1)
    test_parser.add_argument("--ahc-tools-dir", default="tools")
    test_parser.add_argument("--ahc-input-dir")
    test_parser.add_argument("--ahc-output-dir")
    test_parser.add_argument("-e", "--error")
    test_parser.add_argument("-t", "--timeout", type=float, default=2.0)
    test_parser.add_argument("--judge-command")
    test_parser.add_argument("--interactive-judge")
    test_parser.add_argument("--output", default="submit.py")
    _add_expansion_options(test_parser, allow_skip=True)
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
    _add_expansion_options(submit_parser)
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
    check = subparsers.add_parser("check", help="inspect the submission artifact without submitting")
    check.add_argument("script", nargs="?", default="main.py")
    check.add_argument("--task-dir")
    check.add_argument("--url")
    check.add_argument("--output", default="submit.py")
    _add_expansion_options(check)
    check.set_defaults(func=command_check)
    history = subparsers.add_parser("history", help="show local submission snapshots")
    history.add_argument("action", nargs="?", choices=["list", "diff", "restore"], default="list")
    history.add_argument("ids", nargs="*", type=int)
    history.add_argument("--task-dir")
    history.set_defaults(func=records.history)
    new_parser.add_argument("--ai-execution", choices=["allowed", "forbidden", "unknown"])
    practice.register(subparsers, command_main_new)
    case = subparsers.add_parser("case", help="manage local custom inputs and expected outputs")
    case.add_argument("action", choices=["add", "list", "run", "delete"])
    case.add_argument("number", nargs="?", type=int)
    case.add_argument("--input", type=Path)
    case.add_argument("--expected", type=Path)
    case.add_argument("--task-dir")
    case.set_defaults(func=partial(cases.command_case, run=run_single_case))
    benchmark = subparsers.add_parser("bench", help="compare local Python scripts and interpreters")
    benchmark.add_argument("scripts", nargs="*", default=["main.py"])
    benchmark.add_argument("--repeat", type=int, default=3)
    benchmark.add_argument("--timeout", type=float, default=5.0)
    benchmark.set_defaults(func=bench.bench)
    test_parser.add_argument("--on-save", action="store_true", help="repeat local tests on script changes, no copying or submission")
    for target in (test_parser, benchmark):
        suite = target.add_mutually_exclusive_group()
        suite.add_argument("--samples-only", action="store_const", dest="suite", const="samples")
        suite.add_argument("--custom-only", action="store_const", dest="suite", const="custom")
        target.set_defaults(suite="all")
    for target in (expand_parser, benchmark, case, random_parser, shell_parser, new_parser, ai_solve_parser, open_parser, switch_parser, test_parser, ahc_run_parser, check, submit_parser):
        safety.add_modes(target)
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
