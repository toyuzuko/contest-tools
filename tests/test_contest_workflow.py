from __future__ import annotations

import json
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from contest_tools import ai, atcoder, cases, cli, records, safety
from contest_tools.workspace import write_json


def schedule(contest, *, active=False, policy=None):
    start = safety.now() - timedelta(hours=1 if active else 5)
    write_json(
        contest / "contest.cp.json",
        {
            "contest": {
                "id": contest.name,
                "start_time": start.isoformat(),
                "end_time": (start + timedelta(hours=2)).isoformat(),
            },
            "ai_policy": policy or {},
            "tasks": [{"label": name, "directory": {"path": name}} for name in ("A", "B")],
        },
    )


@pytest.fixture
def task(tmp_path, monkeypatch):
    contest = tmp_path / "contests/abc999"
    task = contest / "A"
    (task / "test").mkdir(parents=True)
    (contest / "B").mkdir()
    schedule(contest)
    (task / "main.py").write_text("print(input())\n")
    (task / "problem.ja.md").write_text("private")
    (task / "test/sample-1.in").write_text("1\n")
    (task / "test/sample-1.out").write_text("1\n")
    monkeypatch.chdir(task)
    monkeypatch.setattr(cli, "generate_solution", lambda **kw: pytest.fail("unexpected generation"))
    monkeypatch.setattr(ai, "_http_post_json", lambda *a, **kw: pytest.fail("unexpected request"))
    return task


SOLVE = ["ai", "solve", "--allow-ai", "--confirm-execute", ai.EXECUTION_CONFIRMATION]


@pytest.mark.parametrize("extra", [[], ["--all"], ["--ai-contest"], ["--practice"], ["--practice", "--all"]])
def test_live_abc_cannot_be_overridden(task, monkeypatch, extra):
    schedule(task.parent, active=True, policy={"execution": "allowed", "submission": "allowed", "notes": "checked"})
    monkeypatch.setattr(cli, "build_problem_prompt", lambda *a: pytest.fail("read statement"))
    with pytest.raises(SystemExit, match="AI OFF|past contest"):
        cli.main(SOLVE + extra)


def test_missing_dates_and_virtual_disable_practice(task, monkeypatch):
    (task.parent / "contest.cp.json").unlink()
    with pytest.raises(SystemExit, match="past contest"):
        cli.main(SOLVE + ["--practice"])
    schedule(task.parent)
    assert cli.main(["virtual", "--minutes", "60"]) == 0
    assert "virtual" in safety.remaining(task.parent)
    with pytest.raises(SystemExit, match="AI OFF"):
        cli.main(SOLVE + ["--practice"])
    assert cli.main(["virtual", "stop"]) == 0
    schedule(task.parent, policy={"execution": "forbidden"})
    with pytest.raises(SystemExit, match="forbidden"):
        cli.main(SOLVE + ["--practice"])


def test_individual_permission_and_reregistration(task, monkeypatch):
    contest = task.parent.parent / "ahc999"
    contest.mkdir()
    policy = {"submission": "allowed"}
    schedule(contest, active=True, policy=policy)
    with pytest.raises(SystemExit, match="verify rules"):
        safety.require_ai(contest, "ai-contest")
    policy.update(execution="allowed", notes="checked official division rules")
    schedule(contest, active=True, policy=policy)
    with pytest.raises(SystemExit, match="With AI"):
        safety.require_ai(contest, "ai-contest")
    policy.update(long_ahc_with_ai_registered=True)
    schedule(contest, active=True, policy=policy)
    safety.require_ai(contest, "ai-contest")
    with pytest.raises(SystemExit, match="AI OFF"):
        safety.require_ai(contest, "contest")


def test_retry_rechecks_policy_before_second_request(task, monkeypatch):
    calls = []

    def provider(**kwargs):
        calls.append(kwargs)
        schedule(task.parent, active=True)
        return ai.AIResponse(text="invalid", timed_out=True)

    (task.parents[2] / "contest-tools.toml").write_text("[ai]\nmax_attempts=2\n")
    monkeypatch.setattr(cli, "generate_solution", provider)
    with pytest.raises(SystemExit, match="past contest"):
        cli.main(SOLVE + ["--practice"])
    assert len(calls) == 1


