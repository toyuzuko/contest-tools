from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from collections import Counter
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError

import pytest

from contest_tools import cli, safety
from contest_tools import ai
from contest_tools import main_versions
from contest_tools import submissions
from contest_tools import atcoder


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


PAST = {"start_time": "2020-01-01T00:00:00Z", "end_time": "2020-01-01T02:00:00Z"}


def build_workspace(tmp_path: Path, contest_id: str = "abc999") -> tuple[Path, Path]:
    workspace = tmp_path / "workspace"
    contest_dir = workspace / "contests" / contest_id
    contest_dir.mkdir(parents=True)
    if contest_id == "awc001":
        write_json(contest_dir / "contest.cp.json", {"contest": {"id": contest_id, **PAST}})
    return workspace, contest_dir


def test_add_uses_acc_metadata_and_writes_cp_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc323")
    acc_metadata = {
        "contest": {"id": "abc323"},
        "tasks": [
            {
                "label": "A",
                "title": "Weak Beats",
                "url": "https://atcoder.jp/contests/abc323/tasks/abc323_a",
                "directory": {"path": "A", "testdir": "test", "submit": "main.py"},
            }
        ],
    }
    write_json(contest_dir / "contest.acc.json", acc_metadata)

    calls: list[tuple[str, str]] = []

    def fake_write_problem_statements(task_dir: Path, task_url: str) -> None:
        calls.append(("statement", task_url))
        (task_dir / "problem.ja.md").write_text("ja\n", encoding="utf-8")
        (task_dir / "problem.en.md").write_text("en\n", encoding="utf-8")

    def fake_download_task_samples(task_url: str, task_dir: Path) -> None:
        calls.append(("samples", task_url))
        test_dir = task_dir / "test"
        test_dir.mkdir(exist_ok=True)
        (test_dir / "sample-1.in").write_text("1\n", encoding="utf-8")
        (test_dir / "sample-1.out").write_text("2\n", encoding="utf-8")

    monkeypatch.setattr(cli, "write_problem_statements", fake_write_problem_statements)
    monkeypatch.setattr(cli, "download_task_samples", fake_download_task_samples)

    assert cli.main(["add", "A", "--contest-dir", str(contest_dir)]) == 0

    out = capsys.readouterr().out
    assert "Updated metadata: contest.cp.json" in out
    assert calls == [
        ("statement", "https://atcoder.jp/contests/abc323/tasks/abc323_a"),
        ("samples", "https://atcoder.jp/contests/abc323/tasks/abc323_a"),
    ]

    metadata = json.loads((contest_dir / "contest.cp.json").read_text(encoding="utf-8"))
    assert metadata["contest"]["source"] == "contest-tools"
    assert metadata["contest"]["imported_from"] == "contest.acc.json"
    assert metadata["tasks"][0]["label"] == "A"
    assert metadata["tasks"][0]["url"] == "https://atcoder.jp/contests/abc323/tasks/abc323_a"
    assert (contest_dir / "A" / "main.py").is_file()
    assert (contest_dir / "A" / "problem.ja.md").read_text(encoding="utf-8") == "ja\n"


def test_fetch_uses_current_task_context_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    (task_dir / "test").mkdir(parents=True)
    write_json(
        contest_dir / "contest.cp.json",
        {
            "contest": {"id": "abc999", "source": "contest-tools"},
            "tasks": [
                {
                    "label": "A",
                    "url": "https://example.com/tasks/abc999_a",
                    "directory": {"path": "A", "testdir": "test", "submit": "main.py"},
                },
                {
                    "label": "B",
                    "url": "https://example.com/tasks/abc999_b",
                    "directory": {"path": "B", "testdir": "test", "submit": "main.py"},
                },
            ],
        },
    )

    calls: list[tuple[str, Path, str]] = []

    def fake_write_problem_statements(dir_: Path, url: str) -> None:
        calls.append(("statement", dir_, url))

    def fake_download_task_samples(url: str, dir_: Path) -> None:
        calls.append(("samples", dir_, url))

    monkeypatch.setattr(cli, "write_problem_statements", fake_write_problem_statements)
    monkeypatch.setattr(cli, "download_task_samples", fake_download_task_samples)
    monkeypatch.chdir(task_dir)

    assert cli.main(["fetch"]) == 0
    assert calls == [
        ("statement", task_dir, "https://example.com/tasks/abc999_a"),
        ("samples", task_dir, "https://example.com/tasks/abc999_a"),
    ]


def test_download_task_samples_allows_tasks_without_samples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir = tmp_path / "A"
    test_dir = task_dir / "test"
    test_dir.mkdir(parents=True)
    stale_sample = test_dir / "sample-1.in"
    stale_sample.write_text("old\n", encoding="utf-8")

    def fake_run_oj_command(args: list[str], *, cwd: Path | None = None) -> None:
        raise subprocess.CalledProcessError(1, ["oj", *args], output="ERROR: Sample not found\n")

    monkeypatch.setattr(cli, "run_oj_command", fake_run_oj_command)

    cli.download_task_samples("https://atcoder.jp/contests/abc466/tasks/abc466_c", task_dir)

    out = capsys.readouterr().out
    assert "No sample cases found for https://atcoder.jp/contests/abc466/tasks/abc466_c" in out
    assert not stale_sample.exists()
    assert test_dir.is_dir()


def test_download_task_samples_still_fails_on_other_oj_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_dir = tmp_path / "A"
    (task_dir / "test").mkdir(parents=True)
    for name in ("sample-1.in", "sample-1.out", "sample-notes.md", "sample-extra.in"):
        (task_dir / "test" / name).write_text("old")

    def fake_run_oj_command(args: list[str], *, cwd: Path | None = None) -> None:
        (Path(args[args.index("-d") + 1]) / "sample-1.in").write_text("partial")
        raise subprocess.CalledProcessError(1, ["oj", *args], output='ERROR: The URL "https://example.com" is not supported\n')

    monkeypatch.setattr(cli, "run_oj_command", fake_run_oj_command)

    with pytest.raises(subprocess.CalledProcessError):
        cli.download_task_samples("https://example.com", task_dir)
    assert list(task_dir.iterdir()) == [task_dir / "test"]
    for name in ("sample-1.in", "sample-1.out", "sample-notes.md", "sample-extra.in"):
        assert (task_dir / "test" / name).read_text() == "old"


@pytest.mark.parametrize("as_bytes", [False, True])
def test_download_samples_retries_rate_limit(tmp_path, monkeypatch, network_clock, as_bytes):
    calls = []
    task_dir = tmp_path / "A"
    (task_dir / "test").mkdir(parents=True)
    custom_case = task_dir / "test" / "custom.in"
    custom_case.write_text("keep\n")
    (task_dir / "test/sample-notes.md").write_text("notes")
    (task_dir / "test/sample-extra.out").write_text("custom")
    (task_dir / "test/sample-1.in").write_text("old")
    (task_dir / "test/sample-2.out").write_text("obsolete")

    def download(args, *, cwd):
        calls.append((args, cwd))
        staging = Path(args[args.index("-d") + 1])
        assert staging.parent == task_dir and staging != task_dir / "test"
        assert (task_dir / "test/sample-1.in").read_text() == "old"
        if len(calls) <= 2:
            (staging / "sample-3.in").write_text("partial")
            output = "[ERROR] 429 Client Error: Too Many Requests for url: https://atcoder.jp/tasks"
            raise subprocess.CalledProcessError(1, args, output=output.encode() if as_bytes else output)
        (staging / "sample-1.in").write_text("1\n")
        (staging / "sample-1.out").write_text("2\n")

    monkeypatch.setattr(cli, "run_oj_command", download)
    cli.download_task_samples("https://atcoder.jp/tasks", task_dir)
    assert len(calls) == 3
    for args, cwd in calls:
        assert cwd == task_dir
        assert args[:3] == ["download", "https://atcoder.jp/tasks", "-d"]
        assert args[4:] == ["-f", "sample-%i.%e"]
        assert not Path(args[3]).exists()
    assert network_clock.sleeps == [5, 10]
    assert custom_case.read_text() == "keep\n"
    assert (task_dir / "test/sample-notes.md").read_text() == "notes"
    assert (task_dir / "test/sample-extra.out").read_text() == "custom"
    assert not (task_dir / "test/sample-2.out").exists()
    assert not (task_dir / "test/sample-3.in").exists()
    assert (task_dir / "test/sample-1.out").read_text() == "2\n"
    assert (task_dir / "test" / "sample-1.in").read_text() == "1\n"


@pytest.mark.parametrize("code", [403, 429])
def test_download_samples_retry_limit(tmp_path, monkeypatch, network_clock, code):
    calls = []

    def download(args, *, cwd):
        calls.append(args)
        # A 429 in the URL alone must not trigger retries.
        raise subprocess.CalledProcessError(
            1, args, stderr=f"{code} Client Error for url: https://atcoder.jp/contests/abc429/tasks/abc429_a"
        )

    monkeypatch.setattr(cli, "run_oj_command", download)
    with pytest.raises(subprocess.CalledProcessError):
        cli.download_task_samples("https://atcoder.jp/contests/abc429/tasks/abc429_a", tmp_path)
    assert len(calls) == (5 if code == 429 else 1)
    assert network_clock.sleeps == ([5, 10, 20, 40] if code == 429 else [])


