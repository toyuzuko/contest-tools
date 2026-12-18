from __future__ import annotations

import html
import os
import re
from html.parser import HTMLParser
from http.cookiejar import LWPCookieJar, LoadError
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener as urllib_build_opener

from bs4 import BeautifulSoup
from markdownify import markdownify as md

from contest_tools.network import MAX_RATE_LIMIT_RETRIES, download_slot, wait_for_rate_limit


class _TasksPageParser(HTMLParser):
    def __init__(self, contest_id: str) -> None:
        super().__init__()
        self._contest_id = contest_id
        self._in_title = False
        self._title_parts: list[str] = []
        self._current_href: str | None = None
        self._current_text_parts: list[str] = []
        self._anchors: dict[str, list[str]] = {}
        self._order: list[str] = []

    @property
    def page_title(self) -> str:
        return "".join(self._title_parts).strip()

    @property
    def task_anchor_texts(self) -> list[tuple[str, list[str]]]:
        return [(href, self._anchors[href]) for href in self._order]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
            return

        if tag != "a":
            return

        attrs_dict = dict(attrs)
        href = attrs_dict.get("href")
        if href is None:
            return

        prefix = f"/contests/{self._contest_id}/tasks/"
        if not href.startswith(prefix):
            return

        self._current_href = href
        self._current_text_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        if self._current_href is not None:
            self._current_text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return

        if tag != "a" or self._current_href is None:
            return

        text = " ".join("".join(self._current_text_parts).split())
        if text:
            texts = self._anchors.setdefault(self._current_href, [])
            if not texts:
                self._order.append(self._current_href)
            texts.append(html.unescape(text))

        self._current_href = None
        self._current_text_parts = []


def _extract_contest_title(page_title: str, contest_id: str) -> str:
    match = re.match(r"^Tasks - (.+)$", page_title)
    if match is not None:
        return match.group(1).strip()
    return contest_id


def _default_cookie_path() -> Path | None:
    env = os.environ.get("CONTEST_TOOLS_COOKIE_PATH")
    if env:
        return Path(env).expanduser()

    try:
        from onlinejudge_command import utils as oj_utils
    except Exception:
        return None
    return Path(oj_utils.default_cookie_path)


def _resolve_cookie_path(cookie_path: Path | None = None) -> Path | None:
    if cookie_path is not None:
        return cookie_path
    return _default_cookie_path()


def _build_url_opener(cookie_path: Path | None = None):
    resolved = _resolve_cookie_path(cookie_path)
    if resolved is None or not resolved.is_file():
        return urllib_build_opener()

    cookie_jar = LWPCookieJar(str(resolved))
    try:
        cookie_jar.load(ignore_discard=True, ignore_expires=True)
    except (OSError, LoadError):
        return urllib_build_opener()
    return urllib_build_opener(HTTPCookieProcessor(cookie_jar))


def _fetch_text(url: str, *, cookie_path: Path | None = None) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": "contest-tools/0.1 (+https://github.com/toyuzuko/contest-tools)",
        },
    )
    opener = _build_url_opener(cookie_path)

    retry = 0
    while True:
        try:
            with download_slot(url), opener.open(request, timeout=10) as response:
                return response.read().decode("utf-8")
        except HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            exc.close()
            if exc.code != 429 or retry >= MAX_RATE_LIMIT_RETRIES:
                raise SystemExit(f"failed to fetch page: HTTP {exc.code} for {url}") from exc
            wait_for_rate_limit(url, retry, retry_after)
            retry += 1
        except URLError as exc:
            raise SystemExit(f"failed to fetch page: {exc.reason}") from exc


def _cleanup_markdown(markdown: str) -> str:
    markdown = re.sub(r"\n\s*\n\s*\n+", "\n\n", markdown)
    return markdown.strip() + "\n"


def fetch_task_statements(task_url: str, *, cookie_path: Path | None = None) -> dict[str, str]:
    body = _fetch_text(task_url, cookie_path=cookie_path)
    soup = BeautifulSoup(body, "html.parser")

    statements: dict[str, str] = {}
    for lang in ("ja", "en"):
        node = soup.select_one(f"#task-statement .lang-{lang}")
        if node is None:
            raise SystemExit(f"failed to locate {lang} statement for {task_url}")
        statements[lang] = _cleanup_markdown(md(str(node), heading_style="ATX"))

    return statements


def fetch_contest_metadata(contest_id: str, *, cookie_path: Path | None = None) -> tuple[dict, list[dict]]:
    contest_id = contest_id.lower()
    tasks_url = f"https://atcoder.jp/contests/{contest_id}/tasks?lang=en"
    body = _fetch_text(tasks_url, cookie_path=cookie_path)

    parser = _TasksPageParser(contest_id)
    parser.feed(body)

    contest = {
        "id": contest_id,
        "title": _extract_contest_title(parser.page_title, contest_id),
        "url": f"https://atcoder.jp/contests/{contest_id}",
    }

    times = BeautifulSoup(body, "html.parser").select(".contest-duration time")
    if len(times) == 2:
        contest["start_time"], contest["end_time"] = [node.get_text(strip=True) for node in times]
    else:
        for key in ("start", "end"):
            match = re.search(rf"""{key}Time\s*=\s*moment\(["']([^"']+)""", body)
            if match:
                contest[f"{key}_time"] = match[1]

    tasks: list[dict] = []
    for href, texts in parser.task_anchor_texts:
        if len(texts) < 2:
            continue
        task_id = href.rstrip("/").split("/")[-1]
        label = texts[0]
        title = texts[1]
        tasks.append(
            {
                "id": task_id,
                "label": label,
                "title": title,
                "url": f"https://atcoder.jp{href}",
            }
        )

    if not tasks:
        raise SystemExit(f"failed to parse task metadata from {tasks_url}")

    return contest, tasks
