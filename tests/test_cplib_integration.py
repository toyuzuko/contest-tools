"""Use the real cplib worker processes, local fixtures and a scripted model."""

import json
import random

import pytest

from contest_tools import ai, cli, judging, safety
from contest_tools.workspace import write_json

TEST = ["test", "--no-copy"]
ALLOW = ["--practice", "--allow-ai", "--confirm-execute", ai.EXECUTION_CONFIRMATION]
SOLVE = ["ai", "solve", "--test", "--no-copy", *ALLOW]
ECHO = "print(input(), flush=True)\n"
GENERATOR = """import random
def generate_testcase():
    return str(random.randrange(10,99)) + '\\n'
def is_valid_input(data):
    return data.strip().isdigit()
"""
REFERENCE = "def solve(data): return data\n"
INTERACTIVE = """class InteractiveJudge:
    init_input = '3\\n'
    finished = accepted = False
    query_count = 0
    query_limit = 1
    def next_input(self, line):
        self.query_count += 1
        self.finished = True
        self.accepted = line.strip() == '3'
        return ''
"""


@pytest.fixture
def task(tmp_path, monkeypatch):
    folder = tmp_path / "contests/abc999/A"
    (folder / "test").mkdir(parents=True)
    write_json(
        folder.parent / "contest.cp.json",
        {
            "contest": {
                "id": "abc999",
                "start_time": "2021-01-01T00:00:00Z",
                "end_time": "2021-01-01T01:40:00Z",
            }
        },
    )
    (folder / "main.py").write_text(ECHO)
    (folder / "problem.en.md").write_text("Read and print an integer.")
    (folder / "test/sample-1.in").write_text("3\n")
    (folder / "test/sample-1.out").write_text("3\n")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(cli, "generate_solution", lambda **kw: pytest.fail("unexpected provider request"))
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: pytest.fail("unexpected oj command"))
    monkeypatch.setattr(cli, "command_submit", lambda *a: pytest.fail("unexpected submission"))
    return folder


def scripted(monkeypatch, *answers):
    requests = []

    def generate(**kw):
        requests.append(kw)
        return ai.AIResponse(text=answers[len(requests) - 1])

    monkeypatch.setattr(cli, "generate_solution", generate)
    return requests


def last(task):
    return json.loads((task / ".ct-local/test.json").read_text())


@pytest.mark.parametrize(
    "comparison,expected,actual,passed",
    [
        ("tokens", "1 2", "1\n2", True),
        ("exact", "1 2", "1\n2", False),
        ("numeric", "1", "1.00001", True),
        ("unordered_tokens", "3 2 2", "2 3 2", True),
        ("unordered_tokens", "3 2 2", "2 3", False),
        ("unordered_lines", "1 2\n3 4", "3 4\n1 2", True),
        ("unordered_lines", "1 2\n3 4", "3 1\n2 4", False),
    ],
)
def test_fixed_comparisons(task, comparison, expected, actual, passed):
    (task / "test/sample-1.in").write_text(actual + "\n")
    (task / "main.py").write_text("import sys\nprint(sys.stdin.read().strip())\n")
    (task / "test/sample-1.out").write_text(expected + "\n")
    opts = ["--abs-tol", "0.001"] if comparison == "numeric" else []
    assert cli.main([*TEST, "--compare", comparison, *opts]) == int(not passed)
    assert last(task)["passed"] is passed
    assert last(task)["backend"] == "cplib"


def test_custom_checker_and_invalidated_result(task):
    custom = task / "custom.py"
    custom.write_text("def is_accepted(i,o,e): return i == o == e\n")
    assert cli.main([*TEST, "--judge", "custom.py"]) == 0
    assert last(task)["counts"] == {"AC": 1}
    custom.write_text("def is_accepted(i,o,e): raise ValueError()\n")
    assert cli.records.checker_changed(task, last(task))
    assert cli.main([*TEST, "--compare", "custom", "--judge", "custom.py"]) == 1
    assert last(task)["result"] == "JUDGE_ERROR"


def test_unchecked_blocks_submission(task):
    (task / "test/sample-1.out").unlink()
    assert cli.main([*TEST, "--backend", "cplib", "--submit"]) == 1
    assert last(task)["result"] == "UNCHECKED" and not last(task)["passed"]