def test_new_many_tasks_recovers_from_statement_and_sample_rate_limits(tmp_path, monkeypatch, network_clock):
    workspace, contest_dir = build_workspace(tmp_path, "manytasks")
    monkeypatch.chdir(workspace)
    labels = [f"T{i:02}" for i in range(40)]
    links = "".join(
        f'<a href="/contests/manytasks/tasks/task_{label}">{text}</a>'
        for label in labels
        for text in (label, f"Problem {label}")
    )
    tasks_page = f"<title>Tasks - Many tasks</title>{links}"
    task_page = '<div id="task-statement"><span class="lang-ja">日本語</span><span class="lang-en">English</span></div>'
    attempts = Counter()
    request_times = []

    class Opener:
        def open(self, request, timeout):
            url = request.full_url
            request_times.append(network_clock.now)
            attempts[("page", url)] += 1
            if url.endswith("task_T20") and attempts[("page", url)] == 1:
                raise HTTPError(url, 429, "Too Many Requests", Message(), None)
            body = tasks_page if url.endswith("tasks?lang=en") else task_page
            return BytesIO(body.encode())

    def download(args, *, cwd):
        url = args[1]
        request_times.append(network_clock.now)
        attempts[("sample", url)] += 1
        if url.endswith("task_T30") and attempts[("sample", url)] == 1:
            raise subprocess.CalledProcessError(1, args, output="429 Client Error: Too Many Requests")
        (Path(args[args.index("-d") + 1]) / "sample-1.in").write_text("1\n")

    monkeypatch.setattr(atcoder, "_build_url_opener", lambda path: Opener())
    monkeypatch.setattr(cli, "run_oj_command", download)
    assert cli.main(["new", "manytasks"]) == 0
    assert len(request_times) == 83  # metadata, 40 statements, 40 samples, two retries
    assert all(b - a >= 1 for a, b in zip(request_times, request_times[1:]))
    assert network_clock.sleeps.count(5) == 2
    metadata = json.loads((contest_dir / "contest.cp.json").read_text())
    assert len(metadata["tasks"]) == 40
    for label in labels:
        assert (contest_dir / label / "problem.ja.md").read_text() == "日本語\n"
        assert (contest_dir / label / "problem.en.md").read_text() == "English\n"
        assert (contest_dir / label / "test" / "sample-1.in").read_text() == "1\n"