@pytest.mark.parametrize(
    "cmd", [["submit"], ["test", "--submit"], ["test", "--ahc", "--submit"], ["ahc", "run", "--submit"]]
)
def test_ai_artifacts_never_use_ordinary_submit(task, monkeypatch, cmd):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: pytest.fail("ran oj"))
    for filename, source in (("ai.main.py", b"print(1)"), ("main.py", safety.MARKER + b"\nprint(2)")):
        (task / filename).write_bytes(source)
        with pytest.raises(SystemExit, match="AI submission blocked"):
            cli.main([*cmd, filename, "--practice"])


def test_ai_provenance_survives_expansion_and_copy(task, monkeypatch):
    (task / "ai.main.py").write_text("import cplib\n")
    monkeypatch.setattr(cli, "locate_cplib_expander", lambda *a: Path("/example"))
    monkeypatch.setattr(cli, "run_checked", lambda cmd, **kw: Path(cmd[-1]).write_text("print(2)\n"))
    assert cli.main(["expand", "ai.main.py", "--strip-comments", "--no-copy"]) == 0
    assert safety.MARKER in (task / "submit.py").read_bytes()
    (task / "alt.py").write_text("print(7)")
    safety.remember_generated(task, task / "alt.py")
    (task / "alt.py").rename(task / "other.py")
    with pytest.raises(SystemExit, match="AI submission"):
        cli.main(["submit", "other.py"])


def test_schedule_refresh_preserves_legacy(task, monkeypatch):
    legacy = task.parent / "contest.acc.json"
    (task.parent / "contest.cp.json").rename(legacy)
    previous = legacy.read_bytes()
    html = """<small class="contest-duration">
    <time>2023-01-01 21:00:00+0900</time> - <time>2023-01-01 22:40:00+0900</time></small>
    <a href="/contests/abc999/tasks/abc999_a">A</a>
    <a href="/contests/abc999/tasks/abc999_a">Problem</a>"""
    monkeypatch.setattr(atcoder, "_fetch_text", lambda *a, **kw: html)
    assert cli.main(["info", "--refresh"]) == 0
    assert legacy.read_bytes() == previous
    start, end = safety.window(task.parent)
    assert end - start == timedelta(minutes=100)
    assert len(json.loads((task.parent / "contest.cp.json").read_text())["tasks"]) == 2


def test_shell_shortcuts_reset_mode_and_profile(task, monkeypatch, capsys):
    other = task.parent.parent / "abc888"
    (other / "A").mkdir(parents=True)
    (other / "A/main.py").touch()
    schedule(other)
    launches = []
    calls = []
    commands = iter(["a", "tn", "i", "ls", "t --submit", "use abc888", "a", " ".join(SOLVE), "board", "q"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(commands))
    monkeypatch.setattr(cli, "run_optional_launcher", lambda cmd, **kw: launches.append(cmd))
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, **kw: calls.append(cmd[3]) or "")
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda *a: None)
    assert cli.main(["shell", "--practice", "--code"]) == 0
    assert calls == ["t"]
    assert launches[0] == ["code", str(task / "main.py")]
    assert launches[1][1:3] == ["--profile", "AtCoder Contest"]
    assert "github.copilot-chat" in launches[1]
    output = capsys.readouterr()
    assert "AI OFF" in output.err and "Solved" in output.out
    assert Path.cwd() == task


def test_check_and_history(task, monkeypatch, capsys):
    urls = iter([f"https://atcoder.jp/contests/abc999/submissions/{i}" for i in (11, 12)])
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, **kw: next(urls) if cmd[3] == "submit" else "")
    assert cli.main(["test", "--no-copy"]) == 0
    assert cli.main(["check"]) == 0
    with pytest.raises(SystemExit, match="URL mismatch"):
        cli.main(["submit", "--url", "https://atcoder.jp/contests/abc999/tasks/abc999_b"])
    original = (task / "main.py").read_text()
    assert cli.main(["submit"]) == 0
    with pytest.raises(SystemExit, match="duplicate"):
        cli.main(["submit"])
    (task / "main.py").write_text("print(3)\n")
    with pytest.raises(SystemExit, match="changed"):
        cli.main(["submit"])
    monkeypatch.setattr(
        cli,
        "fetch_submission_status",
        lambda url: {"submission_url": url, "status": "AC", "finished": True, "exec_time": "12 ms"},
    )
    assert cli.main(["test", "--no-copy", "--submit", "--watch"]) == 0
    assert cli.main(["history"]) == 0
    assert cli.main(["history", "diff", "1", "2"]) == 0
    assert cli.main(["board"]) == 0
    assert cli.main(["stats"]) == 0
    assert cli.main(["review"]) == 0
    assert cli.main(["pick"]) == 0
    out = capsys.readouterr().out
    for fragment in ("12 ms", "+print(3)", "Solved 1/2", "abc999/B", "50.0%", "Attempts 2"):
        assert fragment in out
    assert cli.main(["history", "restore", "1"]) == 0
    assert (task / "main.py").read_text() == original
    assert len(cli.load_archive_index(task)) == 1


