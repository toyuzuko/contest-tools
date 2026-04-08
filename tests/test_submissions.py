from __future__ import annotations

import json
from pathlib import Path

from contest_tools import cli
from contest_tools import submissions


def build_workspace(tmp_path: Path, contest_id: str = "abc999") -> tuple[Path, Path, Path]:
    workspace = tmp_path / "workspace"
    task_dir = workspace / "contests" / contest_id / "A"
    task_dir.mkdir(parents=True)
    return workspace, task_dir.parent, task_dir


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
        submission_url="https://atcoder.jp/contests/abc441/submissions/72653342",
    )

    assert data["submission_id"] == "72653342"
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
