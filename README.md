# contest-tools

[日本語版 README](README.ja.md)

Python-first workflow tools for the local competitive programming setup in `~/GitHub/competitive-programming`.

## Purpose

`contest-tools` is the replacement for the old `acc`-shaped orchestration layer.
It intentionally keeps:

- `oj` for judge-specific behavior, sample downloads, and submission
- `cplib` for code expansion and random-test helpers

## Setup

```bash
cd ~/GitHub/contest-tools
uv sync
```

Expected sibling repositories:

- `~/GitHub/cplib`
- `~/GitHub/online-judge-tools`
- `~/GitHub/competitive-programming`

## Command Groups

### Contest Setup

- `uv run ct new <contest>`
  - create a contest scaffold
- `uv run ct add <task>...`
  - add task directories inside an existing contest
- `uv run ct fetch [task]...`
  - refresh statements and/or sample cases

### Daily Problem Work

- `uv run ct test`
  - run sample tests with `oj`
  - optionally submit immediately after all samples pass
- `uv run ct expand`
  - expand `cplib` imports into `submit.py`
- `uv run ct random init`
  - create random-test helper files on demand
- `uv run ct random test`
  - run `tester.py`, optionally overriding its config from the CLI
- `uv run ct main new`
  - create a fresh `main.py`, optionally saving the current one first
- `uv run ct main save [name]`
  - archive the current `main.py`, with an optional saved name
- `uv run ct main list`
  - list the current `main.py` and saved implementations
- `uv run ct main delete <selector>`
  - delete one saved implementation
- `uv run ct main purge`
  - delete all saved implementations
- `uv run ct main use <selector>`
  - switch `main.py` to a saved implementation

### Navigation and Diagnostics

- `uv run ct open <task>`
  - print or open a task path or file
  - can also run a configured editor layout such as a custom Neovim startup command
- `uv run ct doctor`
  - check that the local environment is ready

### Authentication

- `uv run ct auth check`
  - check whether `oj` can access AtCoder with the current cookie
- `uv run ct auth login`
  - run `oj login` with browser-based login by default
- `uv run ct auth import-cookie`
  - import browser session cookie into `oj` via `aclogin` when it is installed

### Submission

- `uv run ct submit`
  - best-effort wrapper around `oj submit`
- `uv run ct status`
  - show the latest saved submission status once
- `uv run ct watch`
  - poll the latest saved submission until it finishes

## Typical Workflow

