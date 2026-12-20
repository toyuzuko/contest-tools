from __future__ import annotations

import json
import subprocess
import sys

import pytest

from contest_tools import ai, cli, judge_runner, judging, safety
from contest_tools.workspace import write_json

RUN = cli.run_checked_live
ALLOW = ["--practice", "--allow-ai", "--confirm-execute", ai.EXECUTION_CONFIRMATION]
SOLVE = ["ai", "solve", "--test", "--no-copy", *ALLOW]
JUDGE = ["ai", "judge", *ALLOW]
SOLUTION = "print(''.join(sorted(set(input()))))\n"
CHECKER = """import sys
from pathlib import Path
s = Path(sys.argv[1]).read_text().strip()
t = Path(sys.argv[2]).read_text().strip()
sys.exit(0 if sorted(t) == sorted(set(s)) else 1)
"""


@pytest.fixture
def task(tmp_path, monkeypatch):
    task = tmp_path / "contests/abc488/B"
    (task / "test").mkdir(parents=True)
    write_json(
        task.parent / "contest.cp.json",
        {
            "contest": {
                "id": "abc488",
                "start_time": "2021-01-01T00:00:00Z",
                "end_time": "2021-01-01T01:40:00Z",
            },
            "ai_policy": {"submission": "forbidden"},
        },
    )
    (task / "problem.en.md").write_text(
        "Output each distinct letter once. Any of them will be accepted.\n"
        "### Sample Output 1\n\n```\nbac\n```\nBesides the sample output, printing `abc` or `cba` will also be accepted."
    )
    (task / "test/sample-1.in").write_text("baac\n")
    (task / "test/sample-1.out").write_text("bac\n")
    (task / "main.py").write_text(SOLUTION)
    monkeypatch.chdir(task)
    monkeypatch.setattr(cli, "generate_solution", lambda **kw: pytest.fail("unexpected provider request"))
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: pytest.fail("unexpected oj command"))
    return task


def provider(monkeypatch, *replies):
    requests = []
    responses = iter(replies)

    def generate(**kwargs):
        requests.append(kwargs)
        response = next(responses)
        return ai.AIResponse(text=response) if isinstance(response, str) else response

    monkeypatch.setattr(cli, "generate_solution", generate)
    return requests


def fail(cmd, *, cwd):
    raise subprocess.CalledProcessError(1, cmd, output="[FAILURE] WA\noutput:\nabc\nexpected:\nbac")


def last(task):
    return json.loads((task / ".ct-local/test.json").read_text())


@pytest.mark.parametrize("extra", [[], ["--all"]])
def test_wa_then_special_judge_real_oj(task, monkeypatch, extra):
    # Use the installed oj CLI with its network update check disabled in this subprocess only.
    calls = []

    def offline(cmd, *, cwd):
        assert cmd[3] == "t"
        calls.append((cwd / "ai.main.py").read_bytes())
        entry = "import onlinejudge_command.main as oj; oj.update_checking.run = lambda: True; oj.main()"
        return RUN([sys.executable, "-c", entry, *cmd[3:]], cwd=cwd)

    monkeypatch.setattr(cli, "run_checked_live", offline)
    requests = provider(monkeypatch, SOLUTION, "YES", CHECKER)
    assert cli.main([*SOLVE, *extra]) == 0
    assert len(calls) == 2 and calls[0] == calls[1]
    assert [r.get("system") for r in requests] == [None, ai.DIAGNOSIS_SYSTEM, ai.JUDGE_SYSTEM]
    assert "WA" in requests[1]["prompt"]
    assert SOLUTION not in requests[2]["prompt"]
    assert last(task)["passed"] and last(task)["judge"] == "special_judge"
    assert (task / "main.py").read_text() == SOLUTION


