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
- `uv run ct main new <name>`
  - archive the current `main.py` and create a fresh one
- `uv run ct main save <name>`
  - archive the current `main.py` without replacing it
- `uv run ct main list`
  - list the current `main.py` and saved implementations
- `uv run ct main use <selector>`
  - switch `main.py` to a saved implementation

### Navigation and Diagnostics

- `uv run ct open <task>`
  - print or open a task path or file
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
uv run ct main new retry-dp
uv run ct main save before-greedy
uv run ct main list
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
- `ct open` prints the resolved path by default, and can also call macOS `open`, Finder reveal, or VS Code.
- `ct auth check` and `ct auth login` delegate to `oj login`.
- `ct auth import-cookie` is an optional bridge to `aclogin`. If `aclogin` is not installed, it fails with an explicit message.
- current submission flow still depends on `oj`'s cookie jar, usually `~/Library/Application Support/online-judge-tools/cookie.jar`.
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
```

Paths are resolved relative to the workspace root. Individual keys override files inside `templates.directory`.
Submit defaults from `[submit]` are used by both `ct submit` and `ct test --submit`, and explicit CLI flags override the config.
