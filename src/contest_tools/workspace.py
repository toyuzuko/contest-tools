from __future__ import annotations

import json
from pathlib import Path


def find_workspace_root(start: Path) -> Path | None:
    start = start.resolve()
    for candidate in [start, *start.parents]:
        if (candidate / "contests").is_dir():
            return candidate
    return None


def require_workspace_root(start: Path, explicit: str | None) -> Path:
    if explicit is not None:
        root = Path(explicit).expanduser().resolve()
        contests_dir = root / "contests"
        if not contests_dir.is_dir():
            raise SystemExit(f"workspace does not contain contests/: {root}")
        return root
    root = find_workspace_root(start)
    if root is None:
        raise SystemExit("failed to locate workspace root; use --workspace")
    return root


def default_task_labels(contest_id: str) -> list[str]:
    contest_id = contest_id.lower()
    if contest_id.startswith("abc"):
        return list("ABCDEFG")
    if contest_id.startswith("arc"):
        return list("ABCDEF")
    if contest_id.startswith("agc"):
        return list("ABCDEF")
    if contest_id.startswith("practice2"):
        return [chr(ord("A") + i) for i in range(12)]
    if contest_id.startswith("ahc"):
        return ["A"]
    return list("ABCDEFG")


def parse_task_labels(raw: str | None, contest_id: str) -> list[str]:
    if raw is None:
        return default_task_labels(contest_id)
    labels = [part.strip() for part in raw.split(",") if part.strip()]
    if not labels:
        raise SystemExit("--tasks must not be empty")
    return labels


def build_generated_metadata(contest_id: str, labels: list[str]) -> dict:
    return {
        "contest": {
            "id": contest_id,
            "source": "contest-tools",
        },
        "tasks": [
            {
                "label": label,
                "directory": {
                    "path": label,
                    "testdir": "test",
                    "submit": "main.py",
                },
            }
            for label in labels
        ],
    }


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
