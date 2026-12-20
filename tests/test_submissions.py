from __future__ import annotations

import json
from pathlib import Path

import pytest

from contest_tools import ai, cli, submissions


def build_workspace(tmp_path: Path, contest_id: str = "abc999") -> tuple[Path, Path, Path]:
    workspace = tmp_path / "workspace"
    task_dir = workspace / "contests" / contest_id / "A"
    task_dir.mkdir(parents=True)
    return workspace, task_dir.parent, task_dir


@pytest.mark.parametrize("command", [["test"], ["test", "--ahc"], ["ahc", "run"]])
def test_auto_submit_propagates_wa(tmp_path, monkeypatch, command):
    _, _, task = build_workspace(tmp_path)
    (task / "main.py").write_text("print(1)")
    monkeypatch.chdir(task)
    url = "https://atcoder.jp/contests/abc999/submissions/123"
    monkeypatch.setattr(cli, "_run_ahc_batch_test", lambda *a, **kw: 0)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd: url if cmd[3] == "submit" else "")
    monkeypatch.setattr(cli, "fetch_submission_status", lambda url: {"submission_url": url, "status": "WA", "finished": True})
    assert cli.main([*command, "--submit", "--watch", "--no-copy"]) == 1
    assert submissions.load_latest_submission_state(task)["status"] == "WA"


@pytest.mark.parametrize("script", ["main.py", "solutions/alt.py"])
def test_ahc_explicit_task_controls_script_and_submission(tmp_path, monkeypatch, script):
    workspace, _, current = build_workspace(tmp_path, "ahc001")
    target = workspace / "contests/ahc002/A"
    for task in (current, target):
        (task / script).parent.mkdir(parents=True, exist_ok=True)
        (task / script).write_text("print(1)")
    monkeypatch.chdir(current)
    tested = []
    sent = []

    def batch(args, *, task_dir, script_path):
        tested.append((task_dir, script_path))
        return 0

    def submit(cmd, *, cwd):
        assert Path(cmd[-1]).read_bytes() == b"# Tool: https://github.com/toyuzuko/contest-tools\n" + (target / script).read_bytes()
        sent.append((cmd[-2], cwd / Path(cmd[-1]).name))
        return "https://atcoder.jp/contests/ahc002/submissions/12"

    monkeypatch.setattr(cli, "_run_ahc_batch_test", batch)
    monkeypatch.setattr(cli, "run_checked_live", submit)
    positional = [] if script == "main.py" else [script]
    assert cli.main(["ahc", "run", *positional, "--task-dir", "../../ahc002/A", "--submit", "--no-copy"]) == 0
    assert tested == [(target, target / script)]
    assert sent == [("https://atcoder.jp/contests/ahc002/tasks/ahc002_a", target / script)]
    assert submissions.latest_submission_state_path(target).exists()
    assert not submissions.latest_submission_state_path(current).exists()


@pytest.mark.parametrize("options", [[], ["--watch"], ["--retry-on-verdict"]])
def test_ai_submit_uses_current_submission_only(tmp_path, monkeypatch, options):
    workspace, contest, task = build_workspace(tmp_path)
    (contest / "contest.cp.json").write_text('{"contest":{"id":"abc999","start_time":"2020-01-01T00:00:00Z","end_time":"2020-01-01T01:00:00Z"},"ai_policy":{"submission":"allowed"}}')
    (task / "problem.en.md").write_text("Print 1")
    (workspace / "contest-tools.toml").write_text(
        '[ai]\ndefault_provider = "ollama"\ndefault_model = "ollama-model"\n'
        '[ai.omlx]\nmodel = "local-mlx"\n'
    )
    previous = {"submission_url": "https://atcoder.jp/contests/abc999/submissions/1", "status": "AC"}
    submissions.save_latest_submission_state(task, previous)
    current_url = "https://atcoder.jp/contests/abc999/submissions/2"
    calls = []

    def generate(url, *, headers, payload, timeout):
        assert url == "http://localhost:8000/v1/chat/completions"
        assert payload["model"] == "local-mlx"
        return {"choices": [{"message": {"content": "print(1)"}}]}

    def oj(cmd, *, cwd):
        calls.append(cmd[3])
        return current_url if not options and cmd[3] == "submit" else ""

    monkeypatch.chdir(task)
    monkeypatch.setattr(ai, "_http_post_json", generate)
    monkeypatch.setattr(cli, "run_checked_live", oj)
    monkeypatch.setattr(cli, "fetch_submission_status", lambda url: pytest.fail(f"unexpected poll: {url}"))
    args = [
        "ai", "solve", "--provider", "omlx", "--practice", "--allow-ai", "--confirm-execute", ai.EXECUTION_CONFIRMATION,
        "--test", "--submit", "--allow-ai-submit", "--confirm-submit", ai.SUBMISSION_CONFIRMATION, "--no-copy", *options,
    ]
    if options:
        with pytest.raises(SystemExit, match="Cannot watch this submission"):
            cli.main(args)
        assert submissions.load_latest_submission_state(task) == previous
    else:
        assert cli.main(args) == 0
        assert submissions.load_latest_submission_state(task)["submission_url"] == current_url
    assert calls == ["t", "submit"]


def test_submit_watch_missing_url_stops_without_polling_previous_state(tmp_path, monkeypatch):
    _, _, task = build_workspace(tmp_path)
    (task / "main.py").write_text("print(1)")
    previous = {"submission_url": "https://atcoder.jp/contests/abc999/submissions/1"}
    submissions.save_latest_submission_state(task, previous)
    monkeypatch.chdir(task)
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd: "submitted")
    monkeypatch.setattr(cli, "fetch_submission_status", lambda url: pytest.fail(f"unexpected poll: {url}"))
    with pytest.raises(SystemExit, match="Cannot watch this submission"):
        cli.main(["submit", "--watch"])
    assert submissions.load_latest_submission_state(task) == previous


