# contest-tools

Local Python-first workflow tools for this competitive programming setup.

## Scope

This repository is intended to replace the `acc`-shaped orchestration layer while continuing to reuse:

- `oj` for judge-specific behavior and sample testing
- `cplib` and its existing expander

The first implemented commands are:

- `ct new <contest>`
- `ct expand`
- `ct test`
- `ct submit` (placeholder)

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

## Notes

- `ct new` defaults to common AtCoder task sets and can be overridden with `--tasks`.
- `ct test` copies the tested artifact to the clipboard on macOS when `pbcopy` is available.
- `ct submit` is intentionally not implemented yet; submission remains lower priority than scaffolding, testing, and expansion.
