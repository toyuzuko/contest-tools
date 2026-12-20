"""Interactive session that runs the regular ct commands in the selected directory."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from contextlib import chdir, suppress
from pathlib import Path

from contest_tools import safety
from contest_tools.ai import AI_PROVIDERS, list_provider_models, load_ai_config, resolve_provider_and_model
from contest_tools.templates import load_open_layout_config
from contest_tools.workspace import (
    contest_path,
    discover_task_mapping,
    find_contest_dir,
    find_task_dir,
    load_metadata,
    require_contest_dir,
    require_workspace_root,
    resolve_open_task_dir,
    resolve_task_label,
    task_entries_by_label,
)

ALIASES = {"t": ["test"], "tn": ["test", "--no-expand"], "r": ["random", "test"], "ls": ["tasks"], "i": ["info"]}
HELP = """a, b, ...             Edit a task (reserved aliases take precedence)
t / tn / r            Test / test without expansion / random test
ls / i / q            Tasks / info / quit
board / check         Local progress / submission preflight
new ID [options]      Create and select a contest
use ID[/LABEL]        Select an existing contest or task
tasks                 List tasks in the selected contest
task LABEL            Select a task without opening an editor
edit [LABEL]          Open main.py and select the task
open LABEL [options]  Run ct open and select the task
switch LABEL [options]  Run ct switch and select the task
test [options]        Test the selected task
ai judge [options]    Generate and validate a special or interactive judge
ai tester [options]   Prepare random test helpers (also: ai naive, ai generator)
ai current            Show the active provider and model
ai models             List models from the active provider
ai use [PROVIDER [MODEL]]  Choose interactively or set the session provider and model
ai use reset          Restore the workspace AI defaults
pwd                   Show the selected directory
help / exit           Show help or leave the session
Other ct commands work without the ct prefix. Use COMMAND --help for options."""


def _task(start: Path, label: str | None, contest_dir: str | None = None) -> Path:
    contest, path = resolve_open_task_dir(start, contest_dir, label)
    path = path.resolve()
    if path.parent != contest or not path.is_dir():
        raise SystemExit(f"task directory not found: {path}")
    return path


def _select(root: Path, target: str) -> Path:
    if "/" in target:
        return _task(root, target)
    return contest_path(root, target)


def _list_tasks(current: Path) -> None:
    contest = require_contest_dir(current, None)
    metadata, _ = load_metadata(contest)
    entries = task_entries_by_label(metadata)
    for label, directory in discover_task_mapping(contest).items():
        mark = "*" if contest / directory == current else " "
        title = entries.get(label, {}).get("title", "")
        print(f"{mark} {label}  {title}".rstrip())


def _choose(label: str, choices: list[str] | tuple[str, ...]) -> str | None:
    for number, name in enumerate(choices, 1):
        print(f"  {number}. {name}")
    answer = input(f"{label} (number or name, Enter to cancel): ").strip()
    if not answer:
        return None
    if answer in choices:
        return answer
    if answer.isdecimal() and 1 <= int(answer) <= len(choices):
        return choices[int(answer) - 1]
    raise SystemExit(f"Invalid {label.lower()} selection")


def _use_ai(root: Path, options: argparse.Namespace, values: list[str]) -> None:
    if values == ["reset"]:
        options.provider = options.model = None
        print("Using workspace AI defaults")
        return
    config = load_ai_config(root)
    if not values:
        provider = _choose("Provider", AI_PROVIDERS)
        if provider is None:
            return
        model = _choose("Model", list_provider_models(config, provider))
        if model is None:
            return
    elif len(values) <= 2:
        provider, model = resolve_provider_and_model(
            config, provider=values[0], model=values[1] if len(values) == 2 else None
        )
    else:
        raise SystemExit("usage: ai use [PROVIDER [MODEL]] or ai use reset")
    options.provider, options.model = provider, model
    print(f"Provider: {provider}\nModel: {model}")


def _run_line(
    words: list[str], current: Path, root: Path, options: argparse.Namespace, parser: argparse.ArgumentParser
) -> Path:
    if words[0] in ALIASES:
        words = [*ALIASES[words[0]], *words[1:]]
        if any(arg.startswith("--su") for arg in words):
            raise SystemExit("use the full test command for submission")
    elif len(words[0]) == 1 and words[0].isalpha():
        words = ["edit", words[0].upper(), *words[1:]]
    command, *rest = words
    if words[:2] == ["ai", "use"]:
        _use_ai(root, options, words[2:])
        return current
    if command in ("use", "task"):
        if len(rest) != 1:
            raise SystemExit("usage: use CONTEST[/LABEL]" if command == "use" else "usage: task LABEL")
        return _select(root, rest[0]) if command == "use" else _task(current, rest[0])
    if command == "tasks":
        _list_tasks(current)
        return current
    if command == "pwd":
        print(current)
        return current
    if command == "help":
        if rest:
            parser.parse_args([*rest, "--help"])
        print(HELP)
        return current

    edit = command == "edit"
    args = parser.parse_args(["open" if edit else command, *rest])
    if not getattr(args, "mode", None):
        args.mode = options.mode
        args.mode_contest = find_contest_dir(current)
    if args.command in ("shell", "interactive"):
        raise SystemExit("already in a ct shell")
    if args.command == "new" or (args.command == "ai" and args.ai_command in ("current", "models", "solve", "judge", "tester", "generator", "naive")):
        if args.provider is None:
            args.provider = options.provider
        if args.provider == options.provider and hasattr(args, "model") and args.model is None:
            args.model = options.model
    selected = current
    if args.command == "new":
        if args.workspace is not None:
            raise SystemExit("set --workspace when starting ct shell")
        args.workspace = str(root)
        selected = contest_path(root, args.contest_id, for_new=True)
    elif args.command in ("open", "switch"):
        selected = _task(current, args.label, args.contest_dir)
        if args.command == "open" and not (args.layout or args.code or args.open_target or args.reveal):
            args.layout = options.layout
            args.code = options.code
        if edit:
            args.file = args.file or "main.py"
            launcher = args.layout or args.code or args.open_target or args.reveal
            if not launcher and not load_open_layout_config(root).default_layout:
                editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
                cmd = safety.editor_command([*shlex.split(editor), str(selected / args.file)], selected.parent, args)
                subprocess.run(cmd, cwd=selected, check=True)
                return selected
    elif args.command in ("test", "expand") and find_task_dir(current) is None:
        raise SystemExit("select a task first with 'task LABEL' or 'edit LABEL'")

    result = args.func(args)
    if result:
        print(f"{command} failed (exit {result})", file=sys.stderr)
        return current
    return selected


def _prompt(current: Path, root: Path) -> str:
    if current == root:
        return "ct[workspace]> "
    if find_task_dir(current) == current:
        return f"ct[{current.parent.name}/{resolve_task_label(current.parent, current)}]> "
    return f"ct[{current.name}]> "


def run_shell(options: argparse.Namespace, *, parser: argparse.ArgumentParser) -> int:
    start = Path.cwd()
    root = require_workspace_root(start, options.workspace)
    if options.model is not None:
        options.provider, options.model = resolve_provider_and_model(
            load_ai_config(root), provider=options.provider, model=options.model
        )
    current = root
    if options.target:
        current = _select(root, options.target)
    elif options.workspace is None:
        current = find_task_dir(start) or find_contest_dir(start) or root

    if options.mode:
        safety.require_ai(require_contest_dir(current, None), options.mode)

    # Enable line editing and in-memory history where available.
    if sys.stdin.isatty():
        with suppress(ImportError):
            import readline

            commands = (
                "board",
                "case",
                "check",
                "edit",
                "expand",
                "help",
                "history",
                "info",
                "new",
                "open",
                "random",
                "switch",
                "task",
                "tasks",
                "test",
                "use",
                "exit",
            )

            def complete(prefix, index):
                contest = find_contest_dir(current)
                choices = discover_task_mapping(contest) if contest and readline.get_begidx() else commands
                matches = [name for name in choices if name.lower().startswith(prefix.lower())]
                return matches[index] if index < len(matches) else None

            readline.set_completer(complete)
            readline.parse_and_bind(
                "bind ^I rl_complete" if "libedit" in (readline.__doc__ or "") else "tab: complete"
            )

    print("ct shell — type 'help' for commands, 'exit' to leave.")
    while True:
        # State errors must not spin forever before input can be read.
        contest = find_contest_dir(current)
        mode = safety.mode_for(options, contest) if contest else "contest"
        clock = safety.remaining(contest) if contest else ""
        ai = "OFF" if mode == "contest" else "guarded"
        prompt = f"{mode} AI {ai} {clock} {_prompt(current, root)}"
        try:
            words = shlex.split(input(prompt))
            if not words:
                continue
            if words in (["exit"], ["quit"], ["q"]):
                break
            with chdir(current):
                selected = _run_line(words, current, root, options, parser)
            if selected != current:
                if find_contest_dir(selected) != contest:
                    options.mode = None
                current = selected
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print()
        except SystemExit as exc:
            if isinstance(exc.code, str):
                print(exc.code, file=sys.stderr)
        except subprocess.CalledProcessError as exc:
            # The exception contains the complete command, including layout secrets.
            print(f"Command failed (exit {exc.returncode})", file=sys.stderr)
        except (ValueError, OSError) as exc:
            print(exc, file=sys.stderr)
    return 0
