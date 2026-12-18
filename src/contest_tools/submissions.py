from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

from contest_tools.atcoder import _fetch_text

SUBMISSION_DIR_NAME = ".ct-submit"
LATEST_STATE_FILE_NAME = "latest.json"
SUBMISSION_URL_RE = re.compile(r"https://atcoder\.jp/contests/[\w\-_]+/submissions/\d+")
FINAL_STATUSES = {"AC", "WA", "TLE", "MLE", "RE", "CE", "OLE", "QLE", "IE"}


def submission_dir(task_dir: Path) -> Path:
    return task_dir / SUBMISSION_DIR_NAME


def latest_submission_state_path(task_dir: Path) -> Path:
    return submission_dir(task_dir) / LATEST_STATE_FILE_NAME


def extract_submission_url(text: str) -> str | None:
    match = SUBMISSION_URL_RE.search(text)
    if match is None:
        return None
    return match.group(0)


def extract_submission_id(submission_url: str) -> str:
    return submission_url.rstrip("/").split("/")[-1]


def is_final_submission_status(status: str) -> bool:
    return status in FINAL_STATUSES


def load_latest_submission_state(task_dir: Path) -> dict[str, object]:
    path = latest_submission_state_path(task_dir)
    if not path.is_file():
        raise SystemExit(f"latest submission state not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_latest_submission_state(task_dir: Path, state: dict[str, object]) -> Path:
    directory = submission_dir(task_dir)
    directory.mkdir(exist_ok=True)
    path = latest_submission_state_path(task_dir)
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    number = state.get("number")
    if isinstance(number, int):
        record = task_dir / f".ct-local/history/{number:06}/state.json"
        if record.is_file() and json.loads(record.read_text()).get("submission_url") == state.get("submission_url"):
            record.write_text(path.read_text(), encoding="utf-8")
    return path


def build_submission_state(
    *,
    submission_url: str,
    task_url: str | None = None,
    submit_file: str | None = None,
    status_data: dict[str, object] | None = None,
) -> dict[str, object]:
    state: dict[str, object] = {
        "submission_url": submission_url,
        "submission_id": extract_submission_id(submission_url),
        "task_url": task_url,
        "submit_file": submit_file,
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if status_data is not None:
        state.update(status_data)
    return state


def parse_submission_status_html(html_text: str, *, submission_url: str) -> dict[str, object]:
    soup = BeautifulSoup(html_text, "html.parser")
    status_cell = soup.select_one("#judge-status")
    if status_cell is None:
        raise SystemExit(f"failed to locate judge status for {submission_url}")

    status = status_cell.get_text(" ", strip=True)
    info_table = status_cell.find_parent("table")
    if info_table is None:
        raise SystemExit(f"failed to locate submission info table for {submission_url}")

    details: dict[str, str] = {}
    for row in info_table.select("tr"):
        header = row.find("th")
        value = row.find("td")
        if header is None or value is None:
            continue
        details[header.get_text(" ", strip=True)] = value.get_text(" ", strip=True)

    return {
        "submission_url": submission_url,
        "submission_id": extract_submission_id(submission_url),
        "status": status,
        "finished": is_final_submission_status(status),
        "score": details.get("得点"),
        "exec_time": details.get("実行時間"),
        "memory": details.get("メモリ"),
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def fetch_submission_status(submission_url: str, *, cookie_path: Path | None = None) -> dict[str, object]:
    html_text = _fetch_text(submission_url, cookie_path=cookie_path)
    return parse_submission_status_html(html_text, submission_url=submission_url)
