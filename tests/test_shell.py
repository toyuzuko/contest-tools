from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from contest_tools import cli, safety
from contest_tools.workspace import find_contest_dir, find_task_dir, find_workspace_root


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "practice"
    root.mkdir()
    (root / "contest-tools.toml").write_text('[workspace]\ncontests_dir = "rounds/atcoder"\n')
    monkeypatch.chdir(root)

    def metadata(contest_id):
        return {"id": contest_id}, [
            {"label": label, "id": label.lower(), "title": f"Task {label}", "url": f"https://example.org/{contest_id}/{label}"}
            for label in "AB"
        ]

    monkeypatch.setattr(cli, "fetch_contest_metadata", metadata)
    return root


def feed(monkeypatch, *lines):
    commands = iter(lines)

    def read(prompt):
        print(prompt, end="")
        try:
            return next(commands)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr("builtins.input", read)


@pytest.mark.parametrize("storage", ["rounds/atcoder", "contests/current", ".", "../external", "contests"])
def test_storage_used_from_workspace_contest_and_task(workspace, monkeypatch, capsys, storage):
    base = (workspace / storage).resolve()
    (workspace / "contest-tools.toml").write_text(
        f'[workspace]\ncontests_dir = "{storage}"\n[submit]\nlanguage = "chosen-language"\n'
    )
    assert cli.main(["new", "abc999", "--no-tests", "--no-statements"]) == 0
    contest = base / "abc999"
    task = contest / "A"
    assert (task / "main.py").exists()
    assert find_workspace_root(task / "test") == workspace
    assert find_contest_dir(base) is None
    assert find_contest_dir(task) == contest
    assert find_task_dir(task / "test") == task
    assert cli.main(["open", "abc999/a", "--file", "main.py"]) == 0
    assert str(task / "main.py") in capsys.readouterr().out
    assert cli.main(["add", "C", "--contest-dir", str(contest), "--no-tests", "--no-statements"]) == 0
    assert (contest / "C/main.py").exists()
    monkeypatch.chdir(task)
    assert cli.main(["submit", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "https://example.org/abc999/A" in out and "--language chosen-language" in out
    calls = []
    monkeypatch.setattr(cli, "download_task_samples", lambda url, path: calls.append((url, path)))
    assert cli.main(["fetch", "--no-statements"]) == 0
    assert calls == [("https://example.org/abc999/A", task)]
    assert cli.main(["new", "abc998", "--no-tests", "--no-statements"]) == 0
    assert (base / "abc998/B/main.py").exists()


def test_configured_directory_preferred_and_legacy_still_available(workspace, capsys):
    for directory in ["contests/abc001", "contests/abc002", "rounds/atcoder/abc002"]:
        (workspace / directory / "A").mkdir(parents=True)
    assert cli.main(["open", "abc001/A"]) == 0
    assert capsys.readouterr().out.strip() == str(workspace / "contests/abc001/A")
    assert cli.main(["open", "abc002/A"]) == 0
    assert capsys.readouterr().out.strip() == str(workspace / "rounds/atcoder/abc002/A")
    assert find_task_dir(workspace / "contests/abc001/A") == workspace / "contests/abc001/A"


@pytest.mark.parametrize("invalid", ['""', "42", "false"])
def test_invalid_storage_fails_before_fetch(workspace, monkeypatch, invalid):
    (workspace / "contest-tools.toml").write_text(f'[workspace]\ncontests_dir = {invalid}\n')
    monkeypatch.setattr(cli, "fetch_contest_metadata", lambda _: pytest.fail("unexpected request"))
    with pytest.raises(SystemExit, match="workspace.contests_dir"):
        cli.main(["new", "abc999"])


def test_shell_new_edit_test_and_switch(workspace, monkeypatch, capsys):
    feed(
        monkeypatch,
        "new abc999 --no-tests --no-statements",
        "tasks",
        "edit a",
        "test --no-expand --no-copy",
        "edit B",
        "test --no-copy",
        "submit --dry-run",
        "quit",
    )
    launches = []
    runs = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd=None: launches.append(cmd))
    monkeypatch.setattr(cli, "run_checked_live", lambda cmd, cwd: runs.append((cmd[3], cwd)) or "")
    assert cli.main(["shell", "--code"]) == 0
    assert Path.cwd() == workspace
    contest = workspace / "rounds/atcoder/abc999"
    assert launches == [["/bin/code", *safety.CONTEST_FLAGS, str(contest / label / "main.py")] for label in "AB"]
    assert runs == [("t", contest / "A"), ("t", contest / "B")]
    out = capsys.readouterr().out
    assert "A  Task A" in out and "B  Task B" in out
    assert "ct[abc999/B]" in out
    assert "Resolved task URL: https://example.org/abc999/B" in out


def test_shell_legacy_mapping_and_recovery(workspace, monkeypatch, capsys):
    contest = workspace / "contests/old"
    task = contest / "problem-one"
    task.mkdir(parents=True)
    (task / "main.py").touch()
    acc = contest / "contest.acc.json"
    acc.write_text(json.dumps({"tasks": [{"label": "A", "directory": {"path": task.name}, "title": "First"}]}))
    invocations = []

    def run(cmd, *, cwd):
        invocations.append(cwd)
        if len(invocations) == 1:
            raise subprocess.CalledProcessError(1, cmd)
        return ""

    monkeypatch.setattr(cli, "run_checked_live", run)
    feed(monkeypatch, "tasks", "test --no-copy", "task Z", 'bad "', "test --help", "test --no-copy", "pwd")
    assert cli.main(["interactive", "old/a"]) == 0
    assert Path.cwd() == workspace
    assert invocations == [task, task]
    out = capsys.readouterr()
    assert "* A  First" in out.out and str(task) in out.out
    assert "task directory not found" in out.err and "No closing quotation" in out.err
    assert not (contest / "contest.cp.json").exists()


def test_shell_layout_and_contest_selection(workspace, monkeypatch):
    with (workspace / "contest-tools.toml").open("a") as f:
        f.write('[open.layouts.solve]\ncommand = ["nvim", "{main_py}"]\n'
                '[switch.layouts.reuse]\ncommand = ["code", "-r", "{main_py}"]\n')
    for contest_id in ("abc001", "abc002"):
        assert cli.main(["new", contest_id, "--no-tests", "--no-statements"]) == 0
    one = workspace / "rounds/atcoder/abc001"
    two = workspace / "rounds/atcoder/abc002"
    monkeypatch.chdir(one / "A/test")
    launches = []
    monkeypatch.setattr(cli, "run_checked", lambda cmd, cwd: launches.append((cmd, cwd)))
    feed(monkeypatch, "edit", "use abc002", "open A", "switch B --layout reuse", "edit", "use abc001/B", "edit", "exit")
    assert cli.main(["shell", "--layout", "solve"]) == 0
    assert launches == [
        (["nvim", str(one / "A/main.py")], one / "A"),
        (["nvim", str(two / "A/main.py")], two / "A"),
        (["code", *safety.CONTEST_FLAGS, "-r", str(two / "B/main.py")], two / "B"),
        (["nvim", str(two / "B/main.py")], two / "B"),
        (["nvim", str(one / "B/main.py")], one / "B"),
    ]
    assert Path.cwd() == one / "A/test"


def test_shell_editor_command_and_explicit_workspace(workspace, monkeypatch):
    monkeypatch.chdir(workspace.parent)
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", 'my-editor --name "test editor"')
    editors = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, cwd, check: editors.append((cmd, cwd)))
    feed(monkeypatch, "new abc999 --no-tests --no-statements", "task B", "edit", "exit")
    assert cli.main(["shell", "--workspace", str(workspace)]) == 0
    task = workspace / "rounds/atcoder/abc999/B"
    assert editors == [(["my-editor", "--name", "test editor", str(task / "main.py")], task)]
    assert Path.cwd() == workspace.parent