@pytest.mark.parametrize(
    "args",
    [
        ["--backend", "oj", "--compare", "tokens"],
        ["--cases", "2"],
        ["--interactive", "--compare", "exact"],
        ["--compare", "tokens", "--abs-tol", "1"],
        ["--backend", "cplib", "--judge-command", "checker"],
    ],
)
def test_no_silent_fallback(task, args):
    with pytest.raises(SystemExit):
        cli.main([*TEST, *args])


def test_random_stress_and_case_seed(task, capsys):
    (task / "tester.py").write_text("CONFIG = {'num_of_cases': 1}\n")
    (task / "generator.py").write_text(GENERATOR + "def generate_max_testcase(): return '987\\n'\n")
    (task / "naive.py").write_text(REFERENCE)
    (task / "other.py").write_text("print(0)\n")
    assert cli.main(["random", "test", "--mode", "stress", "--seeds", "1,2"]) == 0
    assert "UNCHECKED=2" in capsys.readouterr().out
    state = random.getstate()
    for _ in range(2):
        assert cli.main(["random", "test", "--case-seed", "123", "--solution", "other.py"]) == 1
    assert random.getstate() == state
    root = task / ".ct-local/failures"
    assert (root / "001/input.txt").read_bytes() == (root / "002/input.txt").read_bytes()
    assert safety.read_state(root / "001/info.json")["case_seed"] == 123
    assert cli.main(["random", "replay", "1"]) == 1
    assert cli.main(["random", "replay", "1", "--solution", "main.py"]) == 0


def test_interactive_queries_and_replay(task, capsys):
    path = task / "interactive_judge.py"
    path.write_text(INTERACTIVE)
    assert cli.main([*TEST, "--interactive", "--cases", "2", "--seeds", "4,5"]) == 0
    assert last(task)["counts"] == {"AC": 4}
    assert "Queries seed=5" in capsys.readouterr().out
    path.write_text(INTERACTIVE.replace("query_limit = 1", "query_limit = 0"))
    assert cli.main([*TEST, "--interactive", "--case-seed", "8"]) == 1
    assert last(task)["result"] == "QLE"
    info = task / ".ct-local/failures/001"
    assert safety.read_state(info / "info.json")["query_count"] == 1
    assert (info / "dialogue.json").exists()
    assert cli.main(["random", "replay", "1"]) == 1
    path.write_text(INTERACTIVE)
    assert cli.main(["random", "replay", "1"]) == 0


@pytest.mark.parametrize("kind", ["judge", "generator", "naive", "tester"])
def test_helper_requires_permission(task, kind, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "no")
    with pytest.raises(SystemExit, match="AI OFF"):
        cli.main(["ai", kind, *ALLOW[1:]])
    with pytest.raises(SystemExit):
        cli.main(["ai", kind, "--practice", "--allow-ai", "--confirm-execute", "no"])


def test_tester_checks_before_overwrite(task, monkeypatch):
    (task / "generator.py").write_text("original")
    scripted(monkeypatch, GENERATOR, "raise SystemExit(0)")
    with pytest.raises(SystemExit, match="REFERENCE_ERROR"):
        cli.main(["ai", "tester", "--force", *ALLOW])
    assert (task / "generator.py").read_text() == "original"
    assert not (task / "naive.py").exists()
    scripted(monkeypatch, GENERATOR, REFERENCE)
    assert cli.main(["ai", "tester", "--force", *ALLOW]) == 0
    with pytest.raises(SystemExit, match="AI OFF"):
        cli.main(["random", "test", "--cases", "1"])
    assert cli.main(["random", "test", "--practice", "--cases", "1"]) == 0


def test_ai_unordered_reuses_generic_mode(task, monkeypatch):
    (task / "problem.en.md").write_text("Print the space-separated numbers in any order.")
    (task / "test/sample-1.out").write_text("1 2 2\n")
    requests = scripted(monkeypatch, "print('2 1 2')")
    assert cli.main(SOLVE) == 0
    assert cli.main([*TEST, "ai.main.py", "--practice"]) == 0
    assert len(requests) == 1
    assert last(task)["counts"] == {"AC": 1}


