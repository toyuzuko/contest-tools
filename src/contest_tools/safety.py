"""Offline contest boundaries and provenance for generated files."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from contest_tools.workspace import load_metadata, write_json


def local(directory: Path) -> Path:
    root = directory / ".ct-local"
    root.mkdir(exist_ok=True)
    ignore = root / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")
    return root


def read_state(file: Path) -> dict:
    if not file.is_file():
        return {}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    raise SystemExit(f"Invalid local state: {file}")


def now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(value) -> datetime | None:
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo:
                return dt
        except ValueError:
            pass
    return None


def window(contest: Path):
    metadata, _ = load_metadata(contest)
    details = (metadata or {}).get("contest", {})
    if not isinstance(details, dict):
        return None, None
    start = timestamp(details.get("start_time"))
    end = timestamp(details.get("end_time"))
    if details.get("id") != contest.name or not start or not end or end <= start:
        return None, None
    return start, end


def virtual_end(contest: Path):
    state = read_state(contest / ".ct-local/virtual.json")
    end = timestamp(state.get("end_time"))
    if state and not end:
        raise SystemExit("Invalid virtual contest end time")
    return end if end and end > now() else None


def remaining(contest: Path) -> str:
    virtual = virtual_end(contest)
    start, end = window(contest)
    if virtual:
        end = virtual
    elif not end:
        return "time unknown"
    elif now() < start:
        return "not started"
    elif now() >= end:
        return "ended"
    minutes, seconds = divmod(max(0, int((end - now()).total_seconds())), 60)
    hours, minutes = divmod(minutes, 60)
    return ("virtual " if virtual else "") + f"{hours:02}:{minutes:02}:{seconds:02} left"


def add_modes(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--practice", dest="mode", action="store_const", const="practice", help="finished contest only")
    group.add_argument(
        "--ai-contest", dest="mode", action="store_const", const="ai-contest", help="verified AI division only"
    )


def mode_for(args: argparse.Namespace, contest: Path) -> str:
    if getattr(args, "mode_contest", contest) != contest or virtual_end(contest):
        return "contest"
    return getattr(args, "mode", None) or "contest"


def require_finished(contest: Path):
    _, end = window(contest)
    if not end or now() < end:
        raise SystemExit("Requires a confirmed past contest. Check the schedule with ct info --refresh.")


def require_ai(contest: Path, mode: str):
    if mode not in ("practice", "ai-contest") or virtual_end(contest):
        raise SystemExit("AI OFF: select --practice for a past contest or --ai-contest for verified permission")
    metadata, source = load_metadata(contest)
    policy = (metadata or {}).get("ai_policy", {})
    if not isinstance(policy, dict) or policy.get("execution") not in (None, "allowed"):
        raise SystemExit("AI OFF: execution forbidden by contest policy")
    if mode == "practice":
        require_finished(contest)
        return
    start, end = window(contest)
    if not start or not start <= now() < end:
        raise SystemExit("AI OFF: no verified active contest window (ct info --refresh)")
    title = metadata["contest"].get("title", "")
    if re.match(r"(abc|arc|agc)\d", contest.name, re.I) or re.search(
        r"AtCoder (Beginner|Regular|Grand) Contest", title, re.I
    ):
        raise SystemExit("AI OFF: ABC/ARC/AGC")
    if (
        source != contest / "contest.cp.json"
        or policy.get("execution") != "allowed"
        or not isinstance(policy.get("notes"), str)
        or not policy["notes"].strip()
    ):
        raise SystemExit("AI OFF: verify rules and set ai_policy.execution to allowed and ai_policy.notes")
    if contest.name.lower().startswith("ahc") or "heuristic contest" in title.lower():
        if policy.get("long_ahc_with_ai_registered") is not True:
            raise SystemExit("AI OFF: requires verified long AHC With AI registration")


CONTEST_FLAGS = ["--profile", "AtCoder Contest"]
for extension in (
    "github.copilot",
    "github.copilot-chat",
    "continue.continue",
    "openai.chatgpt",
    "anthropic.claude-code",
):
    CONTEST_FLAGS.extend(["--disable-extension", extension])


def editor_command(command: list[str], contest: Path, args) -> list[str]:
    if not command or Path(command[0]).name not in ("code", "code-insiders", "code.cmd"):
        return command
    if mode_for(args, contest) == "practice":
        require_ai(contest, "practice")
        return command
    if any(arg.split("=")[0] in ("--profile", "--profile-temp", "--user-data-dir") for arg in command):
        raise SystemExit("Conflicting VS Code profile in contest layout")
    return [command[0], *CONTEST_FLAGS, *command[1:]]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


MARKER = b"# Generated by contest-tools ct ai solve."


def remember_generated(task: Path, file: Path):
    registry = local(task) / "generated.json"
    known = read_state(registry)
    data = file.read_bytes()
    known[digest(data)] = file.name
    # A hand-copied code block often omits its generated header.
    if MARKER in data:
        known[digest(without_header(data))] = file.name
    write_json(registry, known)


def without_header(data: bytes) -> bytes:
    lines = data.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.strip() and not line.lstrip().startswith(b"#"):
            return b"".join(lines[index:])
    return data


def generated(task: Path, file: Path, data: bytes | None = None) -> bool:
    if data is None:
        data = file.read_bytes()
    if file.name.startswith("ai.") or MARKER in data or b"# AI provider:" in data:
        return True
    known = read_state(task / ".ct-local/generated.json")
    return bool(known) and (digest(data) in known or digest(without_header(data)) in known)


def guard_script(args, task: Path, file: Path):
    if generated(task, file):
        if getattr(args, "submit", False):
            raise SystemExit("AI submission blocked. Use the guarded ct ai solve --submit flow.")
        require_ai(task.parent, mode_for(args, task.parent))
