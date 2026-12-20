"""Contest clock, offline progress reports and practice notes."""

from __future__ import annotations

import random
from datetime import timedelta
from pathlib import Path

from contest_tools import records, safety
from contest_tools.atcoder import fetch_contest_metadata
from contest_tools.main_versions import archived_file_path, load_archive_index, resolve_main_version
from contest_tools.workspace import (
    contest_path,
    discover_task_mapping,
    find_task_dir,
    load_metadata,
    require_contest_dir,
    require_task_dir,
    require_workspace_root,
    resolve_task_url,
    write_json,
)


def selected_contest(args):
    if getattr(args, "contest", None):
        return contest_path(require_workspace_root(Path.cwd(), None), args.contest)
    return require_contest_dir(Path.cwd(), None)


def info(args):
    contest = selected_contest(args)
    metadata, _ = load_metadata(contest)
    if args.refresh:
        details, _ = fetch_contest_metadata(contest.name)
        start, end = (safety.timestamp(details.get(key)) for key in ("start_time", "end_time"))
        if not start or not end or start >= end or details["id"] != contest.name:
            raise SystemExit("Could not verify the contest schedule")
        metadata = metadata or {"tasks": []}
        metadata.setdefault("contest", {}).update(details)
        write_json(contest / "contest.cp.json", metadata)
    start, end = safety.window(contest)
    mode = safety.mode_for(args, contest)
    print(f"{contest.name} | {safety.remaining(contest)} | {mode} | AI {'OFF' if mode == 'contest' else 'guarded'}")
    print(f"Start: {start}  End: {end}")
    print(f"AI policy: {(metadata or {}).get('ai_policy', {})}")
    task = find_task_dir(Path.cwd())
    if task and task.parent == contest:
        print(f"{task.name} {resolve_task_url(contest, task)}")
    return 0


def virtual(args):
    contest = selected_contest(args)
    path = contest / ".ct-local/virtual.json"
    if args.action == "stop":
        path.unlink(missing_ok=True)
    elif args.action == "start":
        safety.require_finished(contest)
        if safety.virtual_end(contest):
            raise SystemExit("Virtual contest already running")
        if not 1 <= args.minutes <= 10080:
            raise SystemExit("duration must be 1 to 10080 minutes")
        start = safety.now()
        end = start + timedelta(minutes=args.minutes)
        write_json(
            safety.local(contest) / "virtual.json", dict(start_time=start.isoformat(), end_time=end.isoformat())
        )
    print(f"{contest.name} {safety.remaining(contest) if safety.virtual_end(contest) else 'virtual inactive'}")
    return 0


def report(args):
    contest = selected_contest(args)
    if args.command != "board":
        safety.require_finished(contest)
    print(f"{contest.name} | {safety.remaining(contest)}")
    rows = []
    times = []
    virtual_start = None
    if safety.virtual_end(contest):
        virtual_start = safety.timestamp(safety.read_state(contest / ".ct-local/virtual.json")["start_time"])
    for label, directory in discover_task_mapping(contest).items():
        task = (contest / directory).resolve()
        if task.parent != contest or not task.is_dir():
            continue
        history = records.submissions(task)
        last = safety.read_state(task / ".ct-local/test.json")
        if virtual_start:
            history = [r for r in history if (safety.timestamp(r.get("saved_at")) or virtual_start) > virtual_start]
            if not last or safety.timestamp(last["time"]) < virtual_start:
                last = {}
        times.extend(safety.timestamp(r.get("saved_at")) for r in history)
        solved = any(r.get("status") == "AC" for r in history)
        result = history[-1].get("status", "pending") if history else "-"
        status = "AC" if solved else "tried" if history or last else "-"
        samples = "-"
        if last:
            source = task / last["source"]
            samples_changed = last["suite"] in ("all", "samples") and records.sample_state(task) != last.get("samples")
            if (samples_changed or records.checker_changed(task, last)
                    or not source.is_file() or safety.digest(source.read_bytes()) != last["source_hash"]):
                samples = "stale"
            else:
                samples = ("PASS" if last["passed"] else last.get("result", "FAIL")) + "/" + last["suite"]
        tags = safety.read_state(task / ".ct-local/practice.json").get("tags", [])
        rows.append((label, status, samples, len(history), result, ",".join(tags)))
    pending = [r for r in rows if r[1] != "AC"]
    solved = len(rows) - len(pending)
    if args.command == "pick":
        if not pending:
            raise SystemExit("No unsolved tasks")
        print(f"{contest.name}/{random.choice(pending)[0]}")
        return 0
    print("Task  Status  Samples       Attempts  Last  Tags")
    for label, status, samples, count, result, tags in pending if args.command == "review" else rows:
        print(f"{label:<5} {status:<7} {samples:<13} {count:>8}  {result:<5} {tags}")
    print(f"Solved {solved}/{len(rows)} ({solved/max(len(rows), 1):.1%}) | Attempts {sum(r[3] for r in rows)}")
    if args.command == "stats":
        times = [t for t in times if t]
        if times:
            print(f"Elapsed between submissions: {max(times) - min(times)}")
    return 0


def task_practice(args):
    task = require_task_dir(Path.cwd(), args.task_dir)
    safety.require_finished(task.parent)
    if args.command == "tag":
        path = safety.local(task) / "practice.json"
        state = safety.read_state(path)
        if args.tags or args.clear:
            state["tags"] = sorted(set(args.tags))
            write_json(path, state)
        print(" ".join(state.get("tags", [])))
    elif args.command == "note":
        path = task / "notes.md"
        if args.text:
            with path.open("a", encoding="utf-8") as notes:
                notes.write(" ".join(args.text) + "\n")
        print(path.read_text() if path.exists() else f"No notes yet ({path})")
    elif args.command == "diff":
        entries = load_archive_index(task)
        if not entries:
            raise SystemExit("No saved implementations")
        selected = resolve_main_version(task, args.selector) if args.selector else entries[-1]
        records.print_diff(archived_file_path(task, selected), task / "main.py")
    return 0


def register(subparsers, new_main):
    for name in ("board", "stats", "review", "pick", "info", "virtual"):
        parser = subparsers.add_parser(name, help=f"{name} for a local contest")
        parser.set_defaults(func=report)
        if name == "info":
            parser.add_argument("--refresh", action="store_true", help="fetch schedule once")
            parser.set_defaults(func=info)
        elif name == "virtual":
            parser.add_argument("action", nargs="?", choices=["start", "stop", "status"], default="start")
            parser.add_argument("--minutes", type=int, default=100)
            parser.set_defaults(func=virtual)
        parser.add_argument("--contest", help="workspace contest ID")
    for name in ("tag", "note", "diff", "retry"):
        parser = subparsers.add_parser(name, help=f"{name} for a past task")
        parser.add_argument("--task-dir")
        parser.set_defaults(func=task_practice)
        if name == "tag":
            parser.add_argument("tags", nargs="*")
            parser.add_argument("--clear", action="store_true")
        elif name == "note":
            parser.add_argument("text", nargs="*")
        elif name == "diff":
            parser.add_argument("selector", nargs="?")
        elif name == "retry":

            def retry(args):
                safety.require_finished(require_task_dir(Path.cwd(), args.task_dir).parent)
                return new_main(args)

            parser.set_defaults(func=retry, save_current="always", script="main.py")