def test_new_can_write_ai_policy_into_contest_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")

    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        cli,
        "fetch_contest_metadata",
        lambda contest_id: (
            {"id": contest_id, **PAST, "title": "AtCoder Weekday Contest 001", "url": f"https://atcoder.jp/contests/{contest_id}"},
            [{"label": "A", "id": f"{contest_id}_a", "title": "A", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_a"}],
        ),
    )
    monkeypatch.setattr(cli, "write_problem_statements", lambda task_dir, task_url: None)
    monkeypatch.setattr(cli, "download_task_samples", lambda task_url, task_dir: None)

    assert (
        cli.main(
            [
                "new",
                "awc001",
                "--ai-submission",
                "allowed",
                "--ai-notes",
                "AI use permitted by this contest. Verified manually.",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "Updated metadata: contest.cp.json" in out

    metadata = json.loads((workspace / "contests" / "awc001" / "contest.cp.json").read_text(encoding="utf-8"))
    assert metadata["ai_policy"] == {
        "submission": "allowed",
        "notes": "AI use permitted by this contest. Verified manually.",
    }


def test_new_can_generate_test_and_submit_ai_for_all_created_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")
    launched: list[argparse.Namespace] = []

    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        cli,
        "fetch_contest_metadata",
        lambda contest_id: (
            {"id": contest_id, **PAST, "title": "AtCoder Weekday Contest 001", "url": f"https://atcoder.jp/contests/{contest_id}"},
            [
                {"label": "A", "id": f"{contest_id}_a", "title": "A", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_a"},
                {"label": "B", "id": f"{contest_id}_b", "title": "B", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_b"},
            ],
        ),
    )
    monkeypatch.setattr(cli, "write_problem_statements", lambda task_dir, task_url: None)
    monkeypatch.setattr(cli, "download_task_samples", lambda task_url, task_dir: None)
    monkeypatch.setattr(cli, "command_ai_solve", lambda args: launched.append(args) or 0)

    assert (
        cli.main(
            [
                "new",
                "awc001",
                "--practice", "--allow-ai",
                "--ai-submission",
                "allowed",
                "--ai-solve-all",
                "--provider", "omlx",
                "--model", "local-model",
                "--test",
                "--submit",
                "--ai-confirm-execute-all",
                "ALLOW-AI-CODEGEN",
                "--ai-confirm-submit-all",
                "SUBMIT-AI-TO-ATCODER",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "=== AI Batch Start: A (generate/test/submit) ===" in out
    assert "=== AI Batch Start: B (generate/test/submit) ===" in out
    assert "=== AI Batch Success: A ===" in out
    assert "=== AI Batch Success: B ===" in out
    assert "AI batch summary for awc001:" in out
    assert [Path(args.task_dir).name for args in launched] == ["A", "B"]
    assert all((args.provider, args.model) == ("omlx", "local-model") for args in launched)
    assert all(args.confirm_execute == "ALLOW-AI-CODEGEN" for args in launched)
    assert all(args.confirm_submit == "SUBMIT-AI-TO-ATCODER" for args in launched)
    assert all(args.test is True for args in launched)
    assert all(args.submit is True for args in launched)
    assert all(args.parallel == 1 for args in launched)


def test_new_ai_all_requires_allow_ai_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")
    monkeypatch.chdir(workspace)

    with pytest.raises(SystemExit, match="requires --allow-ai"):
        cli.main(["new", "awc001", "--ai-solve-all"])


def test_new_ai_all_test_mode_does_not_require_allowed_ai_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")
    launched: list[argparse.Namespace] = []

    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        cli,
        "fetch_contest_metadata",
        lambda contest_id: (
            {"id": contest_id, **PAST, "title": "AtCoder Weekday Contest 001", "url": f"https://atcoder.jp/contests/{contest_id}"},
            [{"label": "A", "id": f"{contest_id}_a", "title": "A", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_a"}],
        ),
    )
    monkeypatch.setattr(cli, "write_problem_statements", lambda task_dir, task_url: None)
    monkeypatch.setattr(cli, "download_task_samples", lambda task_url, task_dir: None)
    monkeypatch.setattr(cli, "command_ai_solve", lambda args: launched.append(args) or 0)

    assert (
        cli.main(
            [
                "new",
                "awc001",
                "--practice", "--allow-ai",
                "--ai-solve-all",
                "--test",
                "--ai-confirm-execute-all",
                "ALLOW-AI-CODEGEN",
            ]
        )
        == 0
    )

    assert len(launched) == 1
    assert launched[0].test is True
    assert launched[0].submit is False
    assert launched[0].confirm_submit is None


def test_new_ai_solve_all_continues_after_task_failure_and_reports_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")
    launched: list[str] = []

    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        cli,
        "fetch_contest_metadata",
        lambda contest_id: (
            {"id": contest_id, **PAST, "title": "AtCoder Weekday Contest 001", "url": f"https://atcoder.jp/contests/{contest_id}"},
            [
                {"label": "A", "id": f"{contest_id}_a", "title": "A", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_a"},
                {"label": "B", "id": f"{contest_id}_b", "title": "B", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_b"},
                {"label": "C", "id": f"{contest_id}_c", "title": "C", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_c"},
            ],
        ),
    )
    monkeypatch.setattr(cli, "write_problem_statements", lambda task_dir, task_url: None)
    monkeypatch.setattr(cli, "download_task_samples", lambda task_url, task_dir: None)

    def fake_command_ai_solve(args: argparse.Namespace) -> int:
        task_name = Path(args.task_dir).name
        launched.append(task_name)
        if task_name == "B":
            return 1
        return 0

    monkeypatch.setattr(cli, "command_ai_solve", fake_command_ai_solve)

    assert (
        cli.main(
            [
                "new",
                "awc001",
                "--practice", "--allow-ai",
                "--ai-solve-all",
                "--test",
                "--ai-confirm-execute-all",
                "ALLOW-AI-CODEGEN",
            ]
        )
        == 1
    )

    out = capsys.readouterr().out
    assert launched == ["A", "B", "C"]
    assert "=== AI Batch Start: A (generate/test) ===" in out
    assert "=== AI Batch Start: B (generate/test) ===" in out
    assert "=== AI Batch Start: C (generate/test) ===" in out
    assert "=== AI Batch Failed: B ===" in out
    assert "Skipping B and continuing" in out
    assert "failed: 1" in out
    assert "failed task B: AI solve returned exit code 1" in out


def test_new_ai_solve_all_can_run_tasks_in_parallel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")
    active = 0
    max_active = 0
    lock = threading.Lock()

    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        cli,
        "fetch_contest_metadata",
        lambda contest_id: (
            {"id": contest_id, **PAST, "title": "AtCoder Weekday Contest 001", "url": f"https://atcoder.jp/contests/{contest_id}"},
            [
                {"label": "A", "id": f"{contest_id}_a", "title": "A", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_a"},
                {"label": "B", "id": f"{contest_id}_b", "title": "B", "url": f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_b"},
            ],
        ),
    )
    monkeypatch.setattr(cli, "write_problem_statements", lambda task_dir, task_url: None)
    monkeypatch.setattr(cli, "download_task_samples", lambda task_url, task_dir: None)

    def fake_command_ai_solve(args: argparse.Namespace) -> int:
        nonlocal active, max_active
        print(f"worker:{Path(args.task_dir).name}")
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return 0

    monkeypatch.setattr(cli, "command_ai_solve", fake_command_ai_solve)

    assert (
        cli.main(
            [
                "new",
                "awc001",
                "--practice", "--allow-ai",
                "--ai-solve-all",
                "--parallel",
                "2",
                "--ai-confirm-execute-all",
                "ALLOW-AI-CODEGEN",
            ]
        )
        == 0
    )

    assert max_active == 2
    out = capsys.readouterr().out
    assert "worker:A" in out
    assert "worker:B" in out


def test_ai_solve_uses_absolute_script_path_for_test_from_non_task_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")

    tested: list[argparse.Namespace] = []

    monkeypatch.chdir(workspace / "contests")
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="print('ok')\n"))
    monkeypatch.setattr(cli, "command_test", lambda args: tested.append(args) or 0)

    assert cli.main(["ai", "solve", "--task-dir", str(task_dir), "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert len(tested) == 1
    assert tested[0].script == str(task_dir / "ai.main.py")


def test_new_ai_all_submit_requires_allowed_ai_submission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "awc001")
    monkeypatch.chdir(workspace)

    with pytest.raises(SystemExit, match="requires --ai-submission allowed"):
        cli.main(["new", "awc001", "--practice", "--allow-ai", "--ai-solve-all", "--test", "--submit"])


@pytest.mark.parametrize("options", [[], ["--cases", "1"]])
def test_random_test_propagates_wrong_answer(tmp_path, monkeypatch, options):
    _, contest = build_workspace(tmp_path)
    task = contest / "A"
    task.mkdir()
    monkeypatch.chdir(task)
    assert cli.main(["random", "init"]) == 0
    tester = task / "tester.py"
    tester.write_text(tester.read_text().replace("num_of_cases=100", "num_of_cases=1"))
    (task / "main.py").write_text("print('wrong')\n")
    assert cli.main(["random", "test", *options]) == 1
    assert Path.cwd() == task
    (task / "main.py").write_text("print(input())\n")
    assert cli.main(["random", "test", *options]) == 0


def test_random_test_cli_overrides_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "tester.py").write_text(
        "\n".join(
            [
                "CONFIG = dict(",
                "    num_of_cases=100,",
                "    random_seed=0,",
                "    timeout=2.0,",
                "    verbose=False,",
                "    stop_on_failure=False,",
                "    interactive=False,",
                "    generator='generator.py',",
                "    naive='naive.py',",
                "    judge='judge.py',",
                ")",
                "",
            ]
        ),
        encoding="utf-8",
    )

    received: dict[str, object] = {}

    def fake_run(task, args, config, **kwargs):
        received.update(config)
        return {"AC": config["num_of_cases"]}

    monkeypatch.setattr(cli.testing, "run", fake_run)
    start_cwd = Path.cwd()

    assert cli.main(["random", "test", "--task-dir", str(task_dir), "--cases", "7", "--seed", "13", "--timeout", "0.5", "--verbose", "--stop-on-failure"]) == 0

    assert received["num_of_cases"] == 7
    assert received["random_seed"] == 13
    assert received["timeout"] == 0.5
    assert received["verbose"] is True
    assert received["stop_on_failure"] is True
    assert Path.cwd() == start_cwd


def test_doctor_reports_ok_for_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, _contest_dir = build_workspace(tmp_path, "abc999")
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(cli, "locate_cplib_expander", lambda start: workspace / "fake-expander.sh")
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/pbcopy" if name == "pbcopy" else None)

    assert cli.main(["doctor"]) == 0

    out = capsys.readouterr().out
    assert "[OK] workspace:" in out
    assert "[OK] cplib:" in out
    assert "[OK] oj:" in out
    assert "[OK] cplib-expander:" in out
    assert "[OK] templates:" in out


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from cplib.heuristic import TimeManager\n", True),
        ("from cplib.tools.fastio import FastIO\n", True),
        ("import cplib.heuristic\n", True),
        ("import cplib.heuristic as heuristic\n", True),
        ("import math\n", False),
    ],
)
def test_has_cplib_imports_detects_supported_import_styles(
    tmp_path: Path, source: str, expected: bool
) -> None:
    path = tmp_path / "main.py"
    path.write_text(source, encoding="utf-8")

    assert cli.has_cplib_imports(path) is expected


def test_open_prints_path_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.chdir(contest_dir)

    assert cli.main(["open", "A", "--file", "main.py"]) == 0

    out = capsys.readouterr().out.strip()
    assert out == str(task_dir / "main.py")


def test_open_can_launch_vscode_without_printing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()

    launched: list[tuple[list[str], Path | None]] = []

    monkeypatch.chdir(contest_dir)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "A", "--code", "--no-print-path"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [(["/usr/bin/code", *safety.CONTEST_FLAGS, str(task_dir)], None)]


def test_vscode_overrides_default_editor_and_can_reuse_window(tmp_path, monkeypatch):
    workspace, contest = build_workspace(tmp_path)
    task = contest / "A"
    task.mkdir()
    (task / "main.py").touch()
    (workspace / "contest-tools.toml").write_text(
        '[open]\ndefault_layout = "nvim"\n[open.layouts.nvim]\ncommand = ["nvim", "{main_py}"]\n'
        '[switch.layouts.vscode]\ncommand = ["code", "--reuse-window", "{problem_ja_md}", "{main_py}"]\n'
    )
    launched = []
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))
    assert cli.main(["open", "abc999/A", "--file", "main.py", "--code"]) == 0
    assert cli.main(["switch", "abc999/A", "--layout", "vscode"]) == 0
    assert launched == [
        (["/usr/bin/code", *safety.CONTEST_FLAGS, str(task / "main.py")], None),
        (["code", *safety.CONTEST_FLAGS, "--reuse-window", str(task / "problem.ja.md"), str(task / "main.py")], task),
    ]


def test_open_can_run_configured_layout_from_task_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[open.layouts.nvim_task]",
                "command = [",
                '  "nvim",',
                '  "-c", "edit {problem_ja_md}",',
                '  "-c", "vsplit {main_py}",',
                '  "-c", "normal \\\\<Space>tt",',
                "]",
                "print_path = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "--layout", "nvim_task"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [
        (
            [
                "nvim",
                "-c",
                f"edit {task_dir / 'problem.ja.md'}",
                "-c",
                f"vsplit {task_dir / 'main.py'}",
                "-c",
                "normal \\<Space>tt",
            ],
            task_dir,
        )
    ]


def test_open_can_use_default_layout_from_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[open]",
                'default_layout = "echo_task"',
                "",
                "[open.layouts.echo_task]",
                'command = ["runner", "{task_dir}"]',
                "print_path = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "A"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [(["runner", str(task_dir)], task_dir)]


def test_open_can_run_configured_layout_for_another_task_in_same_contest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    current_task_dir = contest_dir / "C"
    current_task_dir.mkdir()
    target_task_dir = contest_dir / "D"
    target_task_dir.mkdir()
    (target_task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (target_task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[open.layouts.nvim_task]",
                "command = [",
                '  "nvim",',
                '  "-c", "edit {problem_ja_md}",',
                '  "-c", "vsplit {main_py}",',
                '  "-c", "normal \\\\<Space>tt",',
                "]",
                "print_path = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(current_task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "D", "--layout", "nvim_task"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [
        (
            [
                "nvim",
                "-c",
                f"edit {target_task_dir / 'problem.ja.md'}",
                "-c",
                f"vsplit {target_task_dir / 'main.py'}",
                "-c",
                "normal \\<Space>tt",
            ],
            target_task_dir,
        )
    ]


def test_open_can_run_configured_layout_for_task_in_another_contest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc001")
    current_task_dir = contest_dir / "C"
    current_task_dir.mkdir()
    other_contest_dir = workspace / "contests" / "abc002"
    other_contest_dir.mkdir()
    target_task_dir = other_contest_dir / "E"
    target_task_dir.mkdir()
    (target_task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (target_task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[open.layouts.nvim_task]",
                "command = [",
                '  "nvim",',
                '  "-c", "edit {problem_ja_md}",',
                '  "-c", "vsplit {main_py}",',
                '  "-c", "normal \\\\<Space>tt",',
                "]",
                "print_path = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(current_task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "abc002/E", "--layout", "nvim_task"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [
        (
            [
                "nvim",
                "-c",
                f"edit {target_task_dir / 'problem.ja.md'}",
                "-c",
                f"vsplit {target_task_dir / 'main.py'}",
                "-c",
                "normal \\<Space>tt",
            ],
            target_task_dir,
        )
    ]


def test_open_layout_can_still_print_target_path_when_requested(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[open.layouts.nvim_task]",
                'command = ["nvim", "{task_dir}"]',
                "print_path = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "--layout", "nvim_task", "--print-path"]) == 0

    assert capsys.readouterr().out.strip() == str(task_dir)
    assert launched == [(["nvim", str(task_dir)], task_dir)]


def test_switch_can_run_configured_layout_for_another_task_in_same_contest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    current_task_dir = contest_dir / "C"
    current_task_dir.mkdir()
    target_task_dir = contest_dir / "D"
    target_task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[switch.layouts.nvim_solve]",
                'command = ["switcher", "{task_dir}", "{main_py}", "{problem_ja_md}"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(current_task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["switch", "D", "--layout", "nvim_solve"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [
        (
            [
                "switcher",
                str(target_task_dir),
                str(target_task_dir / "main.py"),
                str(target_task_dir / "problem.ja.md"),
            ],
            target_task_dir,
        )
    ]


def test_switch_can_use_default_layout_from_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    current_task_dir = contest_dir / "C"
    current_task_dir.mkdir()
    target_task_dir = contest_dir / "D"
    target_task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[switch]",
                'default_layout = "echo_task"',
                "",
                "[switch.layouts.echo_task]",
                'command = ["switcher", "{task_dir}"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(current_task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["switch", "D"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [(["switcher", str(target_task_dir)], target_task_dir)]


def test_switch_can_run_configured_layout_for_task_in_another_contest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc001")
    current_task_dir = contest_dir / "C"
    current_task_dir.mkdir()
    other_contest_dir = workspace / "contests" / "abc002"
    other_contest_dir.mkdir()
    target_task_dir = other_contest_dir / "E"
    target_task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[switch.layouts.nvim_solve]",
                'command = ["switcher", "{task_dir}"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(current_task_dir)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["switch", "abc002/E", "--layout", "nvim_solve"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [(["switcher", str(target_task_dir)], target_task_dir)]


def test_switch_layout_can_use_env_placeholder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[switch.layouts.nvim_solve]",
                'command = ["nvr", "--servername", "{env:NVIM}", "-cc", "edit {main_py}"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(task_dir)
    monkeypatch.setenv("NVIM", "/tmp/nvim.sock")
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["switch", "A", "--layout", "nvim_solve"]) == 0
    assert launched == [(["nvr", "--servername", "/tmp/nvim.sock", "-cc", f"edit {task_dir / 'main.py'}"], task_dir)]


def test_switch_fails_when_required_env_placeholder_is_not_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[switch.layouts.nvim_solve]",
                'command = ["nvr", "--servername", "{env:NVIM}"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(task_dir)
    monkeypatch.delenv("NVIM", raising=False)

    with pytest.raises(SystemExit, match=r"required environment variable is not set: NVIM"):
        cli.main(["switch", "A", "--layout", "nvim_solve"])


def test_open_layout_can_use_env_placeholder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[open.layouts.echo_env]",
                'command = ["runner", "{env:CT_TEST_ENV}", "{task_dir}"]',
                "print_path = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    launched: list[tuple[list[str], Path | None]] = []
    monkeypatch.chdir(task_dir)
    monkeypatch.setenv("CT_TEST_ENV", "ok")
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launched.append((cmd, cwd)))

    assert cli.main(["open", "A", "--layout", "echo_env"]) == 0

    assert capsys.readouterr().out == ""
    assert launched == [(["runner", "ok", str(task_dir)], task_dir)]


def test_main_new_archives_current_and_creates_fresh_template(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('old')\n", encoding="utf-8")

    generated_ids = iter(["20260321-120000"])
    monkeypatch.setattr(main_versions, "make_archive_id", lambda: next(generated_ids))
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr("builtins.input", lambda prompt: "y" if "Save current" in prompt else "retry")

    assert cli.main(["main", "new"]) == 0

    out = capsys.readouterr().out
    assert "Archived current main.py as 20260321-120000 (retry)" in out
    assert "Created fresh main.py" in out
    assert "def main() -> None:" in main_path.read_text(encoding="utf-8")

    entries = main_versions.load_archive_index(task_dir)
    assert [entry["id"] for entry in entries] == ["20260321-120000"]
    assert [entry["name"] for entry in entries] == ["retry"]
    archived = task_dir / ".ct-main" / "20260321-120000-retry.py"
    assert archived.read_text(encoding="utf-8") == "print('old')\n"


def test_main_use_switches_by_name_and_preserves_current_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('first')\n", encoding="utf-8")

    generated_ids = iter(["20260321-120000", "20260321-120500"])
    monkeypatch.setattr(main_versions, "make_archive_id", lambda: next(generated_ids))
    monkeypatch.chdir(task_dir)

    assert cli.main(["main", "save", "first"]) == 0

    main_path.write_text("print('second')\n", encoding="utf-8")
    assert cli.main(["main", "use", "first", "--save-current", "always", "--save-as", "second"]) == 0

    out = capsys.readouterr().out
    assert "Switched main.py to 20260321-120000 (first)" in out
    assert main_path.read_text(encoding="utf-8") == "print('first')\n"

    entries = main_versions.load_archive_index(task_dir)
    assert [(entry["id"], entry["name"]) for entry in entries] == [
        ("20260321-120000", "first"),
        ("20260321-120500", "second"),
    ]


def test_main_save_prompts_for_optional_name_and_allows_blank(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('snapshot')\n", encoding="utf-8")

    generated_ids = iter(["20260321-120000", "20260321-120500"])
    monkeypatch.setattr(main_versions, "make_archive_id", lambda: next(generated_ids))
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr("builtins.input", lambda prompt: "")

    assert cli.main(["main", "save"]) == 0
    main_path.write_text("print('snapshot-2')\n", encoding="utf-8")
    assert cli.main(["main", "save"]) == 0

    out = capsys.readouterr().out
    assert "Saved main.py as 20260321-120000 (unnamed)" in out
    assert "Saved main.py as 20260321-120500 (unnamed)" in out

    entries = main_versions.load_archive_index(task_dir)
    assert [(entry["id"], entry["name"]) for entry in entries] == [
        ("20260321-120000", ""),
        ("20260321-120500", ""),
    ]


def test_main_new_can_discard_current_main_when_not_saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('old')\n", encoding="utf-8")

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    assert cli.main(["main", "new"]) == 0

    out = capsys.readouterr().out
    assert "Discarding current main.py" in out
    assert "Created fresh main.py" in out
    assert "def main() -> None:" in main_path.read_text(encoding="utf-8")
    assert main_versions.load_archive_index(task_dir) == []


def test_main_use_can_prompt_for_unnamed_archive_before_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('first')\n", encoding="utf-8")

    generated_ids = iter(["20260321-120000", "20260321-120500"])
    monkeypatch.setattr(main_versions, "make_archive_id", lambda: next(generated_ids))
    monkeypatch.chdir(task_dir)

    assert cli.main(["main", "save", "first"]) == 0

    main_path.write_text("print('second')\n", encoding="utf-8")
    answers = iter(["y", ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert cli.main(["main", "use", "first"]) == 0

    out = capsys.readouterr().out
    assert "Archived current main.py as 20260321-120500 (unnamed)" in out
    assert "Switched main.py to 20260321-120000 (first)" in out
    assert main_path.read_text(encoding="utf-8") == "print('first')\n"

    entries = main_versions.load_archive_index(task_dir)
    assert [(entry["id"], entry["name"]) for entry in entries] == [
        ("20260321-120000", "first"),
        ("20260321-120500", ""),
    ]


def test_main_save_rejects_duplicate_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('first')\n", encoding="utf-8")

    generated_ids = iter(["20260321-120000"])
    monkeypatch.setattr(main_versions, "make_archive_id", lambda: next(generated_ids))
    monkeypatch.chdir(task_dir)

    assert cli.main(["main", "save", "first"]) == 0

    main_path.write_text("print('second')\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="saved name already exists: first"):
        cli.main(["main", "save", "first"])


def test_main_save_rejects_archive_id_like_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('hello')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)

    with pytest.raises(SystemExit, match="saved name must not look like an archive id: 20260321-120000"):
        cli.main(["main", "save", "20260321-120000"])


def test_main_list_shows_current_and_saved_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('hello')\n", encoding="utf-8")
    (task_dir / ".ct-main").mkdir()
    write_json(
        task_dir / ".ct-main" / "index.json",
        [
            {
                "id": "20260321-120000",
                "name": "first",
                "file": "20260321-120000-first.py",
                "saved_at": "2026-03-21T12:00:00+09:00",
            }
        ],
    )
    (task_dir / ".ct-main" / "20260321-120000-first.py").write_text("print('first')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)

    assert cli.main(["main", "list"]) == 0

    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert lines[0] == f"current\t-\t-\t{main_path}"
    assert lines[1] == f"saved\t20260321-120000\tfirst\t{task_dir / '.ct-main' / '20260321-120000-first.py'}"


def test_main_delete_removes_selected_saved_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('current')\n", encoding="utf-8")
    (task_dir / ".ct-main").mkdir()
    write_json(
        task_dir / ".ct-main" / "index.json",
        [
            {
                "id": "20260321-120000",
                "name": "first",
                "file": "20260321-120000-first.py",
                "saved_at": "2026-03-21T12:00:00+09:00",
            },
            {
                "id": "20260321-120500",
                "name": "",
                "file": "20260321-120500.py",
                "saved_at": "2026-03-21T12:05:00+09:00",
            },
        ],
    )
    (task_dir / ".ct-main" / "20260321-120000-first.py").write_text("print('first')\n", encoding="utf-8")
    (task_dir / ".ct-main" / "20260321-120500.py").write_text("print('second')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)

    assert cli.main(["main", "delete", "first"]) == 0

    out = capsys.readouterr().out
    assert "Deleted saved main.py version 20260321-120000 (first)" in out
    assert not (task_dir / ".ct-main" / "20260321-120000-first.py").exists()
    assert (task_dir / ".ct-main" / "20260321-120500.py").exists()
    entries = main_versions.load_archive_index(task_dir)
    assert [(entry["id"], entry["name"]) for entry in entries] == [("20260321-120500", "")]


def test_main_purge_can_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / ".ct-main").mkdir()
    write_json(
        task_dir / ".ct-main" / "index.json",
        [
            {
                "id": "20260321-120000",
                "name": "first",
                "file": "20260321-120000-first.py",
                "saved_at": "2026-03-21T12:00:00+09:00",
            }
        ],
    )
    (task_dir / ".ct-main" / "20260321-120000-first.py").write_text("print('first')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    assert cli.main(["main", "purge"]) == 0

    out = capsys.readouterr().out
    assert "Cancelled purge" in out
    assert (task_dir / ".ct-main" / "index.json").exists()
    assert (task_dir / ".ct-main" / "20260321-120000-first.py").exists()


def test_main_purge_removes_all_saved_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / ".ct-main").mkdir()
    write_json(
        task_dir / ".ct-main" / "index.json",
        [
            {
                "id": "20260321-120000",
                "name": "first",
                "file": "20260321-120000-first.py",
                "saved_at": "2026-03-21T12:00:00+09:00",
            },
            {
                "id": "20260321-120500",
                "name": "",
                "file": "20260321-120500.py",
                "saved_at": "2026-03-21T12:05:00+09:00",
            },
        ],
    )
    (task_dir / ".ct-main" / "20260321-120000-first.py").write_text("print('first')\n", encoding="utf-8")
    (task_dir / ".ct-main" / "20260321-120500.py").write_text("print('second')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)

    assert cli.main(["main", "purge", "--yes"]) == 0

    out = capsys.readouterr().out
    assert "Deleted 2 saved main.py version(s)" in out
    assert not (task_dir / ".ct-main").exists()


def test_test_can_trigger_submit_after_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")

    executed: list[tuple[list[str], Path | None]] = []
    submitted: list[argparse.Namespace] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: executed.append((cmd, cwd)) or "")
    monkeypatch.setattr(cli, "command_submit", lambda args: submitted.append(args) or 0)
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)

    assert cli.main(["test", "--submit", "--submit-dry-run"]) == 0

    out = capsys.readouterr().out
    assert "All sample tests passed; invoking submit flow" in out
    assert len(executed) == 1
    assert executed[0][1] == task_dir
    assert submitted[0].script == "main.py"
    assert submitted[0].task_dir == str(task_dir)
    assert submitted[0].dry_run is True


def test_test_can_forward_submit_watch_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")

    submitted: list[argparse.Namespace] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: "")
    monkeypatch.setattr(cli, "command_submit", lambda args: submitted.append(args) or 0)
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)

    assert cli.main(["test", "--submit", "--watch", "--watch-interval", "5"]) == 0

    assert submitted[0].watch is True
    assert submitted[0].watch_interval == 5.0


def test_test_can_pass_judge_command_to_oj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")

    executed: list[tuple[list[str], Path | None]] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: executed.append((cmd, cwd)) or "")
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)

    assert cli.main(["test", "--judge-command", "./spj.py"]) == 0

    assert len(executed) == 1
    assert "--judge-command" in executed[0][0]
    assert "./spj.py" in executed[0][0]


def test_test_can_run_interactive_judge_via_oj_test_reactive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")

    executed: list[tuple[list[str], Path | None]] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: executed.append((cmd, cwd)) or "")
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)

    assert cli.main(["test", "--interactive-judge", "python3 interactive_judge.py"]) == 0

    assert len(executed) == 1
    assert "test-reactive" in executed[0][0]
    assert "python3 interactive_judge.py" in executed[0][0]


def test_test_interactive_judge_conflicts_with_special_judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")

    monkeypatch.chdir(task_dir)

    with pytest.raises(SystemExit, match="cannot be used with --judge-command"):
        cli.main(["test", "--interactive-judge", "python3 interactive_judge.py", "--judge-command", "./spj.py"])


def test_test_watch_requires_submit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")

    monkeypatch.chdir(task_dir)

    with pytest.raises(SystemExit, match="`ct test --watch` requires --submit"):
        cli.main(["test", "--watch"])


@pytest.mark.parametrize("command", [["test"], ["test", "--ahc"], ["ahc", "run"]])
def test_no_expand_runs_and_copies_source_without_touching_output(tmp_path, monkeypatch, command):
    _, contest = build_workspace(tmp_path)
    task = contest / "A"
    task.mkdir()
    source = task / "solution.py"
    source.write_text("import cplib\n")
    output = task / "submit.py"
    output.write_text("previous submission\n")
    tested = []
    copied = []

    def run_oj(cmd, *, cwd):
        assert cmd[3] == "t"
        assert cmd[cmd.index("-c") + 1] == f"{sys.executable} solution.py"
        tested.append(cwd / "solution.py")
        return ""

    monkeypatch.chdir(task)
    monkeypatch.setattr(cli, "locate_cplib_expander", lambda start: pytest.fail("unexpected expansion"))
    monkeypatch.setattr(cli, "run_checked_live", run_oj)
    monkeypatch.setattr(cli, "_run_ahc_batch_test", lambda args, task_dir, script_path: tested.append(script_path) or 0)
    monkeypatch.setattr(cli, "copy_to_clipboard", copied.append)
    assert cli.main([*command, "solution.py", "--no-expand"]) == 0
    assert tested == copied == [source]
    assert output.read_text() == "previous submission\n"


@pytest.mark.parametrize("option", ["--include-original", "--strip-comments", "--submit"])
def test_no_expand_rejects_conflicting_options_for_cplib(tmp_path, monkeypatch, option):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.py").write_text("import cplib\n")
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: pytest.fail("unexpected oj invocation"))
    with pytest.raises(SystemExit, match="--no-expand cannot be combined"):
        cli.main(["test", "--no-expand", option])


@pytest.mark.parametrize("flags", [["--include-original"], ["--strip-comments"], ["--include-original", "--strip-comments"]])
@pytest.mark.parametrize("command", [["test", "--submit"], ["test", "--ahc"], ["ahc", "run"], ["expand"], ["submit"]])
def test_expander_options_reach_expander_once(tmp_path, monkeypatch, command, flags):
    _, contest = build_workspace(tmp_path)
    task = contest / "A"
    task.mkdir()
    source = task / "main.py"
    source.write_text("import cplib\n")
    output = task / "expanded.py"
    expander = tmp_path / "expander.sh"
    calls = []
    tested = []
    submitted = []

    def expand(cmd, *, cwd):
        calls.append((cmd, cwd))
        output.write_text("# https://github.com/toyuzuko/cplib\nprint(1)\n")

    def run_oj(cmd, *, cwd):
        if cmd[3] == "submit":
            assert Path(cmd[-1]).read_bytes() == output.read_bytes()
            submitted.append(cwd / Path(cmd[-1]).name)
            return "https://atcoder.jp/contests/abc999/submissions/1"
        assert cmd[cmd.index("-c") + 1] == f"{sys.executable} expanded.py"
        tested.append(cwd / "expanded.py")
        return ""

    monkeypatch.chdir(task)
    monkeypatch.setattr(cli, "locate_cplib_expander", lambda start: expander)
    monkeypatch.setattr(cli, "run_checked", expand)
    monkeypatch.setattr(cli, "run_checked_live", run_oj)
    monkeypatch.setattr(cli, "_run_ahc_batch_test", lambda args, task_dir, script_path: tested.append(script_path) or 0)
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)
    assert cli.main([*command, "--output", output.name, *flags]) == 0
    assert calls == [([str(expander), *flags, str(source), str(output)], task)]
    assert tested == ([output] if command[0] in ("test", "ahc") else [])
    assert submitted == ([output] if command[0] == "submit" or "--submit" in command else [])


@pytest.mark.parametrize("cplib_location", ["workspace", "sibling", "tooling"])
@pytest.mark.parametrize("expander_path", ["expander.sh", "expander/cplib-expander.sh"])
def test_test_finds_cplib_expander_and_tests_expanded_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cplib_location: str, expander_path: str
) -> None:
    workspace, contest_dir = build_workspace(tmp_path)
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("from cplib.datastructure.dsu import DisjointSetUnion\n", encoding="utf-8")
    output_path = task_dir / "submit.py"

    tooling_dir = tmp_path / "tooling"
    monkeypatch.setattr(cli, "__file__", str(tooling_dir / "contest-tools" / "src" / "contest_tools" / "cli.py"))
    cplib_root = {"workspace": workspace, "sibling": tmp_path, "tooling": tooling_dir}[cplib_location] / "cplib"
    expander = cplib_root / expander_path
    expander.parent.mkdir(parents=True)
    expander.touch()
    expander.chmod(0o755)
    if expander_path == "expander.sh":
        # Prefer the current entry point even if the old script is still present.
        legacy_expander = cplib_root / "expander" / "cplib-expander.sh"
        legacy_expander.parent.mkdir()
        legacy_expander.touch()
        legacy_expander.chmod(0o755)

    executed: list[tuple[list[str], Path | None]] = []

    def fake_run_checked(cmd: list[str], *, cwd: Path | None = None) -> None:
        assert cmd == [str(expander), str(main_path), str(output_path)]
        assert cwd == task_dir
        output_path.write_text("print('expanded')\n", encoding="utf-8")

    monkeypatch.delenv("CPLIB_EXPANDER", raising=False)
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked", fake_run_checked)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: executed.append((cmd, cwd)) or "")

    assert cli.main(["test", "--no-copy"]) == 0
    assert output_path.read_text(encoding="utf-8") == "# Tool: https://github.com/toyuzuko/contest-tools\nprint('expanded')\n"
    assert len(executed) == 1
    cmd, cwd = executed[0]
    assert cmd[:4] == [sys.executable, "-m", "onlinejudge_command.main", "t"]
    assert cmd[cmd.index("-c") + 1] == f"{sys.executable} submit.py"
    assert cwd == task_dir


