from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

from contest_tools import cli
from contest_tools import main_versions


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def build_workspace(tmp_path: Path, contest_id: str = "abc999") -> tuple[Path, Path]:
    workspace = tmp_path / "workspace"
    contest_dir = workspace / "contests" / contest_id
    contest_dir.mkdir(parents=True)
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

    def fake_run_tester(**kwargs: object) -> None:
        received.update(kwargs)

    import cplib.tools.tester

    monkeypatch.setattr(cplib.tools.tester, "run_tester", fake_run_tester)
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
    assert launched == [(["/usr/bin/code", str(task_dir)], None)]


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
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: executed.append((cmd, cwd)))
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
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: None)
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

    def failing_run_checked(cmd: list[str], cwd: Path | None = None) -> None:
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(cli, "run_checked", failing_run_checked)
    monkeypatch.setattr(cli, "command_submit", lambda args: submitted.append(args) or 0)

    assert cli.main(["test", "--submit"]) == 1
    assert submitted == []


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
