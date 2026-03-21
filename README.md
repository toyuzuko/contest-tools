# contest-tools

Local Python-first workflow tools for this competitive programming setup.

## Scope

This repository is intended to replace the `acc`-shaped orchestration layer while continuing to reuse:

- `oj` for judge-specific behavior and sample testing
- `cplib` and its existing expander

The first implemented commands are:

- `ct new <contest>`
- `ct add <task>`
- `ct open <task>`
- `ct expand`
- `ct test`
- `ct submit`

## Setup

```bash
cd ~/GitHub/contest-tools
uv sync
```

This repository expects the following sibling repositories to exist:

- `~/GitHub/cplib`
- `~/GitHub/online-judge-tools`

## Examples

Create a new ABC contest scaffold in the main workspace:

```bash
uv run ct new abc999 --workspace ~/GitHub/competitive-programming
```

Add or inspect tasks inside an existing contest:

```bash
cd ~/GitHub/competitive-programming/contests/abc999
uv run ct add A B
uv run ct open A
uv run ct open A --file main.py
```

Run tests for the current task directory:

```bash
uv run ct test
uv run ct test main.py -e 1e-6
```

Expand a cplib-based solution for submission:

```bash
uv run ct expand
uv run ct expand main.py --output submit.py
```

Submit from the current task directory:

```bash
uv run ct submit
uv run ct submit --dry-run
uv run ct submit main.py --no-open --wait 0
```

## Notes

- `ct new` defaults to common AtCoder task sets and can be overridden with `--tasks`.
- `ct add` and `ct open` work with `contest.cp.json` and fall back to existing `contest.acc.json`.
- `ct test` copies the tested artifact to the clipboard on macOS when `pbcopy` is available.
- `ct submit` resolves the task URL from `contest.cp.json` or `contest.acc.json`, and falls back to a standard AtCoder URL guess when metadata is missing.
- `ct submit --dry-run` is useful when you want to confirm the resolved URL and file without actually sending a submission.