def test_expander_checks_permissions_and_resolves_relative_override(tmp_path, monkeypatch, capsys):
    workspace, contest = build_workspace(tmp_path)
    task = contest / "A"
    task.mkdir()
    (task / "main.py").write_text("import cplib\n")
    root = workspace / "cplib"
    (root / "expander").mkdir(parents=True)
    legacy = root / "expander/cplib-expander.sh"
    legacy.touch(mode=0o755)
    current = root / "expander.sh"
    current.write_text('#!/bin/sh\nprintf "print(42)\\n" > "$2"\n')
    current.chmod(0o644)
    monkeypatch.chdir(workspace)
    monkeypatch.delenv("CPLIB_EXPANDER", raising=False)
    assert cli.locate_cplib_expander(task) == legacy
    monkeypatch.setenv("CPLIB_EXPANDER", "cplib/expander.sh")
    assert cli.main(["doctor"]) == 1
    assert "[NG] cplib-expander" in capsys.readouterr().out
    current.chmod(0o755)
    assert cli.locate_cplib_expander(task) == current
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd: "")
    assert cli.main(["test", "contests/abc999/A/main.py", "--no-copy"]) == 0
    assert (task / "submit.py").read_text() == "# Tool: https://github.com/toyuzuko/contest-tools\nprint(42)\n"