Create a contest:

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new abc999
```

Add or refresh tasks:

```bash
cd ~/GitHub/competitive-programming/contests/abc999
uv run ct add H
uv run ct fetch
uv run ct fetch A
```

Work on a task:

```bash
cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct test
uv run ct test main.py -e 1e-6
uv run ct test --submit --submit-dry-run
uv run ct expand
uv run ct random init
uv run ct random test --cases 200 --seed 42 --verbose
```

Keep multiple implementations:

```bash
uv run ct main new
uv run ct main save
uv run ct main save before-greedy
uv run ct main list
uv run ct main delete before-greedy
uv run ct main purge
uv run ct main use retry-dp
uv run ct main use 20260321-120000 --save-as current-before-switch
```

Open files or directories:

```bash
cd ~/GitHub/competitive-programming/contests/abc999
uv run ct open A
uv run ct open A --file main.py
uv run ct open A --file main.py --open
uv run ct open A --file main.py --code --no-print-path
cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct open --layout nvim_task
```

Check or refresh login state:

```bash
uv run ct auth check
uv run ct auth login
uv run ct auth import-cookie
```

Submit:

```bash
cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct submit --dry-run
uv run ct submit main.py --no-open --wait 0
uv run ct status
uv run ct watch
```

Run the local test suite:

```bash
uv run pytest -q
```

## Behavior Notes

- `ct new` defaults to common AtCoder task sets and can be overridden with `--tasks`.
- `ct new` downloads sample cases by default and writes `problem.ja.md` and `problem.en.md` by default.
- `ct new --no-tests` skips sample downloads.
- `ct new --no-statements` skips statement markdown generation.
- `ct add`, `ct fetch`, and `ct open` use `contest.cp.json` when present and fall back to `contest.acc.json`.
- `ct random` is opt-in. Random-test helper files are not created unless requested.
- `ct main` stores archived implementations under `.ct-main/` inside each task directory.
- Saved `main.py` versions can be selected by saved name or timestamp-like id.
- `ct main save` prompts for a saved name when none is passed on the command line. Pressing Enter saves an unnamed snapshot.
- `ct main new` and `ct main use` ask whether to save the current `main.py` before replacing it. If saved, the name prompt is optional and Enter stores an unnamed snapshot.
- `ct main delete <selector>` removes one saved implementation without touching the current `main.py`.
- `ct main purge` removes all saved implementations under `.ct-main/`. It asks for confirmation unless `--yes` is passed.
- Unnamed snapshots may appear multiple times. They are listed, but they are not selection keys for `ct main use`.
- Non-empty saved names must be unique within a task and must not look like archive ids such as `20260321-120000`.
- `ct main new` and `ct main use` accept `--save-current ask|always|never` to control the prompt in non-interactive use.
- `ct open` prints the resolved path by default, and can also call macOS `open`, Finder reveal, or VS Code.
- `ct open` can also run a configured layout command from `contest-tools.toml`. When `--layout NAME` is used inside a task directory, the task label can be omitted.
- `ct auth check` and `ct auth login` delegate to `oj login`.
- `ct auth import-cookie` is an optional bridge to `aclogin`. If `aclogin` is not installed, it fails with an explicit message.
- current submission flow still depends on `oj`'s cookie jar, usually `~/Library/Application Support/online-judge-tools/cookie.jar`.
- contest metadata and statement fetch also reuse `oj`'s cookie jar when it is available, so contest-time pages can be fetched after `ct auth login`.
- if needed, `CONTEST_TOOLS_COOKIE_PATH` can override which cookie jar is used for those fetches.
- `ct submit` saves the latest detected AtCoder submission URL under `.ct-submit/latest.json` when it can find one in the submit output.
- `ct status` and `ct watch` use that saved submission URL by default, or `--url` if you want to target a specific submission.
- `ct test` copies the tested artifact to the clipboard on macOS when `pbcopy` is available.
  - if `cplib` expansion was needed, this is the expanded submission-ready file such as `submit.py`
  - otherwise it is the original script that was tested
- `ct test --submit` runs `ct submit` automatically after all sample cases pass.
- when `ct test` had to expand `cplib`, the auto-submit path uses the already tested expanded artifact such as `submit.py`.
- `ct submit` resolves the task URL from metadata when possible, then falls back to the standard AtCoder URL pattern.

## Template Configuration

Workspace-local overrides can be defined in `contest-tools.toml` at the workspace root.

```toml
[templates]
directory = ".contest-tools/templates"
main = ".contest-tools/templates/main.py"
tester = ".contest-tools/templates/tester.py"

[submit]
python_interpreter = "pypy"
python_version = "auto"
wait = 0.0
open = false
yes = true
guess = true

[open.layouts.nvim_task]
command = [
  "nvim",
  "-c", "edit {problem_ja_md}",
  "-c", "vsplit {main_py}",
  "-c", "normal \\\\<Space>tt",
]
print_path = false
```

Paths are resolved relative to the workspace root. Individual keys override files inside `templates.directory`.
Submit defaults from `[submit]` are used by both `ct submit` and `ct test --submit`, and explicit CLI flags override the config.
Open layout commands are string arrays. Available placeholders include `{contest_dir}`, `{task_dir}`, `{target}`, `{main_py}`, `{problem_ja_md}`, `{problem_en_md}`, `{submit_py}`, `{generator_py}`, `{judge_py}`, `{naive_py}`, and `{tester_py}`.
