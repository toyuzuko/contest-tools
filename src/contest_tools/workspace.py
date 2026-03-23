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


def find_contest_dir(start: Path) -> Path | None:
    start = start.resolve()
    for candidate in [start, *start.parents]:
        if candidate.parent.name == "contests" and candidate.is_dir():
            return candidate
    return None


def require_contest_dir(start: Path, explicit: str | None) -> Path:
    if explicit is not None:
        contest_dir = Path(explicit).expanduser().resolve()
        if not contest_dir.is_dir():
            raise SystemExit(f"contest directory not found: {contest_dir}")
        if contest_dir.parent.name != "contests":
            raise SystemExit(f"contest directory must live directly under contests/: {contest_dir}")
        return contest_dir
    contest_dir = find_contest_dir(start)
    if contest_dir is None:
        raise SystemExit("failed to locate contest directory; run from contests/<contest>/... or use --contest-dir")
    return contest_dir


def find_task_dir(start: Path) -> Path | None:
    start = start.resolve()
    for candidate in [start, *start.parents]:
        if (
            candidate.is_dir()
            and candidate.parent.parent.name == "contests"
            and candidate.parent.is_dir()
        ):
            return candidate
    return None


def require_task_dir(start: Path, explicit: str | None) -> Path:
    if explicit is not None:
        task_dir = Path(explicit).expanduser().resolve()
        if not task_dir.is_dir():
            raise SystemExit(f"task directory not found: {task_dir}")
        if task_dir.parent.parent.name != "contests":
            raise SystemExit(f"task directory must live under contests/<contest>/: {task_dir}")
        return task_dir
    task_dir = find_task_dir(start)
    if task_dir is None:
        raise SystemExit("failed to locate task directory; run from contests/<contest>/<task>/... or use --task-dir")
    return task_dir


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


def normalize_label(label: str) -> str:
    label = label.strip()
    if not label:
        raise SystemExit("task label must not be empty")
    return label.upper()


def build_generated_metadata(contest_id: str, labels: list[str]) -> dict:
    return build_project_metadata({"id": contest_id}, [build_task_entry(contest_id, label, label) for label in labels])


def build_task_entry(
    contest_id: str,
    label: str,
    path: str,
    *,
    task_id: str | None = None,
    title: str | None = None,
    url: str | None = None,
) -> dict:
    entry = {
        "label": normalize_label(label),
        "directory": {
            "path": path,
            "testdir": "test",
            "submit": "main.py",
        },
    }
    if task_id is not None:
        entry["id"] = task_id
    if title is not None:
        entry["title"] = title
    entry["url"] = url or infer_standard_task_url(contest_id, label)
    return entry


def build_project_metadata(contest: dict, tasks: list[dict], *, ai_policy: dict | None = None) -> dict:
    contest_metadata = {
        "id": contest["id"],
        "source": "contest-tools",
    }
    title = contest.get("title")
    if isinstance(title, str) and title:
        contest_metadata["title"] = title
    url = contest.get("url")
    if isinstance(url, str) and url:
        contest_metadata["url"] = url
    metadata = {
        "contest": contest_metadata,
        "tasks": tasks,
    }
    if ai_policy is not None:
        metadata["ai_policy"] = ai_policy
    return metadata


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_metadata(contest_dir: Path) -> tuple[dict | None, Path | None]:
    cp_path = contest_dir / "contest.cp.json"
    if cp_path.exists():
        return load_json(cp_path), cp_path

    acc_path = contest_dir / "contest.acc.json"
    if acc_path.exists():
        return load_json(acc_path), acc_path

    return None, None


def task_mapping_from_metadata(metadata: dict | None) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if metadata is None:
        return mapping
    for task in metadata.get("tasks", []):
        label = task.get("label")
        directory = task.get("directory", {})
        path = directory.get("path")
        if not isinstance(label, str) or not isinstance(path, str):
            continue
        mapping[normalize_label(label)] = path
    return mapping


def discover_task_mapping(contest_dir: Path) -> dict[str, str]:
    metadata, _ = load_metadata(contest_dir)
    mapping = task_mapping_from_metadata(metadata)
    if mapping:
        return mapping

    inferred: dict[str, str] = {}
    for child in sorted(contest_dir.iterdir()):
        if child.is_dir() and child.name != "test":
            inferred[normalize_label(child.name)] = child.name
    return inferred


def invert_task_mapping(mapping: dict[str, str]) -> dict[str, str]:
    return {path: label for label, path in mapping.items()}


def task_entries_by_label(metadata: dict | None) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    if metadata is None:
        return entries
    for task in metadata.get("tasks", []):
        label = task.get("label")
        if not isinstance(label, str):
            continue
        entries[normalize_label(label)] = task
    return entries


def infer_standard_task_url(contest_id: str, label: str) -> str:
    return f"https://atcoder.jp/contests/{contest_id}/tasks/{contest_id}_{label.lower()}"


def resolve_task_label(contest_dir: Path, task_dir: Path) -> str:
    mapping = discover_task_mapping(contest_dir)
    inverse = invert_task_mapping(mapping)
    relative = task_dir.relative_to(contest_dir).parts[0]
    label = inverse.get(relative)
    if label is not None:
        return label
    return normalize_label(relative)


def resolve_task_url(contest_dir: Path, task_dir: Path) -> str:
    metadata, _ = load_metadata(contest_dir)
    label = resolve_task_label(contest_dir, task_dir)
    task_entry = task_entries_by_label(metadata).get(label)
    if task_entry is not None:
        url = task_entry.get("url")
        if isinstance(url, str) and url:
            return url
    return infer_standard_task_url(contest_dir.name, label)


def upsert_project_metadata(contest_dir: Path, additions: dict[str, str]) -> Path:
    metadata, source_path = load_metadata(contest_dir)
    contest_id = contest_dir.name

    if metadata is None:
        metadata = build_generated_metadata(contest_id, [])
    else:
        metadata = json.loads(json.dumps(metadata))

    contest = metadata.setdefault("contest", {})
    if "id" not in contest:
        contest["id"] = contest_id
    contest["source"] = "contest-tools"
    if source_path is not None:
        contest["imported_from"] = source_path.name

    existing_tasks = metadata.setdefault("tasks", [])
    by_label: dict[str, dict] = {}
    ordered_labels: list[str] = []
    for task in existing_tasks:
        label = task.get("label")
        if not isinstance(label, str):
            continue
        normalized = normalize_label(label)
        by_label[normalized] = task
        ordered_labels.append(normalized)

    for label, path in additions.items():
        if label not in by_label:
            by_label[label] = {
                "label": label,
                "directory": {
                    "path": path,
                    "testdir": "test",
                    "submit": "main.py",
                },
            }
            ordered_labels.append(label)
        else:
            directory = by_label[label].setdefault("directory", {})
            directory.setdefault("path", path)
            directory.setdefault("testdir", "test")
            directory.setdefault("submit", "main.py")

    metadata["tasks"] = [by_label[label] for label in ordered_labels]
    path = contest_dir / "contest.cp.json"
    write_json(path, metadata)
    return path