def test_test_submits_expanded_artifact_when_needed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("from cplib.foo.bar import baz\n", encoding="utf-8")

    submitted: list[argparse.Namespace] = []

    def fake_command_expand(args: argparse.Namespace) -> int:
        Path(args.output).write_text("print('expanded')\n", encoding="utf-8")
        return 0

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "command_expand", fake_command_expand)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: "")
    monkeypatch.setattr(cli, "command_submit", lambda args: submitted.append(args) or 0)
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)

    assert cli.main(["test", "--submit"]) == 0
    assert submitted[0].script == "submit.py"


def test_test_does_not_submit_when_sample_tests_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    main_path = task_dir / "main.py"
    main_path.write_text("print('ng')\n", encoding="utf-8")

    submitted: list[argparse.Namespace] = []

    def failing_run_checked_live(cmd: list[str], cwd: Path | None = None) -> str:
        raise subprocess.CalledProcessError(1, cmd, output="sample failed")

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked_live", failing_run_checked_live)
    monkeypatch.setattr(cli, "command_submit", lambda args: submitted.append(args) or 0)

    assert cli.main(["test", "--submit"]) == 1
    assert submitted == []


def test_test_can_run_ahc_batch_and_write_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "ahc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('R')\n", encoding="utf-8")
    input_dir = task_dir / "tools" / "in"
    input_dir.mkdir(parents=True)
    (input_dir / "0000.txt").write_text("seed0\n", encoding="utf-8")
    (input_dir / "0001.txt").write_text("seed1\n", encoding="utf-8")

    visualizer_path = task_dir / "fake-vis.py"
    visualizer_path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env python3",
                "from pathlib import Path",
                "import sys",
                "",
                "score = int(Path(sys.argv[1]).stem) + 1",
                "Path('vis.html').write_text('<html></html>\\n', encoding='utf-8')",
                "print(f'Score = {score}')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    visualizer_path.chmod(0o755)

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "_resolve_ahc_visualizer_binary", lambda tools_dir: visualizer_path)

    assert cli.main(["test", "--ahc", "--parallel", "2", "--no-copy"]) == 0

    out = capsys.readouterr().out
    assert "AHC summary:" in out
    assert "total score: 3" in out
    latest = json.loads((task_dir / ".ct-ahc" / "latest.json").read_text(encoding="utf-8"))
    summary = json.loads(Path(latest["summary"]).read_text(encoding="utf-8"))
    assert summary["aggregate"]["succeeded"] == 2
    assert summary["aggregate"]["failed"] == 0
    assert summary["aggregate"]["total_score"] == 3.0
    assert (Path(summary["run_dir"]) / "0000" / "vis.html").is_file()