def test_watch_survives_failure_and_never_submits(task, monkeypatch):
    with pytest.raises(SystemExit, match="--on-save"):
        cli.main(["test", "--on-save", "--submit"])
    calls = []

    def execute(cmd, **kwargs):
        calls.append(cmd[3])
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, cmd)
        return ""

    def tick(_):
        if len(calls) == 1:
            (task / "main.py").write_text("print(12)\n")
        else:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_checked_live", execute)
    monkeypatch.setattr(cases.time, "sleep", tick)
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda *a: pytest.fail("copied"))
    assert cli.main(["test", "--no-expand", "--on-save"]) == 0
    assert calls == ["t", "t"]


def test_custom_cases_with_real_oj(task, monkeypatch):
    answers = iter(["2", ".", "3", "."])
    monkeypatch.setattr("builtins.input", lambda: next(answers))
    assert cli.main(["case", "add"]) == 0
    assert cli.main(["case", "list"]) == 0
    assert cli.main(["test", "--no-copy", "--samples-only"]) == 0
    assert cli.main(["test", "--no-copy", "--custom-only"]) != 0
    assert cli.main(["case", "run", "1"]) != 0
    (task / "test/custom-001.out").write_text("2\n")
    assert cli.main(["case", "run", "1"]) == 0
    assert cli.main(["case", "delete", "1"]) == 0
    assert not list((task / "test").glob("custom-*"))
    assert (task / "test/sample-1.in").exists()


def test_failure_replay_shrink_promote(task):
    assert cli.main(["random", "init"]) == 0
    (task / "main.py").write_text("print(0)\n")
    generator = task / "generator.py"
    generator.write_text("def generate_testcase(): return '123\\n'\n")
    assert cli.main(["random", "test", "--cases", "1", "--seed", "123"]) == 1
    folder = task / ".ct-local/failures/001"
    assert safety.read_state(folder / "info.json")["seed"] == 123
    assert cli.main(["random", "replay", "1"]) == 1
    with pytest.raises(SystemExit, match="is_valid_input"):
        cli.main(["random", "shrink", "1"])
    generator.write_text("def is_valid_input(data): return data.strip().isdigit() and int(data)>0\n")
    assert cli.main(["random", "shrink", "1"]) == 0
    assert (folder / "input.txt").read_text() == "123\n"
    assert cli.main(["random", "promote", "1"]) == 0
    assert (task / "test/custom-001.in").read_text() == "1\n"
    (task / "main.py").write_text("print(input())\n")
    assert cli.main(["random", "replay", "1"]) == 0


def test_practice_helpers(task, capsys):
    assert cli.main(["tag", "dp", "graph"]) == 0
    assert cli.main(["note", "review", "this"]) == 0
    assert cli.main(["retry"]) == 0
    assert cli.main(["diff"]) == 0
    assert "review this" in (task / "notes.md").read_text()
    assert "-print(input())" in capsys.readouterr().out
    schedule(task.parent, active=True)
    with pytest.raises(SystemExit, match="past contest"):
        cli.main(["review"])


def test_bench_local(task, capsys):
    (task / "alt.py").write_text("pass\n")
    assert cli.main(["bench", "main.py", "alt.py", "--repeat", "1"]) == 0
    output = capsys.readouterr().out
    assert "main.py: median" in output and "alt.py: median" in output and "peak RSS" in output


def test_guard_new_before_fetch(task, monkeypatch):
    monkeypatch.setattr(cli, "fetch_contest_metadata", lambda *a: pytest.fail("fetched before guard"))
    with pytest.raises(SystemExit, match="AI OFF"):
        cli.main(["new", "abc777", "--ai-solve-all", "--allow-ai"])


def test_sample_change_and_failed_sample_are_not_hidden_by_custom_test(task, monkeypatch):
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, **kw: "")
    assert cli.main(["test", "--no-copy"]) == 0
    (task / "test/sample-1.in").write_text("new")
    with pytest.raises(SystemExit, match="samples changed"):
        cli.main(["check"])
    cases.add(task, "123", "123")
    assert cli.main(["test", "--custom-only", "--no-copy"]) == 0
    with pytest.raises(SystemExit, match="only custom"):
        cli.main(["check"])