def test_shell_ai_selection_is_temporary_and_command_flags_win(workspace, monkeypatch, capsys):
    path = workspace / "contest-tools.toml"
    with path.open("a") as f:
        f.write('[ai]\ndefault_provider="omlx"\n[ai.omlx]\nmodel="local"\napi_key="secret-test"\n'
                '[ai.ollama]\nmodel="ollama-default"\n')
    original = path.read_text()
    calls = []
    monkeypatch.setattr(cli, "command_ai_solve", lambda args: calls.append((args.provider, args.model)) or 0)
    monkeypatch.setattr(cli, "command_new", lambda args: calls.append((args.provider, args.model)) or 1)
    feed(monkeypatch, "ai current", "ai use ollama", "ai solve --model temporary",
         "ai solve --provider omlx", "ai solve --all", "new abc123 --ai-solve-all",
         "ai use omlx another", "ai current", "ai use reset", "ai current", "exit")
    assert cli.main(["shell", "--model", "startup"]) == 0
    assert calls == [("ollama", "temporary"), ("omlx", None), ("ollama", "ollama-default"), ("ollama", "ollama-default")]
    output = capsys.readouterr().out
    assert "Provider: omlx\nModel: startup" in output
    assert "Model: another" in output and "Model: local" in output
    assert "secret-test" not in output
    assert path.read_text() == original


def test_shell_ai_menu_and_cancellation(workspace, monkeypatch, capsys):
    from contest_tools import shell

    def models(config, provider):
        if provider == "ollama":
            raise SystemExit("server offline")
        assert provider == "omlx"
        return ["first", "second"]

    monkeypatch.setattr(shell, "list_provider_models", models)
    feed(monkeypatch, "ai use", "1", "2", "ai use", "omlx", "", "ai use", "ollama",
         "ai use", "omlx", "9", "ai current", "exit")
    assert cli.main(["shell"]) == 0
    out = capsys.readouterr()
    assert out.out.count("Provider: omlx\nModel: second") == 2
    assert "server offline" in out.err and "Invalid model selection" in out.err


def test_cli_ai_current_is_offline_and_models_only_lists(workspace, monkeypatch, capsys):
    with (workspace / "contest-tools.toml").open("a") as f:
        f.write('[ai]\ndefault_provider="omlx"\n[ai.omlx]\nmodel="local"\n')
    queried = []
    monkeypatch.setattr(cli, "list_provider_models", lambda config, provider: queried.append(provider) or ["first", "second"])
    assert cli.main(["ai", "current"]) == 0
    assert capsys.readouterr().out == "Provider: omlx\nModel: local\n"
    assert not queried
    assert cli.main(["ai", "models", "--provider", "ollama"]) == 0
    assert capsys.readouterr().out == "first\nsecond\n"
    feed(monkeypatch, "ai models", "exit")
    assert cli.main(["shell", "--provider", "ollama"]) == 0
    assert queried == ["ollama", "ollama"]