def test_test_ahc_can_run_cases_in_parallel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "ahc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('R')\n", encoding="utf-8")
    input_dir = task_dir / "tools" / "in"
    input_dir.mkdir(parents=True)
    for stem in ["0000", "0001"]:
        (input_dir / f"{stem}.txt").write_text("seed\n", encoding="utf-8")

    active = 0
    max_active = 0
    lock = threading.Lock()

    def fake_run_ahc_case(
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
    ):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return cli._AHCTestCaseResult(
            index=index,
            case_name=input_path.stem,
            input_path=str(input_path),
            output_path=str(run_dir / input_path.stem / "out.txt"),
            score=float(index + 1),
            score_text=str(index + 1),
            elapsed_seconds=0.05,
            succeeded=True,
            detail="",
            stderr_path=None,
            visualizer_log_path=None,
            html_path=None,
            web_visualizer_output_path=None,
            metrics={},
        )

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "_resolve_ahc_visualizer_binary", lambda tools_dir: task_dir / "fake-vis")
    monkeypatch.setattr(cli, "_run_ahc_case", fake_run_ahc_case)

    assert cli.main(["test", "--ahc", "--parallel", "2", "--no-copy"]) == 0
    assert max_active == 2


def test_test_ahc_can_trigger_submit_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "ahc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("from cplib.foo import bar\n", encoding="utf-8")
    input_dir = task_dir / "tools" / "in"
    input_dir.mkdir(parents=True)
    (input_dir / "0000.txt").write_text("seed0\n", encoding="utf-8")

    submitted: list[argparse.Namespace] = []
    tested_scripts: list[Path] = []

    def fake_command_expand(args: argparse.Namespace) -> int:
        Path(args.output).write_text("print('expanded')\n", encoding="utf-8")
        return 0

    def fake_run_ahc_batch_test(args: argparse.Namespace, *, task_dir: Path, script_path: Path) -> int:
        tested_scripts.append(script_path)
        return 0

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "command_expand", fake_command_expand)
    monkeypatch.setattr(cli, "_run_ahc_batch_test", fake_run_ahc_batch_test)
    monkeypatch.setattr(cli, "command_submit", lambda args: submitted.append(args) or 0)

    assert cli.main(["test", "--ahc", "--submit", "--submit-dry-run", "--no-copy"]) == 0

    out = capsys.readouterr().out
    assert "AHC batch completed without failures; invoking submit flow" in out
    assert tested_scripts == [task_dir / "submit.py"]
    assert submitted[0].script == "submit.py"
    assert submitted[0].dry_run is True


def test_test_ahc_conflicts_with_special_judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "ahc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")

    monkeypatch.chdir(task_dir)

    with pytest.raises(SystemExit, match="`ct test --ahc` cannot be used with --judge-command"):
        cli.main(["test", "--ahc", "--judge-command", "./spj.py"])


def test_ahc_run_can_show_custom_metrics_and_minimize_objective(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "ahc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text(
        "\n".join(
            [
                "import sys",
                "print('R')",
                "print('ct-ahc: temp=1.25 iter=7', file=sys.stderr)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    input_dir = task_dir / "tools" / "in"
    input_dir.mkdir(parents=True)
    (input_dir / "0000.txt").write_text("seed0\n", encoding="utf-8")
    (input_dir / "0001.txt").write_text("seed1\n", encoding="utf-8")

    visualizer_path = task_dir / "fake-vis.py"
    visualizer_path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env python3",
                "from pathlib import Path",
                "import sys",
                "",
                "scores = {'0000': 10, '0001': 2}",
                "stem = Path(sys.argv[1]).stem",
                "Path('vis.html').write_text('<html></html>\\n', encoding='utf-8')",
                "print(f\"Score = {scores[stem]}\")",
                "",
            ]
        ),
        encoding="utf-8",
    )
    visualizer_path.chmod(0o755)

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "_resolve_ahc_visualizer_binary", lambda tools_dir: visualizer_path)

    assert (
        cli.main(
            [
                "ahc",
                "run",
                "--objective",
                "minimize",
                "--columns",
                "case,score,elapsed,temp,iter",
                "--web-visualizer-url",
                "https://example.com/vis",
                "--no-copy",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "AHC results:" in out
    assert "temp" in out
    assert "iter" in out
    assert "objective: minimize" in out
    assert "best: 0001 (2)" in out
    latest = json.loads((task_dir / ".ct-ahc" / "latest.json").read_text(encoding="utf-8"))
    summary = json.loads(Path(latest["summary"]).read_text(encoding="utf-8"))
    assert summary["objective"] == "minimize"
    assert summary["web_visualizer_url"] == "https://example.com/vis"
    assert summary["cases"][0]["metrics"] == {"temp": "1.25", "iter": "7"}
    assert Path(summary["web_visualizer_outputs_dir"]).joinpath("0000.txt").is_file()


def test_ahc_run_can_open_web_visualizer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "ahc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('R')\n", encoding="utf-8")
    input_dir = task_dir / "tools" / "in"
    input_dir.mkdir(parents=True)
    (input_dir / "0000.txt").write_text("seed0\n", encoding="utf-8")

    visualizer_path = task_dir / "fake-vis.py"
    visualizer_path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env python3",
                "from pathlib import Path",
                "import sys",
                "",
                "Path('vis.html').write_text('<html></html>\\n', encoding='utf-8')",
                "print('Score = 1')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    visualizer_path.chmod(0o755)

    opened: list[tuple[str, int]] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "_resolve_ahc_visualizer_binary", lambda tools_dir: visualizer_path)
    monkeypatch.setattr(cli.webbrowser, "open", lambda url, new=0: opened.append((url, new)) or True)

    assert (
        cli.main(
            [
                "ahc",
                "run",
                "--web-visualizer-url",
                "https://example.com/vis",
                "--open-web-visualizer",
                "--no-copy",
            ]
        )
        == 0
    )

    assert opened == [("https://example.com/vis", 2)]


def test_auth_check_delegates_to_oj_login_check(monkeypatch: pytest.MonkeyPatch) -> None:
    executed: list[list[str]] = []
    monkeypatch.setattr(cli, "run_passthrough", lambda cmd, cwd=None: executed.append(cmd) or 0)

    assert cli.main(["auth", "check"]) == 0
    assert executed == [[sys.executable, "-m", "onlinejudge_command.main", "login", "https://atcoder.jp/", "--check"]]


def test_auth_login_prefers_browser_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    executed: list[list[str]] = []
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: executed.append(cmd))

    assert cli.main(["auth", "login"]) == 0
    assert executed == [[sys.executable, "-m", "onlinejudge_command.main", "login", "https://atcoder.jp/", "--use-browser", "always"]]