def test_standalone_shell_and_reuse(task, monkeypatch):
    (task / "ai.main.py").write_text("print('saved solution')")
    answers = iter(["ai use omlx example", "ai judge --allow-ai", ai.EXECUTION_CONFIRMATION, "q"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    calls = provider(monkeypatch, CHECKER)
    assert cli.main(["shell", "--practice"]) == 0
    assert len(calls) == 1 and calls[0]["provider"] == "omlx" and calls[0]["model"] == "example"
    assert (task / "ai.main.py").read_text() == "print('saved solution')"
    assert (task / "main.py").read_text() == SOLUTION
    assert safety.generated(task, task / "spj.py")
    commands = []
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, **kw: commands.append(cmd))
    with pytest.raises(SystemExit, match="AI OFF"):
        cli.main(["test", "--no-copy"])
    assert not commands
    assert cli.main(["test", "--practice", "--no-copy"]) == 0
    assert commands[-1][-2] == "--judge-command" and commands[-1][-1].endswith(" spj.py")
    assert cli.main(["test", "--no-copy", "--no-auto-judge"]) == 0
    assert "--judge-command" not in commands[-1]
    assert cli.main(["test", "--no-copy", "--judge-command", "./manual"]) == 0
    assert commands[-1][-1] == "./manual"
    assert cli.main(["test", "--no-copy", "--error", "1e-6"]) == 0
    assert "--judge-command" not in commands[-1]
    (task / "spj.py").write_text("raise SystemExit(0)")
    with pytest.raises(SystemExit, match="stale"):
        cli.main(["test", "--practice", "--no-copy"])
    assert len(commands) == 4


@pytest.mark.parametrize("change", ["problem.en.md", "test/sample-1.out"])
def test_stale_judge(task, change):
    judging.save(task, CHECKER)
    (task / change).write_text("changed")
    with pytest.raises(SystemExit, match="stale"):
        cli.main(["test", "--practice", "--no-copy"])


@pytest.mark.parametrize("args", [[], ["--allow-ai"], ["--practice"]])
def test_judge_needs_mode_and_permission(task, args):
    with pytest.raises(SystemExit, match="AI OFF|allow-ai"):
        cli.main(["ai", "judge", *args])
    assert not (task / "spj.py").exists()


def test_judge_live_abc_blocked(task):
    metadata = task.parent / "contest.cp.json"
    metadata.write_text(metadata.read_text().replace("2021-01-01T01", "2099-01-01T01"))
    with pytest.raises(SystemExit, match="past contest"):
        cli.main(JUDGE)


@pytest.mark.parametrize(
    "source",
    [
        "raise SystemExit(0)",
        "raise SystemExit(1)",
        "raise ValueError()",
        "import sys\nsys.exit(open(sys.argv[2]).read() != open(sys.argv[3]).read())",
        "import subprocess",
    ],
)
def test_bad_checker_never_replaces_file(task, monkeypatch, source):
    script = task / "spj.py"
    script.write_text("# manual")
    with pytest.raises(SystemExit, match="exists"):
        cli.main(JUDGE)
    provider(monkeypatch, source)
    with pytest.raises(SystemExit, match="JUDGE_ERROR"):
        cli.main([*JUDGE, "--force"])
    assert script.read_text() == "# manual"
    assert not (task / ".ct-local/judge.json").exists()


def test_no_samples(task):
    (task / "test/sample-1.in").unlink()
    with pytest.raises(SystemExit, match="sample"):
        cli.main(JUDGE)


@pytest.mark.parametrize(
    "answer", ["NO", "UNKNOWN", "YES perhaps", ai.AIResponse(text="YES", timed_out=True)]
)
def test_uncertain_judgment_does_not_rewrite(task, monkeypatch, answer):
    calls = provider(monkeypatch, SOLUTION, answer)
    monkeypatch.setattr(cli, "run_checked_live", fail)
    with pytest.raises(SystemExit, match="JUDGE_UNCERTAIN"):
        cli.main(SOLVE)
    assert len(calls) == 2
    assert last(task)["result"] == "JUDGE_UNCERTAIN"
    assert not (task / "spj.py").exists()


def test_offline_detection_and_board(task, monkeypatch, capsys):
    (task / "problem.en.md").write_text("See the Japanese version.")
    (task / "problem.ja.md").write_text("複数存在する場合、どれを出力しても正答となる。")
    monkeypatch.setattr(cli, "run_checked_live", fail)
    assert cli.main(["test", "--no-copy"]) == 1
    assert last(task)["result"] == "JUDGE_REQUIRED"
    capsys.readouterr()
    assert cli.main(["board"]) == 0
    assert "JUDGE_REQUIRED" in capsys.readouterr().out
    (task / "problem.ja.md").write_text("答えを出力せよ。")
    assert cli.main(["test", "--no-copy"]) == 1
    assert last(task)["result"] == "WA"


def test_guard_rechecked_before_diagnosis(task, monkeypatch):
    calls = provider(monkeypatch, SOLUTION)

    def disable(cmd, *, cwd):
        (task.parent / "contest.cp.json").unlink()
        fail(cmd, cwd=cwd)

    monkeypatch.setattr(cli, "run_checked_live", disable)
    with pytest.raises(SystemExit, match="past contest"):
        cli.main(SOLVE)
    assert len(calls) == 1


@pytest.mark.parametrize("status", ["RE", "TLE", "MLE"])
def test_no_diagnosis_for_execution_errors(task, monkeypatch, status):
    calls = provider(monkeypatch, SOLUTION)

    def error(cmd, *, cwd):
        raise subprocess.CalledProcessError(1, cmd, output=f"[FAILURE] {status}\n[FAILURE] WA")

    monkeypatch.setattr(cli, "run_checked_live", error)
    assert cli.main(SOLVE) == 1
    assert last(task)["result"] == status and len(calls) == 1


def test_rejected_answer_retries_solution_with_same_checker(task, monkeypatch):
    (task.parents[2] / "contest-tools.toml").write_text("[ai]\nmax_attempts=2\n")
    requests = provider(monkeypatch, "print('invalid')", "YES", CHECKER, SOLUTION)
    runs = []

    def check(cmd, *, cwd):
        runs.append(cmd)
        if len(runs) < 3:
            fail(cmd, cwd=cwd)

    monkeypatch.setattr(cli, "run_checked_live", check)
    assert cli.main(SOLVE) == 0
    assert len(runs) == 3 and len(requests) == 4
    assert "--judge-command" not in runs[0]
    assert runs[1][-1] == runs[2][-1] and runs[1][-1].endswith(" spj.py")
    assert "print('invalid')" in requests[-1]["prompt"]
    assert (task / "ai.main.py").read_text().endswith(SOLUTION)


def test_bad_judge_is_retried_instead_of_solution(task, monkeypatch):
    (task.parents[2] / "contest-tools.toml").write_text("[ai]\nmax_attempts=2\n")
    requests = provider(monkeypatch, "raise SystemExit(0)", CHECKER)
    assert cli.main(JUDGE) == 0
    assert "malformed output" in requests[1]["prompt"]
    assert all(r["system"] == ai.JUDGE_SYSTEM for r in requests)


def test_judge_exception_not_reported_as_wa(task, monkeypatch):
    judging.save(task, CHECKER)
    requests = provider(monkeypatch, SOLUTION)

    def error(cmd, *, cwd):
        raise subprocess.CalledProcessError(1, cmd, output="CT_JUDGE_ERROR\n[FAILURE] WA")

    monkeypatch.setattr(cli, "run_checked_live", error)
    with pytest.raises(SystemExit, match="JUDGE_ERROR"):
        cli.main(SOLVE)
    assert last(task)["result"] == "JUDGE_ERROR"
    assert len(requests) == 1


def test_checker_cannot_overwrite_solution(task, monkeypatch):
    provider(monkeypatch, 'open("main.py", "w").write("bad")')
    with pytest.raises(SystemExit, match="only open files for reading"):
        cli.main(JUDGE)
    assert (task / "main.py").read_text() == SOLUTION


def test_invalid_spj_during_solve_preserves_answer(task, monkeypatch):
    provider(monkeypatch, SOLUTION, "YES", "raise SystemExit(0)")
    monkeypatch.setattr(cli, "run_checked_live", fail)
    with pytest.raises(SystemExit, match="JUDGE_ERROR"):
        cli.main(SOLVE)
    assert last(task)["result"] == "JUDGE_ERROR"
    assert (task / "ai.main.py").read_text().endswith(SOLUTION)
    assert not (task / "spj.py").exists()


def test_checker_timeout(task, monkeypatch):
    def timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(judge_runner.subprocess, "run", timeout)
    assert judge_runner.run(task / "spj.py", []) == 2


def test_oj_output_is_not_a_verdict():
    assert judging.failure("[FAILURE] WA\noutput:\nRE\n") == "WA"