def test_interactive_judge_retry_keeps_solution(task, monkeypatch):
    (task / "problem.en.md").write_text("This is an interactive problem.")
    (task.parents[2] / "contest-tools.toml").write_text(
        '[ai]\nmax_attempts=2\njudge_provider="omlx"\njudge_model="checker"\n'
    )
    broken = INTERACTIVE.replace(
        "self.query_count += 1", "if line.strip() == '3': raise ValueError('broken judge')"
    )
    calls = scripted(monkeypatch, ECHO, broken, INTERACTIVE)
    assert cli.main([*SOLVE, "--interactive-cases", "2", "--seeds", "1,2"]) == 0
    assert len(calls) == 3 and calls[0]["provider"] != "omlx"
    assert all(c["provider"] == "omlx" and c["model"] == "checker" for c in calls[1:])
    assert "JUDGE_ERROR" in calls[-1]["prompt"] and ECHO not in calls[-1]["prompt"]
    assert last(task)["counts"] == {"AC": 4}
    with pytest.raises(SystemExit, match="AI OFF"):
        cli.main(TEST)
    assert cli.main([*TEST, "--practice"]) == 0
    (task / "interactive_judge.py").write_text("changed")
    with pytest.raises(SystemExit, match="stale"):
        cli.main([*TEST, "--practice"])


@pytest.mark.parametrize("extra", [[], ["--all"]])
def test_ai_random_and_independent_provider(task, monkeypatch, extra, capsys):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: None)
    calls = scripted(monkeypatch, ECHO, GENERATOR, REFERENCE)
    assert (
        cli.main(
            [
                *SOLVE,
                *extra,
                "--judge-provider",
                "omlx",
                "--judge-model",
                "review",
                "--random-cases",
                "1",
                "--seeds",
                "0,4",
            ]
        )
        == 0
    )
    assert "AC=2" in capsys.readouterr().out
    assert [r["model"] for r in calls[1:]] == ["review", "review"]
    assert all(ECHO not in r["prompt"] for r in calls[1:])
    assert (task / "main.py").read_text() == ECHO


def test_ai_reference_error_retries_only_reference(task, monkeypatch):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: None)
    (task.parents[2] / "contest-tools.toml").write_text("[ai]\nmax_attempts=2\n")
    broken = "def solve(data):\n    if int(data)>9: raise RuntimeError('oops')\n    return data\n"
    calls = scripted(monkeypatch, ECHO, GENERATOR, broken, REFERENCE)
    assert cli.main([*SOLVE, "--random-cases", "1"]) == 0
    assert len(calls) == 4 and "REFERENCE_ERROR" in calls[-1]["prompt"]
    assert "naive.py" in calls[-1]["prompt"] and ECHO not in calls[-1]["prompt"]
    assert last(task)["passed"]


def test_spj_cplib_bridge(task):
    judging.save(
        task,
        """import sys
from pathlib import Path
sys.exit(0 if Path(sys.argv[2]).read_text().strip() == '3' else 1)
""",
    )
    assert cli.main([*TEST, "--backend", "cplib", "--practice"]) == 0
    (task / "main.py").write_text("print(4)\n")
    assert cli.main([*TEST, "--backend", "cplib", "--practice"]) == 1
    assert last(task)["result"] == "WA"


def test_no_config_uses_custom_launcher(task):
    (task / "tester.py").write_text("raise SystemExit(7)\n")
    assert cli.main(["random", "test"]) == 7


def test_failed_generation_invalidates_samples(task, monkeypatch):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: None)
    calls = scripted(monkeypatch, ECHO, "def generate_testcase(): return ''")
    with pytest.raises(SystemExit, match="GENERATOR_ERROR"):
        cli.main([*SOLVE, "--random-cases", "1"])
    assert len(calls) == 2 and not last(task)["passed"]
    assert last(task)["result"] == "GENERATOR_ERROR"
    assert not (task / "generator.py").exists()


def test_manual_reference_never_regenerated(task, monkeypatch):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: None)
    (task.parents[2] / "contest-tools.toml").write_text("[ai]\nmax_attempts=2\n")
    (task / "generator.py").write_text(GENERATOR)
    (task / "naive.py").write_text("def solve(data): raise ValueError()\n")
    calls = scripted(monkeypatch, ECHO)
    with pytest.raises(SystemExit, match="REFERENCE_ERROR"):
        cli.main([*SOLVE, "--random-cases", "1"])
    assert len(calls) == 1 and not last(task)["passed"]
    assert (task / "naive.py").read_text() == "def solve(data): raise ValueError()\n"