def test_auth_import_cookie_requires_aclogin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)

    with pytest.raises(SystemExit, match="aclogin is not installed"):
        cli.main(["auth", "import-cookie"])


def test_auth_import_cookie_uses_default_oj_cookie_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executed: list[list[str]] = []
    cookie_path = tmp_path / "cookie.jar"

    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/aclogin")
    monkeypatch.setattr(cli, "get_default_oj_cookie_path", lambda: cookie_path)
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: executed.append(cmd))

    assert cli.main(["auth", "import-cookie"]) == 0
    assert executed == [["/usr/bin/aclogin", "--tools", "oj", "--oj-cookie-path", str(cookie_path)]]


def test_submit_uses_workspace_submit_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[submit]",
                "python_interpreter = \"pypy\"",
                "python_version = \"auto\"",
                "wait = 1.5",
                "open = true",
                "yes = false",
                "guess = true",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(task_dir)

    assert cli.main(["submit", "--dry-run"]) == 0

    out = capsys.readouterr().out
    assert "--guess-python-interpreter pypy" in out
    assert "--guess-python-version auto" in out
    assert "--wait 1.5" in out
    assert "--open" in out
    assert "--yes" not in out
    assert "--guess" in out


def test_submit_cli_flags_override_workspace_submit_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "abc999")
    task_dir = contest_dir / "A"
    task_dir.mkdir()
    (task_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[submit]",
                "python_interpreter = \"cpython\"",
                "open = true",
                "guess = false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(task_dir)

    assert cli.main(["submit", "--dry-run", "--python-interpreter", "pypy", "--no-open", "--guess"]) == 0

    out = capsys.readouterr().out
    assert "--guess-python-interpreter pypy" in out
    assert "--no-open" in out
    assert "--open" not in out
    assert "--guess" in out
    assert "--no-guess" not in out


def test_ai_solve_requires_allow_ai_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)

    with pytest.raises(SystemExit, match="requires --allow-ai"):
        cli.main(["ai", "solve"])


def test_ai_solve_all_can_run_batch_from_contest_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    for label in ["A", "B"]:
        task_dir = contest_dir / label
        task_dir.mkdir(parents=True)
        (task_dir / "problem.en.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text("[ai]\ndefault_provider = \"openai\"\n", encoding="utf-8")
    write_json(
        contest_dir / "contest.cp.json",
        {
            "contest": {"id": "awc001", "source": "contest-tools", **PAST},
            "tasks": [
                {"label": "A", "directory": {"path": "A", "testdir": "test", "submit": "main.py"}},
                {"label": "B", "directory": {"path": "B", "testdir": "test", "submit": "main.py"}},
            ],
        },
    )

    tested: list[argparse.Namespace] = []
    monkeypatch.chdir(contest_dir)
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="print('ok')\n"))
    monkeypatch.setattr(cli, "command_test", lambda args: tested.append(args) or 0)

    assert (
        cli.main(
            [
                "ai",
                "solve",
                "--all",
                "--practice", "--allow-ai",
                "--test",
                "--confirm-execute",
                "ALLOW-AI-CODEGEN",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "=== AI Batch Start: A (generate/test) ===" in out
    assert "=== AI Batch Start: B (generate/test) ===" in out
    assert "AI batch summary for awc001:" in out
    assert [Path(args.script).parent.name for args in tested] == ["A", "B"]


def test_ai_solve_all_can_run_in_parallel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    active = 0
    max_active = 0
    lock = threading.Lock()
    for label in ["A", "B"]:
        task_dir = contest_dir / label
        task_dir.mkdir(parents=True)
        (task_dir / "problem.en.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text("[ai]\ndefault_provider = \"openai\"\n", encoding="utf-8")
    write_json(
        contest_dir / "contest.cp.json",
        {
            "contest": {"id": "awc001", "source": "contest-tools", **PAST},
            "tasks": [
                {"label": "A", "directory": {"path": "A", "testdir": "test", "submit": "main.py"}},
                {"label": "B", "directory": {"path": "B", "testdir": "test", "submit": "main.py"}},
            ],
        },
    )

    monkeypatch.chdir(contest_dir)

    def fake_generate_solution(provider, model, prompt, config):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return ai.AIResponse(text="print('ok')\n")

    monkeypatch.setattr(cli, "generate_solution", fake_generate_solution)

    assert (
        cli.main(
            [
                "ai",
                "solve",
                "--all",
                "--practice", "--allow-ai",
                "--parallel",
                "2",
                "--confirm-execute",
                "ALLOW-AI-CODEGEN",
            ]
        )
        == 0
    )

    assert max_active == 2


def test_ai_solve_all_submit_requires_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    monkeypatch.chdir(contest_dir)

    with pytest.raises(SystemExit, match="`ct ai solve --all --submit` also requires --test"):
        cli.main(["ai", "solve", "--all", "--practice", "--allow-ai", "--submit", "--confirm-execute", "ALLOW-AI-CODEGEN"])


def test_ai_solve_generates_output_after_explicit_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[ai]",
                "default_provider = \"openai\"",
                "",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr("builtins.input", lambda prompt: "ALLOW-AI-CODEGEN")
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="print('ok')\n"))

    assert cli.main(["ai", "solve", "--practice", "--allow-ai"]) == 0

    out = capsys.readouterr().out
    assert "Generated AI solution:" in out
    generated = (task_dir / "ai.main.py").read_text(encoding="utf-8")
    assert "# AI provider: openai\n" in generated
    assert "# AI model: gpt-5.4-mini\n" in generated
    assert "# Contest: awc001\n" in generated
    assert "# Task: A\n" in generated
    assert generated.rstrip().endswith("print('ok')")


def test_ai_solve_rejects_generated_code_that_fails_safety_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="import subprocess\nprint('ng')\n"))

    with pytest.raises(SystemExit, match="generated code failed safety checks"):
        cli.main(
            [
                "ai",
                "solve",
                "--practice", "--allow-ai",
                "--confirm-execute",
                "ALLOW-AI-CODEGEN",
            ]
        )


def test_ai_solve_retries_after_safety_check_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[ai]",
                "max_attempts = 2",
                "",
            ]
        ),
        encoding="utf-8",
    )

    prompts: list[str] = []
    generated = iter(["import os\nprint('x')\n", "print('ok')\n"])

    def fake_generate_solution(provider, model, prompt, config):
        prompts.append(prompt)
        return ai.AIResponse(text=next(generated))

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", fake_generate_solution)
    monkeypatch.setattr(cli, "command_test", lambda args: 0)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert len(prompts) == 2
    assert "banned import: os" in prompts[1]
    assert "import os" in prompts[1]


def test_ai_solve_retries_after_generation_timeout_with_partial_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[ai]",
                "max_attempts = 2",
                "",
            ]
        ),
        encoding="utf-8",
    )

    prompts: list[str] = []
    generated = iter(
        [
            ai.AIResponse(text="def main():\n    # partial", timed_out=True),
            ai.AIResponse(text="print('ok')\n"),
        ]
    )

    def fake_generate_solution(provider, model, prompt, config):
        prompts.append(prompt)
        return next(generated)

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", fake_generate_solution)
    monkeypatch.setattr(cli, "command_test", lambda args: 0)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert len(prompts) == 2
    assert "timed out before completion" in prompts[1]
    assert "# partial" in prompts[1]


