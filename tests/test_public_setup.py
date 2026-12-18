"""Release safeguards using fake endpoints and a disposable workspace."""

from io import BytesIO
from pathlib import Path
import subprocess
import tomllib
import urllib.error
import urllib.request

import pytest

from contest_tools import ai, cli, templates

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    task = tmp_path / "contests/abc999/A"
    task.mkdir(parents=True)
    (task / "main.py").write_text("print(1)\n")
    monkeypatch.chdir(task)
    return tmp_path


def test_public_checkout_requires_only_cplib():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert config["tool"]["uv"]["sources"] == {"cplib": {"path": "../cplib", "editable": True}}
    packages = {pkg["name"]: pkg["source"] for pkg in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    assert packages["online-judge-tools"]["registry"] == "https://pypi.org/simple"
    assert "online-judge-verify-helper" not in packages


def test_example_is_usable_without_secrets(workspace, monkeypatch):
    (workspace / "contest-tools.toml").write_bytes((ROOT / "contest-tools.example.toml").read_bytes())
    assert templates.load_contests_dir(workspace) == workspace / "contests"
    assert templates.load_submit_defaults(workspace).yes is False
    assert "vscode" in templates.load_open_layout_config(workspace).layouts
    assert "vscode" in templates.load_switch_layout_config(workspace).layouts
    config = ai.load_ai_config(workspace)
    assert config.omlx.api_key is None
    assert config.omlx.api_key_env == "OMLX_API_KEY"
    monkeypatch.setattr(cli, "run_checked_live", lambda *a, **kw: pytest.fail("unexpected oj call"))
    assert cli.main(["check"]) == 0


@pytest.mark.parametrize("send", [ai._http_post_json, ai._http_post_ollama_stream])
def test_provider_auth_stays_at_original_endpoint(monkeypatch, send):
    def send_fake(request, timeout):
        assert request.get_method() == "POST"
        assert request.get_header("Authorization") == "Bearer example"
        assert request.get_header("Content-type") == "application/json"
        redirected = urllib.request.HTTPRedirectHandler().redirect_request(
            request, None, 303, "See Other", {}, "https://other.example.org/"
        )
        assert not redirected.has_header("Authorization")
        return BytesIO(b'{"response":"ok","done":true}')

    monkeypatch.setattr(urllib.request, "urlopen", send_fake)
    send("https://example.org/api", headers={"Authorization": "Bearer example"}, payload={}, timeout=1)


@pytest.mark.parametrize("send", [ai._http_post_json, ai._http_post_ollama_stream])
@pytest.mark.parametrize("http_error", [True, False])
def test_provider_errors_exclude_url_reason_and_body(monkeypatch, send, http_error):
    def fail(request, timeout):
        if http_error:
            raise urllib.error.HTTPError(request.full_url, 403, "private reason", {}, BytesIO(b"private response"))
        raise urllib.error.URLError("private server address")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    with pytest.raises(SystemExit, match="HTTP 403" if http_error else "request failed") as err:
        send("https://example.org/private", headers={}, payload={}, timeout=1)
    assert "private" not in str(err.value)
    assert err.value.__suppress_context__


@pytest.mark.parametrize(
    "url", ["https://u:private@example.org", "https://example.org/?key=private", "file:///private"]
)
def test_configured_urls_with_secrets_are_never_echoed(workspace, url):
    (workspace / "contest-tools.toml").write_text(f'[ai.omlx]\nbase_url="{url}"\n[submit]\ncplib_source_url="{url}"\n')
    config = ai.load_ai_config(workspace)
    assert "private" not in repr(config)
    with pytest.raises(SystemExit, match="base_url") as err:
        ai.list_provider_models(config, "omlx")
    assert "private" not in str(err.value)
    with pytest.raises(SystemExit, match="cplib_source_url") as err:
        cli.main(["check"])
    assert "private" not in str(err.value)


def test_ai_generation_log_omits_endpoint(workspace, monkeypatch, capsys):
    (workspace / "contest-tools.toml").write_text(
        '[ai.omlx]\nbase_url="http://localhost:8000/private"\nmodel="example-model"\n'
    )
    (Path.cwd().parent / "contest.cp.json").write_text(
        '{"contest":{"id":"abc999","start_time":"2020-01-01T00:00:00Z","end_time":"2020-01-01T01:00:00Z"}}'
    )
    Path("problem.en.md").write_text("Print 1")
    monkeypatch.setattr(cli, "generate_solution", lambda **kwargs: ai.AIResponse(text="print(1)"))
    assert (
        cli.main(
            [
                "ai",
                "solve",
                "--practice",
                "--provider",
                "omlx",
                "--allow-ai",
                "--confirm-execute",
                ai.EXECUTION_CONFIRMATION,
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "provider=omlx" in out
    assert "localhost:8000/private" not in out


@pytest.mark.parametrize("action", ["open", "switch"])
def test_layout_args_private_even_on_shell_failure(workspace, monkeypatch, capsys, action):
    (workspace / "contest-tools.toml").write_text(
        f'[{action}.layouts.local]\ncommand=["editor","--arg={{env:TEST_LAYOUT_VALUE}}","{{main_py}}"]\n'
    )
    monkeypatch.setenv("TEST_LAYOUT_VALUE", "private-argument")
    attempts = []

    def launch(cmd, **kwargs):
        attempts.append(cmd)
        raise subprocess.CalledProcessError(3, cmd)

    monkeypatch.setattr(cli.subprocess, "run", launch)
    commands = iter([f"{action} A --layout local", "exit"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(commands))
    assert cli.main(["shell"]) == 0
    assert attempts[0][1] == "--arg=private-argument"
    out = capsys.readouterr()
    assert "private-argument" not in out.out + out.err
    assert "exit 3" in out.err


def test_custom_library_attribution(workspace, monkeypatch, capsys):
    url = "https://example.org/my-library"
    (workspace / "contest-tools.toml").write_text(f'[submit]\ncplib_source_url="{url}"\n')
    Path("main.py").write_text("import cplib\n")
    monkeypatch.setattr(cli, "locate_cplib_expander", lambda start: Path("example"))
    monkeypatch.setattr(cli, "run_checked", lambda cmd, **kw: Path(cmd[-1]).write_text(f"# {url}\nprint(1)\n"))
    assert cli.main(["check"]) == 0
    assert f"cplib: {url}" in capsys.readouterr().out
    (workspace / "contest-tools.toml").write_text('[submit]\ncplib_source_url="https://example.org/my-lib"\n')
    with pytest.raises(SystemExit, match="source URL missing"):
        cli.main(["submit", "--dry-run"])


@pytest.mark.parametrize(
    "platform,expected",
    [
        ("darwin", [["open", "-R", "A"], ["open", "A"]]),
        ("linux", [["xdg-open", "abc999"], ["xdg-open", "A"]]),
    ],
)
def test_platform_openers(workspace, monkeypatch, platform, expected):
    launches = []
    monkeypatch.setattr(cli.sys, "platform", platform)
    monkeypatch.setattr(
        cli, "run_optional_launcher", lambda cmd, **kw: launches.append([*cmd[:-1], Path(cmd[-1]).name])
    )
    assert cli.main(["open", "A", "--reveal", "--open"]) == 0
    assert launches == expected


def test_layout_missing_executable_does_not_reveal_environment(workspace, monkeypatch):
    (workspace / "contest-tools.toml").write_text(
        '[open.layouts.local]\ncommand=["{env:TEST_LAYOUT_EDITOR}", "{main_py}"]\n'
    )
    monkeypatch.setenv("TEST_LAYOUT_EDITOR", "/nonexistent/private-editor")
    with pytest.raises(SystemExit, match="Could not launch editor") as error:
        cli.main(["open", "--layout", "local"])
    assert "private-editor" not in str(error.value)