def test_parse_submission_status_html_extracts_verdict_details() -> None:
    html = """
    <html><body>
      <table>
        <tr><th>得点</th><td class="text-center">100</td></tr>
        <tr><th>結果</th><td id="judge-status" class="text-center"><span>AC</span></td></tr>
        <tr><th>実行時間</th><td class="text-center">51 ms</td></tr>
        <tr><th>メモリ</th><td class="text-center">79972 KiB</td></tr>
      </table>
    </body></html>
    """

    data = submissions.parse_submission_status_html(
        html,
        submission_url="https://atcoder.jp/contests/abc999/submissions/42",
    )

    assert data["submission_id"] == "42"
    assert data["status"] == "AC"
    assert data["finished"] is True
    assert data["score"] == "100"
    assert data["exec_time"] == "51 ms"
    assert data["memory"] == "79972 KiB"


def test_submit_saves_latest_submission_state_from_output(tmp_path: Path, monkeypatch, capsys) -> None:
    _workspace, _contest_dir, task_dir = build_workspace(tmp_path)
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(
        cli,
        "run_checked_live",
        lambda cmd, cwd=None: "[INFO] success: result: https://atcoder.jp/contests/abc999/submissions/12345678\n",
    )

    assert cli.main(["submit"]) == 0

    out = capsys.readouterr().out
    assert "Saved latest submission state:" in out
    state = json.loads(submissions.latest_submission_state_path(task_dir).read_text(encoding="utf-8"))
    assert state["submission_url"] == "https://atcoder.jp/contests/abc999/submissions/12345678"
    assert state["submission_id"] == "12345678"
    assert state["submit_file"] == str(main_path)


def test_submit_can_watch_until_final_status(tmp_path: Path, monkeypatch, capsys) -> None:
    _workspace, _contest_dir, task_dir = build_workspace(tmp_path)
    main_path = task_dir / "main.py"
    main_path.write_text("print('ok')\n", encoding="utf-8")
    monkeypatch.chdir(task_dir)
    monkeypatch.setattr(
        cli,
        "run_checked_live",
        lambda cmd, cwd=None: "[INFO] success: result: https://atcoder.jp/contests/abc999/submissions/12345678\n",
    )
    monkeypatch.setattr(
        cli,
        "fetch_submission_status",
        lambda url: {
            "submission_url": url,
            "submission_id": "12345678",
            "status": "AC",
            "finished": True,
            "score": "100",
            "exec_time": "51 ms",
            "memory": "79972 KiB",
            "checked_at": "2026-03-21T12:00:02+09:00",
        },
    )

    assert cli.main(["submit", "--watch"]) == 0

    out = capsys.readouterr().out
    assert "Saved latest submission state:" in out
    assert "Status: AC" in out


def test_status_uses_latest_saved_submission_state(tmp_path: Path, monkeypatch, capsys) -> None:
    _workspace, _contest_dir, task_dir = build_workspace(tmp_path)
    monkeypatch.chdir(task_dir)
    submissions.save_latest_submission_state(
        task_dir,
        {
            "submission_url": "https://atcoder.jp/contests/abc999/submissions/12345678",
            "submission_id": "12345678",
        },
    )
    monkeypatch.setattr(
        cli,
        "fetch_submission_status",
        lambda url: {
            "submission_url": url,
            "submission_id": "12345678",
            "status": "WJ",
            "finished": False,
            "score": None,
            "exec_time": None,
            "memory": None,
            "checked_at": "2026-03-21T12:00:00+09:00",
        },
    )

    assert cli.main(["status"]) == 0

    out = capsys.readouterr().out
    assert "Status: WJ" in out
    state = submissions.load_latest_submission_state(task_dir)
    assert state["status"] == "WJ"


def test_watch_polls_until_final_status(tmp_path: Path, monkeypatch, capsys) -> None:
    _workspace, _contest_dir, task_dir = build_workspace(tmp_path)
    monkeypatch.chdir(task_dir)
    submissions.save_latest_submission_state(
        task_dir,
        {
            "submission_url": "https://atcoder.jp/contests/abc999/submissions/12345678",
            "submission_id": "12345678",
        },
    )

    responses = iter(
        [
            {
                "submission_url": "https://atcoder.jp/contests/abc999/submissions/12345678",
                "submission_id": "12345678",
                "status": "WJ",
                "finished": False,
                "score": None,
                "exec_time": None,
                "memory": None,
                "checked_at": "2026-03-21T12:00:00+09:00",
            },
            {
                "submission_url": "https://atcoder.jp/contests/abc999/submissions/12345678",
                "submission_id": "12345678",
                "status": "AC",
                "finished": True,
                "score": "100",
                "exec_time": "51 ms",
                "memory": "79972 KiB",
                "checked_at": "2026-03-21T12:00:02+09:00",
            },
        ]
    )
    sleeps: list[float] = []

    monkeypatch.setattr(cli, "fetch_submission_status", lambda url: next(responses))
    monkeypatch.setattr(cli.time, "sleep", lambda interval: sleeps.append(interval))

    assert cli.main(["watch", "--interval", "2"]) == 0

    out = capsys.readouterr().out
    assert "Status: WJ" in out
    assert "Status: AC" in out
    assert sleeps == [2.0]