def test_ai_solve_can_test_and_submit_when_policy_allows_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    write_json(
        contest_dir / "contest.cp.json",
        {
            "contest": {"id": "awc001", "source": "contest-tools", **PAST},
            "ai_policy": {"submission": "allowed", "notes": "checked manually"},
            "tasks": [
                {
                    "label": "A",
                    "url": "https://atcoder.jp/contests/awc001/tasks/awc001_a",
                    "directory": {"path": "A", "testdir": "test", "submit": "main.py"},
                }
            ],
        },
    )

    tested: list[argparse.Namespace] = []
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="print('ok')\n"))
    monkeypatch.setattr(cli, "command_test", lambda args: tested.append(args) or 0)
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: pytest.fail("dry run must not submit"))

    assert (
        cli.main(
            [
                "ai",
                "solve",
                "--practice", "--allow-ai",
                "--confirm-execute",
                "ALLOW-AI-CODEGEN",
                "--test",
                "--submit",
                "--allow-ai-submit",
                "--confirm-submit",
                "SUBMIT-AI-TO-ATCODER",
                "--submit-dry-run",
            ]
        )
        == 0
    )

    out = capsys.readouterr().out
    assert "Generated AI solution:" in out
    assert tested[0].script == str(task_dir / "ai.main.py")
    assert f"Resolved submit file: {task_dir / 'ai.main.py'}" in out
    assert "Dry run command:" in out


def test_ai_solve_blocks_submit_without_allowed_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    write_json(
        contest_dir / "contest.cp.json",
        {
            "contest": {"id": "awc001", "source": "contest-tools", **PAST},
            "tasks": [
                {
                    "label": "A",
                    "url": "https://atcoder.jp/contests/awc001/tasks/awc001_a",
                    "directory": {"path": "A", "testdir": "test", "submit": "main.py"},
                }
            ],
        },
    )

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="print('ok')\n"))
    monkeypatch.setattr(cli, "command_test", lambda args: 0)

    with pytest.raises(SystemExit, match="ai_policy.submission = \"allowed\""):
        cli.main(
            [
                "ai",
                "solve",
                "--practice", "--allow-ai",
                "--confirm-execute",
                "ALLOW-AI-CODEGEN",
                "--submit",
                "--allow-ai-submit",
                "--confirm-submit",
                "SUBMIT-AI-TO-ATCODER",
            ]
        )


def test_ai_solve_retries_after_sample_test_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[ai]",
                "max_attempts = 2",
                "",
            ]
        ),
        encoding="utf-8",
    )

    prompts: list[str] = []
    generated = iter(["print('wrong')\n", "NO", "print('ok')\n"])
    test_calls = {"count": 0}

    def fake_generate_solution(provider, model, prompt, config, **kwargs):
        prompts.append(prompt)
        return ai.AIResponse(text=next(generated))

    def fake_command_test(args: argparse.Namespace) -> int:
        test_calls["count"] += 1
        if test_calls["count"] == 1:
            raise subprocess.CalledProcessError(1, ["oj", "t"], output="WA on sample 1")
        return 0

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", fake_generate_solution)
    monkeypatch.setattr(cli, "command_test", fake_command_test)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert test_calls["count"] == 2
    assert len(prompts) == 3
    assert "WA on sample 1" in prompts[1]
    assert "WA on sample 1" in prompts[2]
    assert "print('wrong')" in prompts[2]


def test_ai_solve_uses_float_directive_for_auto_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")

    tested: list[argparse.Namespace] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(
        cli,
        "generate_solution",
        lambda provider, model, prompt, config: ai.AIResponse(
            text="\n".join(["# ct-ai-test:", "# mode: float", "# error: 1e-6", "print('ok')", ""])
        ),
    )
    monkeypatch.setattr(cli, "command_test", lambda args: tested.append(args) or 0)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert tested[0].error == "1e-6"
    generated = (task_dir / "ai.main.py").read_text(encoding="utf-8")
    assert "#--------------------------------------------\n# ct-ai-test:\n# mode: float\n# error: 1e-6\n" in generated


def test_ai_solve_test_path_populates_test_namespace_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")

    executed: list[tuple[list[str], Path | None]] = []

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config: ai.AIResponse(text="print('ok')\n"))
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd=None: executed.append((cmd, cwd)) or "")
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda path: None)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert len(executed) == 1
    assert executed[0][1] == task_dir
    assert "onlinejudge_command.main" in executed[0][0]


def test_ai_solve_generates_special_judge_when_directive_requests_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")

    tested: list[argparse.Namespace] = []
    (task_dir / "test").mkdir()
    (task_dir / "test/sample-1.in").write_text("1\n")
    (task_dir / "test/sample-1.out").write_text("ok\n")
    prompts: list[str] = []
    responses = iter(
        [
            ai.AIResponse(text="\n".join(["# ct-ai-test:", "# mode: special_judge", "print('ok')", ""])),
            ai.AIResponse(text="import sys\nraise SystemExit(open(sys.argv[2]).read().strip() != 'ok')\n"),
        ]
    )

    def fake_generate_solution(provider, model, prompt, config, **kwargs):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", fake_generate_solution)
    monkeypatch.setattr(cli, "command_test", lambda args: tested.append(args) or 0)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert len(prompts) == 2
    assert tested[0].judge_command.endswith(" spj.py")
    assert (task_dir / "spj.py").is_file()


def test_ai_solve_generates_interactive_judge_when_directive_requests_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")

    tested: list[argparse.Namespace] = []
    responses = iter(
        [
            ai.AIResponse(text="\n".join(["# ct-ai-test:", "# mode: interactive", "print('ok')", ""])),
            ai.AIResponse(text="""class InteractiveJudge:
    init_input = '10\\n'
    finished = accepted = False
    def next_input(self, line):
        self.finished = True
        self.accepted = line.strip() == 'ok'
        return ''
"""),
        ]
    )

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", lambda provider, model, prompt, config, **kwargs: next(responses))
    monkeypatch.setattr(cli, "command_test", lambda args: tested.append(args) or 0)

    assert cli.main(["ai", "solve", "--practice", "--allow-ai", "--confirm-execute", "ALLOW-AI-CODEGEN", "--test"]) == 0

    assert tested[0].interactive and tested[0].judge == "interactive_judge.py"
    assert tested[0].interactive_judge is None
    assert (task_dir / "interactive_judge.py").is_file()


def test_ai_solve_retries_after_submission_verdict_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, contest_dir = build_workspace(tmp_path, "awc001")
    task_dir = contest_dir / "A"
    task_dir.mkdir(parents=True)
    (task_dir / "problem.ja.md").write_text("# problem\n", encoding="utf-8")
    (workspace / "contest-tools.toml").write_text(
        "\n".join(
            [
                "[ai]",
                "max_submission_attempts = 2",
                "",
            ]
        ),
        encoding="utf-8",
    )
    write_json(
        contest_dir / "contest.cp.json",
        {
            "contest": {"id": "awc001", "source": "contest-tools", **PAST},
            "ai_policy": {"submission": "allowed"},
            "tasks": [
                {
                    "label": "A",
                    "url": "https://atcoder.jp/contests/awc001/tasks/awc001_a",
                    "directory": {"path": "A", "testdir": "test", "submit": "main.py"},
                }
            ],
        },
    )

    prompts: list[str] = []
    generated = iter(["print('first')\n", "print('second')\n"])
    submit_calls = {"count": 0}
    status_responses = iter(
        [
            {
                "submission_url": "https://atcoder.jp/contests/awc001/submissions/1",
                "submission_id": "1",
                "status": "WA",
                "finished": True,
                "score": "0",
                "exec_time": "51 ms",
                "memory": "1024 KiB",
                "checked_at": "2026-03-23T12:00:00+09:00",
            },
            {
                "submission_url": "https://atcoder.jp/contests/awc001/submissions/2",
                "submission_id": "2",
                "status": "AC",
                "finished": True,
                "score": "100",
                "exec_time": "40 ms",
                "memory": "1024 KiB",
                "checked_at": "2026-03-23T12:00:10+09:00",
            },
        ]
    )

    def fake_generate_solution(provider, model, prompt, config):
        prompts.append(prompt)
        return ai.AIResponse(text=next(generated))

    def fake_command_test(args: argparse.Namespace) -> int:
        return 0

    def fake_oj(cmd, *, cwd):
        assert cmd[3] == "submit" and Path(cmd[-1]).name == "ai.main.py"
        assert cwd == task_dir
        submit_calls["count"] += 1
        return f"https://atcoder.jp/contests/awc001/submissions/{submit_calls['count']}"

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "generate_solution", fake_generate_solution)
    monkeypatch.setattr(cli, "command_test", fake_command_test)
    monkeypatch.setattr(cli, "run_checked_live", fake_oj)
    monkeypatch.setattr(cli, "fetch_submission_status", lambda url: next(status_responses))
    monkeypatch.setattr(cli.time, "sleep", lambda interval: None)

    assert (
        cli.main(
            [
                "ai",
                "solve",
                "--practice", "--allow-ai",
                "--confirm-execute",
                "ALLOW-AI-CODEGEN",
                "--test",
                "--submit",
                "--allow-ai-submit",
                "--confirm-submit",
                "SUBMIT-AI-TO-ATCODER",
                "--watch",
                "--retry-on-verdict",
            ]
        )
        == 0
    )

    assert submit_calls["count"] == 2
    assert len(prompts) == 2
    assert "Final verdict: WA" in prompts[1]
    assert submissions.load_latest_submission_state(task_dir)["submission_id"] == "2"
