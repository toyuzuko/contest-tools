# TODO

## Status Snapshot (2026-03-21)
- [x] Bootstrap the `contest-tools` package and `ct` entry point.
- [x] Keep the tool consumable from `competitive-programming` through `uv`.
- [x] Reuse `oj` for sample download and submission.
- [x] Reuse the existing `cplib` expander instead of reimplementing expansion.
- [x] Support project-owned metadata via `contest.cp.json`.
- [x] Support backward compatibility with `contest.acc.json`.

## Core Workflow
- [x] Implement `ct new <contest>`.
- [x] Implement `ct add <task>`.
- [x] Implement `ct open <task>`.
- [x] Implement `ct fetch [task]`.
- [x] Implement `ct test`.
- [x] Implement `ct expand`.
- [x] Implement `ct submit` as a best-effort wrapper around `oj submit`.
- [x] Implement `ct doctor`.

## Contest Scaffolding
- [x] Create task directories under the existing `contests/<contest>/<task>/` layout.
- [x] Write `main.py` from a configurable template.
- [x] Download sample cases during `ct new`.
- [x] Download sample cases during `ct add` when metadata can resolve the task URL.
- [x] Write `problem.ja.md` and `problem.en.md` during `ct new`.
- [x] Write `problem.ja.md` and `problem.en.md` during `ct add`.
- [x] Refresh statements and samples with `ct fetch`.

## Random Testing
- [x] Keep random-test helpers opt-in instead of always generating them.
- [x] Implement `ct random init`.
- [x] Implement `ct random test`.
- [x] Allow CLI overrides for case count, seed, timeout, verbosity, and stop-on-failure.

## Templates and Configuration
- [x] Move built-in templates out of hard-coded inline strings.
- [x] Support workspace-local overrides through `contest-tools.toml`.
- [ ] Support more template knobs if daily usage proves it necessary.

## Convenience and Diagnostics
- [x] Copy expanded code to the clipboard on macOS when useful.
- [x] Add versioned `main.py` save / list / switch workflow for retry implementations.
- [x] Add optional editor / opener integration to `ct open`.
- [ ] Consider a lightweight `ct info` or `ct task-url` command if shell integration needs it.
- [ ] Consider a `ct random clean` helper if temporary tester files become noisy.

## Submission
- [x] Resolve submit URLs from `contest.cp.json` or `contest.acc.json`.
- [x] Support `--dry-run` for submit command inspection.
- [x] Add `ct auth check/login/import-cookie` helpers around the existing `oj` cookie flow.
- [x] Support workspace-level submit defaults such as PyPy in `contest-tools.toml`.
- [ ] Keep making non-contest submission failure modes clearer.
- [ ] Decide whether language selection needs a stronger repository default than the current `oj`-based guessing.

## Maintenance
- [x] Add focused automated tests for metadata resolution and command behavior.
- [ ] Keep README examples synchronized with the implemented commands.
- [ ] Keep `AGENTS.md` and this checklist aligned with real usage in `competitive-programming`.
