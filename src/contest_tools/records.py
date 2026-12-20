"""Local test results and immutable submission snapshots."""

from __future__ import annotations

import codecs
import difflib
import hashlib
import re
from pathlib import Path
from urllib.parse import urlparse

from contest_tools import safety
from contest_tools.ai import load_ai_policy
from contest_tools.main_versions import save_main_version
from contest_tools.workspace import require_task_dir, resolve_task_url, write_json

TOOL_URL = "https://github.com/toyuzuko/contest-tools"


def submission_bytes(data: bytes, *, generated: bool = False) -> bytes:
    """Credit the tool once, preserving the Python interpreter and encoding lines."""
    body = data.removeprefix(codecs.BOM_UTF8)
    lines = body.splitlines(keepends=True)
    prefix_length = 0
    headers = []
    if generated and safety.MARKER not in data:
        headers.append(safety.MARKER)
    credited = False
    for index, line in enumerate(lines):
        if line.strip() and not line.lstrip().startswith(b"#"):
            break
        if TOOL_URL.encode() in line.split():
            credited = True
        if (index == 0 and line.startswith(b"#!")) or (
            index < 2 and re.match(rb"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+", line)
        ):
            prefix_length = sum(map(len, lines[:index + 1]))
    if not credited:
        headers.append(f"# Tool: {TOOL_URL}".encode())
    if not headers:
        return data
    newline = b"\r\n" if lines and lines[0].endswith(b"\r\n") else b"\n"
    offset = len(data) - len(body) + prefix_length
    prefix = data[:offset]
    if prefix_length and not prefix.endswith((b"\r", b"\n")):
        prefix += newline
    return prefix + newline.join(headers) + newline + data[offset:]


def sample_state(task: Path) -> dict:
    files = sorted(path for path in (task / "test").glob("sample-*.*") if path.suffix in (".in", ".out"))
    fingerprint = hashlib.sha256()
    for path in files:
        fingerprint.update(path.name.encode())
        fingerprint.update(hashlib.sha256(path.read_bytes()).digest())
    return {"count": sum(p.suffix == ".in" for p in files), "sha256": fingerprint.hexdigest()}


def test_record(task, source, artifact, suite):
    return dict(
        source=source.name,
        source_hash=safety.digest(source.read_bytes()),
        artifact=artifact.name,
        sha256=safety.digest(artifact.read_bytes()),
        samples=sample_state(task),
        suite=suite,
        time=safety.now().isoformat(),
        url=resolve_task_url(task.parent, task),
    )


def record_result(task, record, passed):
    record["passed"] = passed
    write_json(safety.local(task) / "test.json", record)


def checker_changed(task: Path, record: dict) -> bool:
    if "checker_hash" in record:
        checker = task / record["checker"]
        if not checker.is_file() or safety.digest(checker.read_bytes()) != record["checker_hash"]:
            return True
    script = task / "spj.py"
    return "spj_hash" in record and (
        not script.is_file() or safety.digest(script.read_bytes()) != record["spj_hash"]
    )


def submissions(task: Path) -> list[dict]:
    entries = [safety.read_state(p) for p in sorted((task / ".ct-local/history").glob("*/state.json"))]
    latest = safety.read_state(task / ".ct-submit/latest.json")
    if latest and not any(row.get("submission_url") == latest.get("submission_url") for row in entries):
        entries.append(latest)
    return entries


def snapshot(task, state, data, source):
    root = safety.local(task) / "history"
    root.mkdir(exist_ok=True)
    number = max((int(p.name) for p in root.iterdir() if p.name.isdecimal()), default=0) + 1
    path = root / f"{number:06}"
    path.mkdir()
    (path / "submitted.py").write_bytes(data)
    (path / "original.py").write_bytes(source)
    state.update(number=number, sha256=safety.digest(data))
    write_json(path / "state.json", state)


