from __future__ import annotations

import json
from pathlib import Path

from contest_tools.templates import CONFIG_FILE_NAME, load_contests_dir


def find_workspace_root(start: Path) -> Path | None:
    start = start.resolve()
    fallback = None
    for candidate in (start, *start.parents):
        if (candidate / CONFIG_FILE_NAME).is_file():
            return candidate
        if fallback is None and (candidate / "contests").is_dir():
            fallback = candidate
        # An external contest cannot find its workspace by walking up the tree.
        metadata_path = candidate / "contest.cp.json"
        if metadata_path.is_file():
            link = load_json(metadata_path).get("workspace_root")
            if isinstance(link, str):
                root = (candidate / link).resolve()
                if (root / CONFIG_FILE_NAME).is_file() and load_contests_dir(root) == candidate.parent:
                    return root
    return fallback


def require_workspace_root(start: Path, explicit: str | None) -> Path:
    if explicit is not None:
        root = Path(explicit).expanduser().resolve()
        if not root.is_dir():
            raise SystemExit(f"workspace directory not found: {root}")
        return root
    root = find_workspace_root(start)
    if root is None:
        raise SystemExit("failed to locate workspace root; use --workspace or create contest-tools.toml")
    return root


def contest_path(root: Path, contest_id: str, *, for_new: bool = False) -> Path:
    if not contest_id or contest_id in {".", ".."} or Path(contest_id).name != contest_id:
        raise SystemExit(f"invalid contest id: {contest_id}")
    path = load_contests_dir(root) / contest_id
    if for_new or path.is_dir():
        return path
    legacy = root / "contests" / contest_id
    if legacy.is_dir():
        return legacy
    raise SystemExit(f"contest directory not found: {path}")


def find_contest_dir(start: Path) -> Path | None:
    start = start.resolve()
    root = find_workspace_root(start)
    if root is None:
        return None
    configured = load_contests_dir(root)
    legacy = root / "contests"
    # Prefer the more specific base when one path contains the other.
    for base in sorted({configured, legacy}, key=lambda path: len(path.parts), reverse=True):
        if start.is_relative_to(base):
            parts = start.relative_to(base).parts
            if not parts:
                return None
            contest = base / parts[0]
            if configured.is_relative_to(contest) or root.is_relative_to(contest):
                return None
            return contest if contest.is_dir() else None
    return None


def require_contest_dir(start: Path, explicit: str | None) -> Path:
    path = Path(explicit).expanduser().resolve() if explicit is not None else start
    contest_dir = find_contest_dir(path)
    if contest_dir is None or (explicit is not None and path != contest_dir):
        raise SystemExit(f"failed to locate contest directory at {path}; run inside a contest or use --contest-dir")
    return contest_dir


def find_task_dir(start: Path) -> Path | None:
    start = start.resolve()
    contest = find_contest_dir(start)
    if contest is None or start == contest:
        return None
    task = contest / start.relative_to(contest).parts[0]
    return task if task.is_dir() else None


def require_task_dir(start: Path, explicit: str | None) -> Path:
    path = Path(explicit).expanduser().resolve() if explicit is not None else start
    task_dir = find_task_dir(path)
    if task_dir is None or (explicit is not None and path != task_dir):
        raise SystemExit(f"failed to locate task directory at {path}; run inside a task or use --task-dir")
    return task_dir


def resolve_open_task_dir(start: Path, contest_dir_arg: str | None, label: str | None) -> tuple[Path, Path]:
    if label is None:
        task_dir = find_task_dir(start)
        if task_dir is None:
            raise SystemExit("label is required unless `ct open` is run inside a task directory")
        return task_dir.parent, task_dir

    contest_id, separator, task_label = label.rpartition("/")
    if separator:
        if not contest_id or not task_label:
            raise SystemExit(f"invalid open target: {label}")
        if contest_dir_arg is not None:
            raise SystemExit("cannot combine --contest-dir with contest/label open target")
        contest_dir = contest_path(require_workspace_root(start, None), contest_id)
    else:
        contest_dir = require_contest_dir(start, contest_dir_arg)
    mapping = discover_task_mapping(contest_dir)
    normalized = normalize_label(task_label)
    return contest_dir, contest_dir / mapping.get(normalized, normalized)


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
    for key in ("start_time", "end_time"):
        if contest.get(key):
            contest_metadata[key] = contest[key]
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
        if child.is_dir() and child.name != "test" and not child.name.startswith("."):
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