def test_random_wa_can_trigger_checker_without_solver_retry(task, monkeypatch):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: None)
    (task / "problem.en.md").write_text("Print the input number or its negation. Output any one of them.")
    (task / "generator.py").write_text(GENERATOR)
    (task / "naive.py").write_text("def solve(data): return '-' + data\n")
    checker = """import sys
from pathlib import Path
try:
    ok = abs(int(Path(sys.argv[2]).read_text())) == int(Path(sys.argv[1]).read_text())
except ValueError:
    ok = False
sys.exit(0 if ok else 1)
"""
    calls = scripted(monkeypatch, ECHO, "YES", checker)
    assert cli.main([*SOLVE, "--random-cases", "1"]) == 0
    assert calls[1]["system"] == ai.DIAGNOSIS_SYSTEM
    assert last(task)["random_counts"] == {"AC": 1}
    assert cli.main(["random", "test", "--practice", "--cases", "1"]) == 0
    assert cli.main(["random", "test", "--practice", "--no-auto-judge", "--cases", "1"]) == 1


def test_ai_generator_retry_with_existing_naive(task, monkeypatch):
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: None)
    (task.parents[2] / "contest-tools.toml").write_text("[ai]\nmax_attempts=2\n")
    (task / "naive.py").write_text(REFERENCE)
    bad = GENERATOR
    # Pass smoke checks but fail on a later case in the same worker.
    bad += """
original = generate_testcase
count = 0
def generate_testcase():
    global count
    count += 1
    if count > 5: raise RuntimeError()
    return original()
"""
    calls = scripted(monkeypatch, ECHO, bad, GENERATOR)
    assert cli.main([*SOLVE, "--random-cases", "6"]) == 0
    assert len(calls) == 3 and "GENERATOR_ERROR" in calls[-1]["prompt"]
    assert last(task)["random_counts"] == {"AC": 6}
    assert (task / "naive.py").read_text() == REFERENCE


@pytest.mark.parametrize(
    "name,source,status",
    [
        ("generator.py", "def generate_testcase(): raise RuntimeError()\n", "GENERATOR_ERROR"),
        ("naive.py", "def solve(data): raise RuntimeError()\n", "REFERENCE_ERROR"),
    ],
)
def test_helper_failure_replay(task, name, source, status, capsys):
    (task / "tester.py").write_text("CONFIG = {}\n")
    (task / "generator.py").write_text(GENERATOR)
    (task / "naive.py").write_text(REFERENCE)
    (task / name).write_text(source)
    assert cli.main(["random", "test", "--case-seed", "3"]) == 1
    assert status in capsys.readouterr().out
    assert cli.main(["random", "replay", "1"]) == 1
    assert status in capsys.readouterr().out
    (task / name).write_text(GENERATOR if name == "generator.py" else REFERENCE)
    assert cli.main(["random", "replay", "1"]) == 0


def test_shell_runs_generated_helpers(task, monkeypatch, capsys):
    answers = iter(["ai tester --allow-ai", ai.EXECUTION_CONFIRMATION, "random test --cases 1", "q"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    calls = scripted(monkeypatch, GENERATOR, REFERENCE)
    assert cli.main(["shell", "abc999/A", "--practice"]) == 0
    assert len(calls) == 2
    assert "AC=1" in capsys.readouterr().out


@pytest.mark.parametrize(
    "statement,mode",
    [
        (
            "This is a non-interactive problem.\n## Input\nSpace-separated values in any order.\n## Output\nPrint the sum.",
            "normal",
        ),
        ("## Output\nPrint any minimum arborescence. Print edges one per line in any order.", "normal"),
        (
            "## 出力\n最小有向全域木が複数あればいずれを出力してもよい。辺は任意の順に1 行ずつ出力する。",
            "normal",
        ),
        ("## Output\nPrint the distinct integers, one per line, in any order.", "unordered_lines"),
        ("## Output\nAbsolute or relative error at most 10^{-6} is accepted.", "float"),
    ],
)
def test_statement_cues_do_not_confuse_constructions_with_order(task, statement, mode):
    (task / "problem.en.md").write_text(statement)
    assert judging.classify(task, ai.AITestDirective()).mode == mode


def test_ai_judge_deadline_applies_to_special_checker(task, monkeypatch):
    checker = """import sys
from pathlib import Path
sys.exit(0 if Path(sys.argv[2]).read_text().strip() == '3' else 1)
"""
    scripted(monkeypatch, "# ct-ai-test:\n# mode: special_judge\n" + ECHO, checker)
    assert cli.main([*SOLVE, "--judge-timeout", "3"]) == 0
    assert last(task)["backend"] == "cplib" and last(task)["counts"] == {"AC": 1}
