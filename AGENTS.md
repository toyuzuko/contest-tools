# Repository Guidelines

## Purpose
- This repository owns the Python-first replacement for the old `acc`-shaped workflow.
- It is intentionally thin: keep judge interaction in `oj` and keep code expansion in `cplib`.
- Workspaces contain `contest-tools.toml` or a `contests/` directory.

## Scope
- Implement short contest-oriented commands such as:
  - `ct new`
  - `ct add`
  - `ct fetch`
  - `ct open`
  - `ct random`
  - `ct test`
  - `ct expand`
  - `ct submit`
  - `ct doctor`
- Preserve compatibility with the existing `contests/<contest>/<task>/` layout.
- Read old `contest.acc.json` files when useful, but prefer project-owned metadata in `contest.cp.json`.

## Non-Goals
- Do not reimplement `oj` as a library rewrite.
- Do not grow this repository into a full AtCoder client.
- Do not let submission edge cases block local workflow improvements.

## External Dependencies
- Keep a checkout of `cplib` at `../cplib` for its Python modules and expander.
- Use the published `online-judge-tools` package. Keep local overrides in the consuming workspace.
- Keep credentials and local workspace state out of Git. Use `contest-tools.example.toml` for examples.

## Current Design
- `ct new` fetches contest metadata, creates task directories, downloads samples, and writes `problem.ja.md` / `problem.en.md`.
- `ct add` adds task scaffolds inside an existing contest and can also fetch statements and samples.
- `ct fetch` refreshes statements and/or samples for a task or contest.
- `ct main` manages saved `main.py` implementations for retrying or revisiting problems later.
- `ct random init` expands random-test helpers only when requested.
- `ct random test` runs `tester.py` and may override tester settings from the CLI.
- `ct test` and `ct submit` expand `cplib` imports before use when needed.
- `ct doctor` verifies that the local environment is usable before contest work starts.

## Implementation Advice
- Prefer small subprocess wrappers over site-package patching.
- Keep commands predictable from the current working directory.
- Use explicit metadata and file generation rules rather than hidden heuristics where possible.
- Make refresh-style commands idempotent.
- Favor macOS-friendly defaults when they save time locally, but keep degradation graceful on other systems.

## Metadata Policy
- `contest.cp.json` is the owned format for this repository.
- `contest.acc.json` is read-only compatibility input.
- Keep URLs, labels, titles, and directory mappings in metadata when available.

## Next Direction
- Improve convenience around opening files or statements from `ct open`.
- Consider browser/editor helpers only if they remain optional and predictable.
- Add more environment diagnostics only when they reduce real setup friction.
- Keep daily commands fast enough for live contest use.
