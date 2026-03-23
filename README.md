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

## Basic Workflow

The minimum workflow is `new -> test -> submit`.

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new abc999

cd ~/GitHub/competitive-programming/contests/abc999/A
$EDITOR main.py
uv run ct test
uv run ct submit
```

A slightly more practical flow looks like this:

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new abc999

cd ~/GitHub/competitive-programming/contests/abc999
uv run ct open A --file main.py

cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct test
uv run ct submit --dry-run
uv run ct submit
uv run ct watch
```

## Commands

### `ct new`

- `uv run ct new <contest>`
  - create a contest scaffold
  - downloads sample cases by default
  - writes `problem.ja.md` and `problem.en.md` by default
  - uses common AtCoder task sets by default and can be overridden with `--tasks`
- `--no-tests`
  - skip sample download
- `--no-statements`
  - skip statement markdown generation
- `--ai-submission allowed --ai-notes "..."`
  - write `ai_policy` into the generated `contest.cp.json`
- `--allow-ai --ai-solve-all`
  - run batch AI generation for every created task
- `--allow-ai --ai-solve-all --test`
  - also run sample tests and retry-on-failure regeneration
- `--allow-ai --ai-solve-all --test --submit`
  - also submit
  - requires `--ai-submission allowed` and the `SUBMIT-AI-TO-ATCODER` confirmation phrase
- in batch mode, failed tasks are recorded and skipped, and the run continues with the rest

### `ct add`

- `uv run ct add <task>...`
  - add task directories inside an existing contest
- `ct add`, `ct fetch`, and `ct open`
  - use `contest.cp.json` when present and fall back to `contest.acc.json`

### `ct fetch`

- `uv run ct fetch [task]...`
  - refresh statements and/or sample cases

### `ct open`

- `uv run ct open <task>`
  - print the resolved task path or file path
- `--open`, `--reveal`, `--code`
  - call macOS `open`, Finder reveal, or VS Code
- `--layout NAME`
  - run a configured editor layout from `contest-tools.toml`

### `ct test`

- `uv run ct test`
  - run sample tests with `oj`
- `uv run ct test --submit`
  - automatically call `ct submit` after all samples pass
- if `cplib` expansion is needed
  - test the expanded artifact such as `submit.py`
  - reuse the tested expanded artifact for auto-submit
- on macOS with `pbcopy`
  - copy the tested artifact to the clipboard

### `ct submit`

- `uv run ct submit`
  - best-effort wrapper around `oj submit`
- `uv run ct submit --dry-run`
  - resolve the target and print the command without submitting
- resolves the task URL from metadata when possible, then falls back to the standard AtCoder URL pattern
- saves the latest detected submission URL under `.ct-submit/latest.json` when possible

### `ct status`

- `uv run ct status`
  - show the latest saved submission status once
- uses `.ct-submit/latest.json` by default, or `--url`

### `ct watch`

- `uv run ct watch`
  - poll the latest saved submission until it finishes
- uses `.ct-submit/latest.json` by default, or `--url`

### `ct expand`

- `uv run ct expand`
  - expand `cplib` imports into `submit.py`

### `ct random`

- `uv run ct random init`
  - create random-test helper files on demand
- `uv run ct random test`
  - run `tester.py`, optionally overriding its config from the CLI
- `ct random` is opt-in

### `ct main`

- `uv run ct main new`
  - create a fresh `main.py`, optionally saving the current one first
- `uv run ct main save [name]`
  - archive the current `main.py`
- `uv run ct main list`
  - list the current `main.py` and saved implementations
- `uv run ct main delete <selector>`
  - delete one saved implementation
- `uv run ct main purge`
  - delete all saved implementations
- `uv run ct main use <selector>`
  - switch `main.py` to a saved implementation
- saved implementations live under `.ct-main/` inside each task directory
- `ct main new` and `ct main use` accept `--save-current ask|always|never`

### `ct auth`

- `uv run ct auth check`
  - check whether `oj` can access AtCoder with the current cookie
- `uv run ct auth login`
  - run browser-based `oj login` by default
- `uv run ct auth import-cookie`
  - import browser session cookie into `oj` via `aclogin`
- contest metadata and statement fetch reuse the same `oj` cookie jar when available
- `CONTEST_TOOLS_COOKIE_PATH` can override the cookie jar path

### `ct doctor`

- `uv run ct doctor`
  - check workspace, `cplib`, `oj`, expander, and template configuration

## AI Solution Generation

Use AI features only in contests where AI use is explicitly allowed.

Single-task usage:

```bash
cd ~/GitHub/competitive-programming/contests/awc001/A
uv run ct ai solve --allow-ai
uv run ct ai solve --allow-ai --test
uv run ct ai solve --allow-ai --test --submit --allow-ai-submit --submit-dry-run
uv run ct ai solve --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
```

Main behavior:

- `ct ai solve` writes `ai.main.py` by default and does not overwrite `main.py`
- generated `ai.main.py` files include a safe metadata header with provider, model, contest, task, and generation timestamp
- `ct ai solve` reads `problem.en.md` first and falls back to `problem.ja.md`
- `--allow-ai` is always required, plus the `ALLOW-AI-CODEGEN` confirmation phrase
- `--allow-ai-submit` is required for submission
- submission also requires `contest.cp.json` with `ai_policy.submission = "allowed"` and the `SUBMIT-AI-TO-ATCODER` confirmation phrase
- sample-test failures are fed back into the next prompt for regeneration
- safety-check failures such as banned imports are also fed back for regeneration
- Ollama timeout can feed partial output and timeout information back into the next prompt
- `--watch --retry-on-verdict` waits for the final verdict and retries on verdicts listed in `ai.submission_retry_verdicts`
- generated code is checked with a lightweight static safety filter; this is a guardrail, not a full sandbox

Batch usage:

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new awc001 --allow-ai --ai-submission allowed --ai-solve-all --test --submit
```

- `ct new --allow-ai --ai-solve-all`
  - run batch AI generation for all created tasks
- `ct new --allow-ai --ai-solve-all --test`
  - also test and retry failed generations
- `ct new --allow-ai --ai-solve-all --test --submit`
  - also submit
- tasks are processed independently, and failures are recorded and skipped

## Local Test Suite

```bash
uv run pytest -q
```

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

[ai]
default_provider = "openai"
default_model = "gpt-5.4-mini"
output = "ai.main.py"
max_attempts = 1
max_submission_attempts = 1
watch_interval = 2.0
submission_retry_verdicts = ["WA", "TLE", "RE"]
request_timeout = 300

[ai.openai]
api_key_env = "OPENAI_API_KEY"

[ai.ollama]
base_url = "http://localhost:11434"
model = "qwen3-coder:30b"
think = false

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
For reasoning-capable Ollama models that spend too long thinking, set `[ai.ollama] think = false` explicitly and increase `ai.request_timeout` if needed.