def test_submit_freezes_checked_file_before_oj(task, monkeypatch):
    source = task / "main.py"
    before = source.read_bytes()
    submitted = b"# Tool: https://github.com/toyuzuko/contest-tools\n" + before

    def submit(cmd, *, cwd):
        source.write_text("print('modified')\n")
        assert Path(cmd[-1]).read_bytes() == submitted
        return "https://atcoder.jp/contests/abc999/submissions/99"

    monkeypatch.setattr(cli, "run_checked_live", submit)
    assert cli.main(["submit"]) == 0
    assert (task / ".ct-local/history/000001/submitted.py").read_bytes() == submitted
    assert (task / ".ct-local/history/000001/original.py").read_bytes() == before


@pytest.mark.parametrize(
    "prefix",
    [b"", b"#!/usr/bin/env python3\n", b"\xef\xbb\xbf# coding: utf-8\n", b"# license\r\n# coding: utf-8\r\n"],
)
def test_tool_header_preserves_python_preamble(prefix):
    body = b"from __future__ import annotations\nprint(1)\n"
    data = records.submission_bytes(prefix + body)
    newline = b"\r\n" if prefix.endswith(b"\r\n") else b"\n"
    assert data == prefix + b"# Tool: https://github.com/toyuzuko/contest-tools" + newline + body
    assert records.submission_bytes(data) == data
    compile(data, "submit.py", "exec")


def test_no_expand_copy_and_submit_share_header(task, monkeypatch, capsys):
    source = (task / "main.py").read_bytes()
    expected = b"# Tool: https://github.com/toyuzuko/contest-tools\n" + source
    copied, sent = [], []

    def run(cmd, *, cwd):
        if cmd[3] == "submit":
            sent.append(Path(cmd[-1]).read_bytes())
            return "https://atcoder.jp/contests/abc999/submissions/123"
        return ""

    def copy(cmd, *, input, check):
        copied.append(input)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli, "run_checked_live", run)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "pbcopy")
    monkeypatch.setattr(cli.subprocess, "run", copy)
    assert cli.main(["test", "--no-expand", "--submit"]) == 0
    assert copied == sent == [expected]
    assert safety.digest(expected) in capsys.readouterr().out
    assert (task / "main.py").read_bytes() == source
    assert not (task / "submit.py").exists()
    assert cli.main(["expand", "--no-copy"]) == 0
    assert (task / "submit.py").read_bytes() == expected


def test_expanded_tool_and_library_credits_survive_comment_stripping(task, monkeypatch):
    (task / "main.py").write_text("import cplib\n")
    monkeypatch.setattr(cli, "locate_cplib_expander", lambda _: Path("expander.sh"))

    def expand(cmd, *, cwd):
        assert "--strip-comments" in cmd
        Path(cmd[-1]).write_text("#!/usr/bin/env python3\n# https://github.com/toyuzuko/cplib\nprint(1)\n")

    monkeypatch.setattr(cli, "run_checked", expand)
    assert cli.main(["expand", "--strip-comments", "--no-copy"]) == 0
    data = (task / "submit.py").read_bytes()
    assert data.startswith(
        b"#!/usr/bin/env python3\n# Tool: https://github.com/toyuzuko/contest-tools\n"
        b"# https://github.com/toyuzuko/cplib\n"
    )
    assert records.submission_bytes(data) == data


def test_stripping_generated_header_does_not_unlock_submission(task):
    source = task / "main.py"
    source.write_bytes(safety.MARKER + b"\n# AI provider: x\n\nprint('generated')\n")
    safety.remember_generated(task, source)
    source.write_text("print('generated')\n")
    with pytest.raises(SystemExit, match="AI submission blocked"):
        cli.main(["check"])


def test_open_from_config_in_contest_and_practice(task, monkeypatch):
    (task.parents[2] / "contest-tools.toml").write_text(
        '[open]\ndefault_layout="vscode"\n[open.layouts.vscode]\ncommand=["code", "{target}"]\n'
    )
    commands = []
    monkeypatch.setattr(cli, "run_checked", lambda cmd, **kw: commands.append(cmd))
    assert cli.main(["open"]) == 0
    assert cli.main(["open", "--practice"]) == 0
    assert commands[0][1:3] == ["--profile", "AtCoder Contest"]
    assert "openai.chatgpt" in commands[0] and "continue.continue" in commands[0]
    assert commands[1] == ["code", str(task)]
