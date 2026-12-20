# contest-tools

[日本語版 README](README.ja.md)

**Why we publish this repository and how we use generative AI**

We used generative AI to develop contest-tools. In light of [AtCoder’s rules on generative AI](https://info.atcoder.jp/entry/llm-rules-en), our main reason for publishing this repository is to let anyone verify which code was publicly available before a contest began.

AI features that generate solutions or test code are off by default. Check the current rules of your contest before using them.

A Python 3.11 CLI for preparing AtCoder tasks, editing solutions, testing, submitting and reviewing results. It uses [online-judge-tools](https://github.com/online-judge-tools/oj) for judge interactions and [cplib](https://github.com/toyuzuko/cplib) for expansion and random testing.

## Setup

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/) on macOS or Linux. Start in any parent directory. **Keep cplib next to contest-tools** for its expander script and supporting files. uv installs the published version of `oj`.

On Ubuntu, `uv sync` builds dependencies from source when wheels for your PyPy version are unavailable. For `lxml`, run `sudo apt-get update && sudo apt-get install build-essential libxml2-dev libxslt1-dev zlib1g-dev`. If `rpds-py` also builds from source, install the latest stable [Rust and Cargo](https://rustup.rs/).

```bash
git clone https://github.com/toyuzuko/cplib.git
git clone https://github.com/toyuzuko/contest-tools.git
cd contest-tools
uv sync --locked
source .venv/bin/activate
mkdir -p ../competitive-programming
cp -n contest-tools.example.toml ../competitive-programming/contest-tools.toml
cd ../competitive-programming
ct doctor
```

Use any directory for your solutions in place of `competitive-programming`. The copy command preserves existing settings. In a new terminal, run `source ../contest-tools/.venv/bin/activate` from this example workspace to use `ct`. The default interpreter is PyPy 3.11. For CPython 3.11, use `uv sync --locked --python cpython@3.11`.

- The [example configuration](contest-tools.example.toml) asks for confirmation before submission. AI solution generation defaults to off. Use environment variables for keys and add `contest-tools.toml`, `.env`, `cookie.jar`, `.ct-submit/`, `.ct-main/`, `.ct-ahc/` and `.ct-local/` to your **workspace's** Git ignore file too. Use trusted configurations only. They can specify executables and API endpoints.
- macOS uses `open` and `pbcopy`. Linux desktops use `xdg-open`, with `--reveal` opening the parent folder. Clipboard copying is skipped when `pbcopy` is unavailable. VS Code integration requires the `code` launcher. Use WSL on Windows.
- For a custom expander, point `CPLIB_EXPANDER` to its executable and set `cplib_source_url` under `[submit]` to the public HTTPS URL it emits. The preflight check verifies the URL. Your expander supplies the attribution.
- Run `uv run --locked pytest -q` from `contest-tools/` for development. CI runs the tests against public dependencies and checks for secrets with Gitleaks.

## Working from the workspace root

Run `ct new abc999` from `competitive-programming/` to create `contests/abc999/` by default. Open an existing task from the same directory with `ct open abc999/A --code`.

### Interactive mode

Start `ct shell --code` at the workspace root to edit in VS Code and test in one terminal. The alias `ct interactive` also works. The prompt shows the selected contest and task.

```text
ct[workspace]> new abc999
ct[abc999]> tasks
ct[abc999]> edit A
ct[abc999/A]> test --no-expand
ct[abc999/A]> test --submit --submit-dry-run
ct[abc999/A]> edit B
ct[abc999/B]> test
ct[abc999/B]> exit
```

Save your changes before running `test`. The example previews the submission. Use `test --submit` to submit after passing the tests.

- Start with `ct shell abc999` or `ct shell abc999/A --code` for an existing contest or task. Without a target the shell uses the launch directory.
- Select a contest or task with `use abc999` or `use abc999/A`. List tasks with `tasks` or select one without launching an editor with `task B`.
- `edit [LABEL]` opens `main.py`. You can start the shell with a configured layout such as `--layout nvim_solve` instead of `--code`. Otherwise, edit tries `open.default_layout`, `VISUAL`, `EDITOR`, then `vi`.
- Successful commands like `open A --code` and `switch B --layout vscode` also select the target. Plain `open` prints the path if no launcher or layout is configured.
- Run regular commands such as `fetch`, `test`, `random test`, `main save`, `expand` and `submit --dry-run` without the `ct` prefix. Relative paths use the selected directory.
- Use `pwd` to check the directory, `help` or `help test` for usage and `exit` or Ctrl+D to leave. Failed tests keep the session running. The parent terminal stays in its original directory.

### Contest storage

Set the destination in the workspace's `contest-tools.toml`.

```toml
[workspace]
contests_dir = "practice/atcoder"
```

With this configuration, `ct new abc999` creates `practice/atcoder/abc999/`. Relative paths use the directory containing the configuration file. Set `"."` to create contests directly in that directory. For a fresh workspace, create `contest-tools.toml` or use `ct new abc999 --workspace /path/to/workspace`.

Existing contests stay in place. Lookup by ID prefers the configured directory and falls back to `contests/`. Absolute paths and `~/` also work. For contests created outside the workspace, `ct new` records the relative path back to the workspace as `workspace_root` in `contest.cp.json` so commands run there can find the same settings.

## Contest safety and local practice

`ct shell abc999` defaults to contest mode and displays the clock and AI state. Type `a` or `b` to edit a task, `t` to test, `tn` to skip expansion, `r` for random tests, `ls` for tasks, `i` for info, and `q` to quit. Use `edit R` for reserved letters. Tab completes commands and task labels. Type submission commands in full.

- `ct info` displays the schedule saved by `new`. For older contests run `ct info --contest abc323 --refresh` once. This updates `contest.cp.json` and leaves legacy metadata untouched. `ct board` shows local test results, attempts, latest verdicts and solved count. Use `ct status` or `ct watch` to refresh verdicts.
- `ct check` runs submission checks locally, expanding when needed. Use the same expansion options as for submission. It shows the task URL, artifact hash, test state, AI markers, duplicates and cplib attribution. Submission repeats these checks, rejects changed or failed results, URL mismatches and duplicates, warns on missing results and sends a frozen copy to oj.
- Direct VS Code launches through open, edit and switch request the [VS Code profile](https://code.visualstudio.com/docs/configure/command-line) `AtCoder Contest` and disable known Copilot, Copilot Chat, Continue, Claude Code and Codex extensions. Install only needed tools such as Python and Pylance in this profile. Verify AI is disabled, especially with wrappers, other editors or existing windows. `ct open abc323/A --practice` uses normal settings for past contests.

### AI boundaries

Selecting a provider or passing `--allow-ai` alone cannot enable generation. Switching contests resets the mode. Use the same flags on standalone commands.

- `ct shell abc323 --practice` requires a verified past contest. Explicit `ai_policy.execution` values of `forbidden` and `unknown` block generation. Generation still requires `ai solve --allow-ai` and confirmation.
- `ct shell CONTEST_ID --ai-contest` requires an active window and explicit permission under the specific contest rules. Record `"execution": "allowed"` and nonempty `"notes"` in `contest.cp.json` under `ai_policy` after verification. The equivalent new options are `--ai-execution` and `--ai-notes`. Submission requires separate approval and `"submission": "allowed"`. Ordinary submit and test with submit reject detected generated solutions.
- Do not generate solutions during [ABC, ARC, AGC](https://info.atcoder.jp/entry/llm-rules-ja) or [short AHC](https://info.atcoder.jp/entry/short-ahc-llm-rules-ja). For a [two-division long AHC](https://info.atcoder.jp/entry/long-ahc-llm-rules-ja), select With AI **before any AI use**. Only then record `"long_ahc_with_ai_registered": true` in `ai_policy`. Recognized AHC events require this additional record.

Checks rely on the local clock and metadata. Verify rules, registration, publication dates and attribution manually. Filenames, headers and saved hashes cannot identify all edited or external AI output.

### Local commands

| Command | Use |
| --- | --- |
| `ct test --on-save [--no-expand]` | Repeat local tests on save without copying or submitting. Stop with Ctrl+C. |
| `ct case add` | End each input and expected output block with a line containing only a dot, or use `--input in.txt --expected out.txt`. |
| `ct case list`, `ct case run 1`, `ct case delete 1` | Manage custom pairs in `test/custom-001.in` and `.out`. |
| `ct test --samples-only`, `ct test --custom-only` | Select one suite. The default runs both. |
| `ct random test --cases 100 --seed 42` | Archive standard cplib failure logs. Use `ct random replay 1` or `ct random promote 1` to rerun a batch input or save a custom case. |
| `ct random shrink 1` | Try removing lines and reducing integers. Requires `generator.is_valid_input(data)` and `naive.solve(data)`. Replay and promote prefer the reduced failure. The original is retained. |
| `ct bench main.py alternative.py --repeat 10` | Compare available PyPy and CPython wall times including startup, and peak RSS where available. Defaults to main.py. Use test for correctness. |
| `ct history`, `ct history diff 2 3`, `ct history restore 2` | Use task-local submission numbers. Restore archives the current solution before recovering the original source. |
| `ct retry`, `ct diff [NAME]` | Archive and restart from the template, compare with a saved solution. |
| `ct review`, `ct stats`, `ct pick` | List unsolved tasks, show solve rate and time between submissions, pick an unsolved task. |
| `ct tag dp graph`, `ct note "try again"` | Replace tags or append to notes.md. Omit arguments to read. Clear tags with `--clear`. |
| `ct virtual --minutes 100` | Start a local timer. Generation is blocked and the board uses only new results while active. Use `ct virtual status` or `ct virtual stop`. |

Retry, diff, review, stats, pick, tag, note and starting virtual contests require a past contest. Board, info, review, stats, pick and virtual accept `--contest abc323` from the workspace root. Local records live under Git-ignored `.ct-local/` directories.

## Commands

### `ct new`

- `ct new <contest>`
  - create a contest scaffold
  - downloads sample cases by default
  - writes `problem.ja.md` and `problem.en.md` by default
  - uses common AtCoder task sets by default and can be overridden with `--tasks`
- Page fetches and sample downloads to the same host are spaced at least one second apart (also for `ct add` and `ct fetch`). HTTP 429 triggers up to four retries with waits of 5, 10, 20, and 40 seconds; page fetches wait longer if `Retry-After` requests it.
- `--no-tests`
  - skip sample download
- `--no-statements`
  - skip statement markdown generation
- `--ai-submission allowed --ai-notes "..."`
  - write `ai_policy` into the generated `contest.cp.json`
- `--practice --allow-ai --ai-solve-all`
  - run batch AI generation for every created task
- `--practice --allow-ai --ai-solve-all --test`
  - also run sample tests and retry-on-failure regeneration
- `--practice --allow-ai --ai-solve-all --test --submit`
  - also submit
  - requires `--ai-submission allowed` and the `SUBMIT-AI-TO-ATCODER` confirmation phrase
- in batch mode, failed tasks are recorded and skipped, and the run continues with the rest

### `ct add`

- `ct add <task>...`
  - add task directories inside an existing contest
- `ct add`, `ct fetch`, and `ct open`
  - use `contest.cp.json` when present and fall back to `contest.acc.json`

### `ct fetch`

- `ct fetch [task]...`
  - refresh statements and/or sample cases

A failed download keeps the existing samples. Refresh only replaces numbered `sample-*.in` and `sample-*.out` files. An explicit no-samples result from oj clears stale numbered samples.

### `ct open`

- `ct open <task>`
  - print the resolved task path or file path
- `--open`, `--reveal`, `--code`
  - open with the system application, reveal the location or launch VS Code
- `--layout NAME`
  - run a configured editor layout from `contest-tools.toml`

#### VS Code and other editors

With the [VS Code CLI](https://code.visualstudio.com/docs/configure/command-line) on PATH, open a folder or file from anywhere in the workspace. An explicit `--code` overrides the default layout.

```bash
ct open abc999/A --code
ct open abc999/A --file main.py --code
```

To open the statement and solution together, add these tables to the workspace's `contest-tools.toml`. The switch command reuses the last active window.

```toml
[open.layouts.vscode]
command = ["code", "--new-window", "{task_dir}", "{problem_ja_md}", "{main_py}"]
print_path = false

[switch.layouts.vscode]
command = ["code", "--reuse-window", "{problem_ja_md}", "{main_py}"]
```

```bash
ct open abc999/A --layout vscode
ct switch abc999/B --layout vscode
```

To make these layouts the defaults, set `default_layout = "vscode"` under both `[open]` and `[switch]`. For another editor, set its executable and arguments in `command`. For example, set `command = ["vim", "-O", "{problem_ja_md}", "{main_py}"]` under `[open.layouts.vim]` and use `--layout vim` for vertical splits.

### `ct ahc run`

- `ct ahc run`
  - run all inputs under `tools/in` for AHC-style tasks
  - expects the official `tools/` bundle to be unpacked under the task directory
  - builds or reuses the local `vis` binary and aggregates results into `.ct-ahc/`
- With `--task-dir`, relative script paths, scoring and submission targets use the selected task directory.

- `ct ahc run --parallel`
- `ct ahc run --parallel 8`
  - run AHC inputs concurrently; `--parallel` alone auto-selects a worker count
- `ct ahc run --objective minimize`
  - switch best/worst reporting from maximize to minimize
- `ct ahc run --columns case,score,elapsed,temp,iter`
  - show extra metrics captured from standard error
  - print lines such as `ct-ahc: temp=1.25 iter=7` from `main.py`
- `ct ahc run --web-visualizer-url https://img.atcoder.jp/...`
  - save a browser-friendly flat output directory under `.ct-ahc/.../web-vis/outputs`
  - this matches the documented `Select File` flow of the web visualizer
- `ct ahc run --web-visualizer-url https://img.atcoder.jp/... --open-web-visualizer`
  - also open the visualizer URL in the default browser
- AHC batch artifacts
  - each run writes per-case outputs, visualizer logs, and `summary.json` under `.ct-ahc/runs/...`
  - `.ct-ahc/latest.json` points to the latest batch summary

### `ct test`

- `ct test`
  - run sample tests with `oj`
- `ct test --submit`
  - automatically call `ct submit` after all samples pass
- `ct test --submit --watch`
  - wait for the final result after auto-submit
- `ct test -e 1e-6`
  - pass through to `oj test -e` so answers are accepted when the absolute or relative error is within the given tolerance
- `ct test --judge-command ./spj.py`
  - pass through to `oj test --judge-command` for special-judge-based checking
  - `spj.py` should be an executable script that accepts `input.txt actual-output.txt expected-output.txt`
  - this is different from the `judge.py` generated by `random init`, so a separate name is recommended
- `ct test --interactive-judge "python3 interactive_judge.py"`
  - use `oj test-reactive` to connect your solution to an interactive judge over standard I/O
  - this is different from a special judge
  - it cannot be combined with `--judge-command` or `--error`
- `ct test --ahc`
  - compatibility alias for the older AHC batch flow
  - prefer `ct ahc run` for new AHC work
- if `cplib` expansion is needed
  - test the expanded artifact such as `submit.py`
  - reuse the tested expanded artifact for auto-submit
- on macOS with `pbcopy`
  - copy the tested code with a tool credit to the clipboard

`ct expand`, clipboard copies and `ct submit` include `# Tool: https://github.com/toyuzuko/contest-tools` at the top, after any shebang and encoding declaration. Expansion retains the separate `cplib` credit. The original `main.py` stays unchanged. The comment identifies the tool used to prepare the submission. It does not indicate whether AI generated the solution. When contest rules require prior publication, verify that others can access the code and its publication date.

#### Expansion options

```bash
ct test --no-expand
ct test --include-original
ct test --strip-comments
ct test --include-original --strip-comments
```

- `--no-expand` tests the original script without creating or updating `submit.py`. Clipboard copies include the tool credit and the unexpanded code. Add `--no-copy` to skip the clipboard.
- `--include-original` includes the entire original source as comments at the top of the expanded file.
- `--strip-comments` removes comments, docstrings and standalone string literals from the expanded body. It keeps the header and any source included by `--include-original`.

All three options also work with `ct test --ahc` and `ct ahc run`. The two formatting options also work with `ct expand` and `ct submit` and only apply during `cplib` expansion. You cannot combine `--no-expand` with the formatting options or, for scripts importing `cplib`, with `--submit`.

### `ct submit`

- `ct submit`
  - best-effort wrapper around `oj submit`
- `ct submit --dry-run`
  - resolve the target and print the command without submitting
- `ct submit --watch`
  - wait for the final result after submitting
- resolves the task URL from metadata when possible, then falls back to the standard AtCoder URL pattern
- saves the latest detected submission URL under `.ct-submit/latest.json` when possible

With `--watch`, AC returns 0 and other final verdicts return 1, including after automatic submission. If oj does not report the current submission URL, watching and retries stop. Check AtCoder before resubmitting.

### `ct status`

- `ct status`
  - show the latest saved submission status once
- uses `.ct-submit/latest.json` by default, or `--url`

### `ct watch`

- `ct watch`
  - poll the latest saved submission until it finishes
- uses `.ct-submit/latest.json` by default, or `--url`

### `ct expand`

- `ct expand`
  - expand `cplib` imports into `submit.py`
  - uses `cplib/expander.sh`, with support for the legacy `cplib/expander/cplib-expander.sh`; set `CPLIB_EXPANDER` to override the script path

Set `CPLIB_EXPANDER` to an executable file. Relative paths resolve from the directory where you start `ct`.

### `ct random`

- `ct random init`
  - create random-test helper files on demand
- `ct random test`
  - read `tester.py` CONFIG and call cplib’s `Tester.run_report` with CLI overrides
- `ct random` is opt-in

```bash
ct random test --solution alternative.py --cases 50 --seeds 1,2,3 --log-format both
ct random test --mode stress --cases 10 --seed 42
ct random test --case-seed 123
ct random replay 1
ct random shrink 1
ct random promote 1
```

`--mode random` uses the reference solver. `--mode cases` runs files in `cases/`. Stress mode calls `generate_max_testcase()` when present and falls back to `generate_testcase()`. Stress runs without a validator and timing-only `ct bench` runs show `UNCHECKED`. Set helper time limits in seconds with `--generator-timeout`, `--reference-timeout` or `--judge-timeout`. Shrinking requires `generator.is_valid_input`, `naive.solve` and expected output. Interactive failures support replay only. Run custom launchers directly with `ct random test my_tester.py` without overrides.

### `ct main`

- `ct main new`
  - create a fresh `main.py`, optionally saving the current one first
- `ct main save [name]`
  - archive the current `main.py`
- `ct main list`
  - list the current `main.py` and saved implementations
- `ct main delete <selector>`
  - delete one saved implementation
- `ct main purge`
  - delete all saved implementations
- `ct main use <selector>`
  - switch `main.py` to a saved implementation
- saved implementations live under `.ct-main/` inside each task directory
- `ct main new` and `ct main use` accept `--save-current ask|always|never`

### `ct auth`

- `ct auth check`
  - check whether `oj` can access AtCoder with the current cookie
- `ct auth login`
  - run browser-based `oj login` by default
- `ct auth import-cookie`
  - import browser session cookie into `oj` via `aclogin`
- contest metadata and statement fetch reuse the same `oj` cookie jar when available
- `CONTEST_TOOLS_COOKIE_PATH` can override the cookie jar path

### `ct doctor`

- `ct doctor`
  - check workspace, `cplib`, `oj`, expander, and template configuration

### Local cplib tests

Plain `ct test` still uses `oj`. Use `--backend cplib` or the options below to select the sibling cplib checkout with `Tester.run_report` and `tools.benchmark`. Download and submission still use `oj`.

```bash
ct test --backend cplib --samples-only
ct test --compare unordered_lines
ct test --compare numeric --abs-tol 1e-6 --rel-tol 1e-6
ct test --judge judge.py --judge-timeout 3
ct test --interactive --cases 100 --seed 42
```

- Compare `test/*.in` and paired outputs using `tokens` (default), `exact`, `numeric`, `unordered_tokens`, `unordered_lines` or `custom`. Unordered comparisons preserve multiplicity. Use a checker for constructions with distinct valid solutions.
- `--judge FILE` selects a Python module with `is_accepted(input_data, output, expected)`. Without an expected output, supply `is_valid(input_data, output)`. An `UNCHECKED` result fails both `ct test` and preflight.
- `--interactive` loads `InteractiveJudge` from `interactive_judge.py` or `judge.py`. Provide an initial string `init_input`, a method `next_input(line)` returning a string, and flags `finished` and `accepted`. Optional `query_count` and `query_limit` enable query statistics and `QLE`. For standalone executables use the existing oj flags `--interactive-judge` or `--judge-command`.
- For interactive and random runs, `--seeds 1,2,3` runs the requested count per seed. `--case-seed 123` selects a single independent case. See `.ct-local/failures/<number>/dialogue.json` for recorded exchanges. `ct random replay 1` reruns the interaction from its seed.

### Special judges for multiple valid outputs

To keep an existing solution, open a finished contest with `ct shell abc488 --practice` and enter these commands one at a time.

```text
task B
ai judge --allow-ai
test ai.main.py --no-copy
```

Confirm generation with `ALLOW-AI-CODEGEN`. Outside the shell, run `ct ai judge --practice --allow-ai` and `ct test ai.main.py --practice --no-copy` in the task directory. Neither command submits.

- `ai judge` generates `spj.py` using the statement alone. Replacing an existing checker requires `--force`. Failed validation preserves the old file.
- After static checks, the checker must accept official sample answers and recognized documented alternatives, and reject malformed output and extra tokens. Each checker invocation has a five-second timeout. These probes cannot establish correctness. Generated code does not run in a full sandbox.
- `ct test` automatically uses the validated checker recorded in `.ct-local/judge.json` and stops if the checker, statements or samples changed. Use `--no-auto-judge` to skip it. Explicit `--judge-command`, `--interactive-judge` and `--error` take priority. Testing never contacts an AI provider. AI-generated files still require an authorized mode.

The offline Japanese and English statement scan flags likely multiple-output mismatches as `JUDGE_REQUIRED`. During `ct ai solve --test`, including batch runs, a special-judge directive triggers immediate checker preparation. Otherwise, on an ordinary local WA, the verification model receives the statement and the tail of the test log to classify the output specification before rewriting the solution.

- **YES** generates and validates a checker, then retests the same solution without using another solution attempt.
- **NO** keeps the normal comparator and allows a solution retry within the configured budget.
- **UNKNOWN**, invalid responses or a NO conflicting with statement hints stop with `JUDGE_UNCERTAIN` and preserve the solution.

Rejection by a verified checker allows solution retries. Failed checker validation, crashes and timeouts report `JUDGE_ERROR`. Use `ct board` to inspect recent local results. This diagnostic does not reinterpret official submission verdicts.

### Independent test helpers

Choose the appropriate commands inside a finished practice task. In `ct shell abc488/B --practice`, omit the leading `ct` and `--practice`. Confirm each generation with `ALLOW-AI-CODEGEN`.

```bash
ct ai judge --interactive --practice --allow-ai
ct ai tester --practice --allow-ai
ct ai solve --test --practice --allow-ai --random-cases 30 --seeds 0,1,2
ct ai solve --all --test --practice --allow-ai --interactive-cases 20 --judge-provider omlx --judge-model MODEL
```

- `ai tester` generates `generator.py` and `naive.py` and supplies missing `tester.py` and `judge.py` templates. Use `ai generator` or `ai naive` individually. Replacement requires `--force`. Smoke checks exercise generated inputs and validators, small samples for reference solvers, and malformed queries for interactive judges. These checks cannot prove correctness or fully sandbox generated code.
- `ai solve --test` uses statement cues and generated directives for tolerance, unordered comparisons, special judging or interaction. `--random-cases N` adds differential tests after samples and generates missing helpers. Existing implementations are reused. Edit stock placeholders first or replace them explicitly. Interactive tasks use `--interactive-cases`, then `--random-cases`, then one case. The same options apply to `new --ai-solve-all --test`.
- Set `judge_provider` and `judge_model` under `[ai]` to override the solver model for diagnosis and helper generation. Override them per solve with `--judge-provider` and `--judge-model`, or with `--provider` and `--model` on standalone helper commands. The checker prompt omits solution code. Diagnosis and retries can send test input, output and error details.
- `GENERATOR_ERROR`, `REFERENCE_ERROR` and `JUDGE_ERROR` preserve the solution. Only the failing, unmodified generated helper is eligible for regeneration within `[ai].max_attempts`. Manual helpers are preserved. Ordinary tests, replays and benchmarks make no provider calls. Running generated files still requires a permitted mode.

## AI Solution Generation

Use AI features only in contests where AI use is explicitly allowed.

Single-task usage:

```bash
cd contests/awc001/A
ct ai solve --practice --allow-ai
ct ai solve --practice --allow-ai --test
ct ai solve --practice --allow-ai --test --submit --allow-ai-submit --submit-dry-run
ct ai solve --practice --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
```

To run the same flow for an existing contest from the contest root:

```bash
cd contests/awc001
ct ai solve --all --practice --allow-ai --test
ct ai solve --all --practice --allow-ai --test --parallel
ct ai solve --all --practice --allow-ai --test --parallel 4
ct ai solve --all --practice --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
```

Main behavior:

- `ct ai solve` writes `ai.main.py` by default and does not overwrite `main.py`
- generated `ai.main.py` files include a safe metadata header with provider, model, contest, task, and generation timestamp
- when the AI returns a `ct-ai-test` block, it is stored after the metadata header separated by `#--------------------------------------------`
- `ct ai solve` reads `problem.en.md` first and falls back to `problem.ja.md`
- `--allow-ai` is always required, plus the `ALLOW-AI-CODEGEN` confirmation phrase
- `--allow-ai-submit` is required for submission
- submission also requires `contest.cp.json` with `ai_policy.submission = "allowed"` and the `SUBMIT-AI-TO-ATCODER` confirmation phrase
- sample-test failures are fed back into the next prompt for regeneration
- `ct-ai-test` with `mode: float` makes auto-test use the declared floating-point tolerance
- `ct-ai-test` with `mode: special_judge` or `mode: interactive` triggers generation of `spj.py` or `interactive_judge.py` before auto-test
- safety-check failures such as banned imports are also fed back for regeneration
- Ollama timeout can feed partial output and timeout information back into the next prompt
- `--watch --retry-on-verdict` waits for the final verdict and retries on verdicts listed in `ai.submission_retry_verdicts`
- generated code is checked with a lightweight static safety filter; this is a guardrail, not a full sandbox
- `ct ai solve --all` runs the same batch AI flow for every existing task when executed from the contest root
- `--parallel` enables concurrent task processing for batch AI runs; `--parallel` alone auto-selects a worker count, and `--parallel N` uses up to `N` workers
- Ollama usually benefits little from `--parallel`, but remote providers such as OpenAI can make better use of it

Batch usage:

```bash
ct new awc001 --practice --allow-ai --ai-submission allowed --ai-solve-all --test --submit
ct new awc001 --practice --allow-ai --ai-solve-all --parallel
```

- `ct new --practice --allow-ai --ai-solve-all`
  - run batch AI generation for all created tasks
- `ct new --practice --allow-ai --ai-solve-all --test`
  - also test and retry failed generations
- `ct new --practice --allow-ai --ai-solve-all --test --submit`
  - also submit
- `ct ai solve --all --practice --allow-ai`
  - run batch AI generation for all existing tasks from the contest root
- `ct ai solve --all --practice --allow-ai --test`
  - also run sample tests and retry-on-failure regeneration
- `ct ai solve --all --practice --allow-ai --test --submit --allow-ai-submit`
  - also submit
- tasks are processed independently, and failures are recorded and skipped
- `--parallel` is available for both `ct new --ai-solve-all` and `ct ai solve --all`

### Switching between Ollama and oMLX

Check the active provider and model offline with `ct ai current`. Run `ct ai models` to request only the model list from that provider, or `ct ai models --provider ollama` to query a different one. Results can include models unsuitable for code generation, such as embedding models.

In `ct shell`, these commands change the session without editing the configuration file.

| Command | Action |
|---|---|
| `ai current` | Show the active provider and model |
| `ai use` | Choose a provider and model by number or name. Press Enter to cancel |
| `ai use ollama` | Use the configured Ollama model |
| `ai use omlx MODEL_ID` | Specify a model directly |
| `ai use reset` | Restore workspace settings |

You can also start with `ct shell --provider omlx --model MODEL_ID`. The selection applies to `ai solve`, `ai solve --all` and `new --ai-solve-all` until the session ends. Command-level `--provider` and `--model` flags override it for one invocation. Generating solutions still requires `--allow-ai` and confirmation.

Add this table to the workspace's `contest-tools.toml`. Use the server's port and a model ID from [oMLX's `GET /v1/models`](https://github.com/jundot/omlx#api-compatibility). Set the `OMLX_API_KEY` environment variable if authentication is enabled.

```toml
[ai.omlx]
base_url = "http://127.0.0.1:8000/v1"
model = "YOUR_MODEL_ID"
api_key_env = "OMLX_API_KEY"
```

Run single tasks from the task directory, `--all` from the contest directory, or `new` from the workspace.

```bash
ct ai solve --practice --allow-ai --provider omlx --test
ct ai solve --practice --allow-ai --provider ollama --model qwen3-coder:30b --test
ct ai solve --all --practice --allow-ai --provider omlx --test
ct new awc001 --practice --allow-ai --ai-solve-all --provider omlx --test
```

Set `default_provider = "omlx"` in `[ai]` to make it the default. Model selection prefers `--model`, then `[ai.<provider>].model`, then `[ai].default_model`. When a default provider is configured, its default model only applies to that provider.

## Local Test Suite

```bash
uv run --locked pytest -q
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
yes = false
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

[ai.omlx]
base_url = "http://localhost:8000/v1"
model = "YOUR_MODEL_ID"
api_key_env = "OMLX_API_KEY"

[ai.ollama]
base_url = "http://localhost:11434"
model = "qwen3-coder:30b"
think = false

[open.layouts.nvim_task]
command = [
  "nvim",
  "-c", "edit {problem_ja_md}",
  "-c", "vsplit {main_py}",
  "-c", "wincmd l",
  "-c", "belowright 15split",
  "-c", "terminal",
  "-c", "startinsert",
]
print_path = false

[switch]
default_layout = "nvim_task"

[switch.layouts.nvim_task]
command = [
  "nvr",
  "--servername", "{env:NVIM}",
  "-cc", "tabonly",
  "-cc", "tcd {task_dir}",
  "-cc", "edit {problem_ja_md}",
  "-cc", "vsplit {main_py}",
  "-cc", "wincmd l",
  "-cc", "belowright 15split",
  "-cc", "terminal",
  "-cc", "startinsert",
]
```

Paths are resolved relative to the workspace root. Individual keys override files inside `templates.directory`.
Submit defaults from `[submit]` are used by both `ct submit` and `ct test --submit`, and explicit CLI flags override the config.
`open.default_layout` and `switch.default_layout` let you omit `--layout` for those commands.
Open and switch layout commands are string arrays. Available placeholders include `{contest_dir}`, `{task_dir}`, `{target}`, `{main_py}`, `{problem_ja_md}`, `{problem_en_md}`, `{submit_py}`, `{generator_py}`, `{judge_py}`, `{naive_py}`, `{tester_py}`, `{nvim_server}`, and `{env:VAR_NAME}`.
`ct switch [contest/]label --layout NAME` is intended for reusing an existing editor session. For Neovim terminals, prefer `{env:NVIM}`. `{nvim_server}` is kept as a compatibility alias for the current `$NVIM` value.
For oMLX, set `ai.default_provider = "omlx"`. `[ai.omlx] api_key` accepts a key directly; when empty, `OMLX_API_KEY` is used if set.

For reasoning-capable Ollama models that spend too long thinking, set `[ai.ollama] think = false` explicitly and increase `ai.request_timeout` if needed.

## AI prompts

[Default prompts and customization / デフォルトとカスタマイズ](docs/ai-prompts.md)

## Before committing

Install the [Gitleaks CLI](https://github.com/gitleaks/gitleaks) and run `gitleaks git --staged --redact` from the repository root to check staged changes. To opt into automatic checks, review any existing hooks before running `git config --local core.hooksPath .githooks`. CI scans run after a push.

## License

contest-tools is distributed under the [MIT License](LICENSE). Dependencies and problem statements have their own terms.