def preflight(task, script, artifact, url, args, cplib_source_url: str):
    mode = safety.mode_for(args, task.parent)
    expected = resolve_task_url(task.parent, task)
    tested = artifact.read_bytes()
    tested_sha = safety.digest(tested)
    data = submission_bytes(tested)
    sha = safety.digest(data)
    source = script.read_bytes() if script != artifact else tested
    ai = safety.generated(task, script, source) or safety.generated(task, artifact, tested)
    last = safety.read_state(task / ".ct-local/test.json")
    samples = sample_state(task)
    duplicate = any(
        row.get("sha256") in (sha, tested_sha) and (row.get("task_url") or "").rstrip("/") == url.rstrip("/")
        for row in submissions(task)
    )
    print(f"Target: {task.parent.name}/{task.name} {url}\nFile: {artifact} SHA256 {tested_sha}")
    if data != tested:
        print(f"Submission with tool credit: SHA256 {sha}")
    print(f"Tool: {TOOL_URL}")
    print(f"Mode: {mode} | AI {'OFF' if mode == 'contest' else 'guarded'} | AI markers: {ai}")
    print(f"Sample inputs: {samples['count']}")
    print(
        f"Last test: {last.get('suite', '-')} {('PASS' if last['passed'] else last.get('result', 'FAIL')) if last else 'untested'}"
        f" | hash match: {last.get('sha256') == tested_sha} | duplicate: {duplicate}"
    )
    errors = []
    if ai and not getattr(args, "confirmed_ai", False):
        errors.append("AI submission blocked. Use the guarded ct ai solve --submit flow.")
    if getattr(args, "confirmed_ai", False):
        safety.require_ai(task.parent, mode)
        if load_ai_policy(task.parent).submission != "allowed":
            errors.append("AI submission permission missing")
    target = urlparse(url)
    cross_contest = target.hostname == "atcoder.jp" and not target.path.startswith(
        f"/contests/{task.parent.name}/tasks/"
    )
    if cross_contest or url.rstrip("/") != expected.rstrip("/") or (last and last["url"] != expected):
        errors.append(f"task URL mismatch (expected {expected}). Verify metadata and retest.")
    if duplicate:
        errors.append("duplicate submission")
    if last.get("result") == "UNCHECKED" or last.get("counts", {}).get("UNCHECKED"):
        errors.append("UNCHECKED cases cannot verify a submission")
    if last and (not last["passed"] or last["sha256"] != tested_sha):
        errors.append("test failed or artifact changed. Run ct test again.")
    if last and last["artifact"] == artifact.name and last["source"] != artifact.name:
        original = task / last["source"]
        if not original.is_file() or safety.digest(original.read_bytes()) != last["source_hash"]:
            errors.append("original source changed since expansion")
    if last and last["suite"] in ("all", "samples") and last.get("samples") != samples:
        errors.append("samples changed. Run ct test again.")
    if checker_changed(task, last):
        errors.append("special judge changed. Run ct test again.")
    if last and last["suite"] in ("custom", "single") and samples["count"]:
        errors.append("only custom cases tested. Run ct test again.")
    if not last or (not samples["count"] and last["suite"] not in ("ahc", "interactive")):
        print("Warning: sample success unverified")
    if cplib_source_url.encode("utf-8") in tested.split():
        print(f"cplib: {cplib_source_url} — verify publication before contest start")
    elif getattr(args, "expanded", False) or (
        last and last["artifact"] == artifact.name and last["source"] != artifact.name
    ):
        errors.append("expanded cplib source URL missing")
    else:
        print("cplib source URL not detected. Verify any reused code and publication date.")
    if errors:
        raise SystemExit("Preflight failed: " + " / ".join(errors))
    return data, source


def print_diff(left: Path, right: Path):
    print(
        "".join(
            difflib.unified_diff(
                left.read_text().splitlines(True),
                right.read_text().splitlines(True),
                fromfile=str(left),
                tofile=str(right),
            )
        ),
        end="",
    )


def history(args):
    task = require_task_dir(Path.cwd(), args.task_dir)
    if args.action == "list":
        if args.ids:
            raise SystemExit("usage: ct history")
        for row in submissions(task):
            print(
                row.get("number", "-"),
                row.get("saved_at", "-"),
                task.name,
                row.get("submission_id", "-"),
                row.get("status", "?"),
                row.get("exec_time") or "-",
                row.get("memory") or "-",
            )
        return 0
    if len(args.ids) != (2 if args.action == "diff" else 1):
        raise SystemExit("usage: ct history diff ID ID | restore ID")
    paths = [
        task / f".ct-local/history/{number:06}" / ("submitted.py" if args.action == "diff" else "original.py")
        for number in args.ids
    ]
    if not all(p.is_file() for p in paths):
        raise SystemExit("submission snapshot not found")
    if args.action == "diff":
        print_diff(*paths)
    else:
        main = task / "main.py"
        if main.exists():
            save_main_version(task, main, name=None)
        main.write_bytes(paths[0].read_bytes())
        print(f"Restored {main}")
    return 0
