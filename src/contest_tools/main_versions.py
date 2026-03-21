from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

ARCHIVE_DIR_NAME = ".ct-main"
INDEX_FILE_NAME = "index.json"


def archive_dir(task_dir: Path) -> Path:
    return task_dir / ARCHIVE_DIR_NAME


def archive_index_path(task_dir: Path) -> Path:
    return archive_dir(task_dir) / INDEX_FILE_NAME


def load_archive_index(task_dir: Path) -> list[dict[str, str]]:
    path = archive_index_path(task_dir)
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def write_archive_index(task_dir: Path, entries: list[dict[str, str]]) -> None:
    directory = archive_dir(task_dir)
    directory.mkdir(exist_ok=True)
    archive_index_path(task_dir).write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")


def make_archive_id() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")


def slugify_name(name: str | None) -> str:
    if name is None:
        return ""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-")
    return slug.lower()


def ensure_unique_archive_id(task_dir: Path, base_id: str) -> str:
    existing = {entry["id"] for entry in load_archive_index(task_dir)}
    if base_id not in existing:
        return base_id
    suffix = 2
    while True:
        candidate = f"{base_id}-{suffix}"
        if candidate not in existing:
            return candidate
        suffix += 1


def build_archive_filename(archive_id: str, name: str | None) -> str:
    slug = slugify_name(name)
    if slug:
        return f"{archive_id}-{slug}.py"
    return f"{archive_id}.py"


def save_main_version(task_dir: Path, source_path: Path, *, name: str | None = None) -> dict[str, str]:
    if not source_path.is_file():
        raise SystemExit(f"script not found: {source_path}")

    archive_id = ensure_unique_archive_id(task_dir, make_archive_id())
    filename = build_archive_filename(archive_id, name)
    directory = archive_dir(task_dir)
    directory.mkdir(exist_ok=True)
    archived_path = directory / filename
    shutil.copyfile(source_path, archived_path)

    entries = load_archive_index(task_dir)
    entry = {
        "id": archive_id,
        "name": name or "",
        "file": archived_path.name,
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    entries.append(entry)
    write_archive_index(task_dir, entries)
    return entry


def resolve_main_version(task_dir: Path, selector: str) -> dict[str, str]:
    entries = load_archive_index(task_dir)
    if not entries:
        raise SystemExit("no saved main.py versions found")

    by_id = [entry for entry in entries if entry["id"] == selector]
    if by_id:
        return by_id[-1]

    by_prefix = [entry for entry in entries if entry["id"].startswith(selector)]
    if len(by_prefix) == 1:
        return by_prefix[0]
    if len(by_prefix) > 1:
        raise SystemExit(f"ambiguous version selector: {selector}")

    by_name = [entry for entry in entries if entry.get("name") == selector]
    if len(by_name) == 1:
        return by_name[0]
    if len(by_name) > 1:
        raise SystemExit(f"ambiguous saved name: {selector}")

    raise SystemExit(f"saved main.py version not found: {selector}")


def archived_file_path(task_dir: Path, entry: dict[str, str]) -> Path:
    return archive_dir(task_dir) / entry["file"]
