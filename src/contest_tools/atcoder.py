from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from markdownify import markdownify as md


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


def _fetch_text(url: str) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": "contest-tools/0.1 (+https://github.com/toyuzuko/contest-tools)",
        },
    )

    try:
        with urlopen(request, timeout=10) as response:
            return response.read().decode("utf-8")
    except HTTPError as exc:
        raise SystemExit(f"failed to fetch page: HTTP {exc.code} for {url}") from exc
    except URLError as exc:
        raise SystemExit(f"failed to fetch page: {exc.reason}") from exc


def _cleanup_markdown(markdown: str) -> str:
    markdown = re.sub(r"\n\s*\n\s*\n+", "\n\n", markdown)
    return markdown.strip() + "\n"


def fetch_task_statements(task_url: str) -> dict[str, str]:
    body = _fetch_text(task_url)
    soup = BeautifulSoup(body, "html.parser")

    statements: dict[str, str] = {}
    for lang in ("ja", "en"):
        node = soup.select_one(f"#task-statement .lang-{lang}")
        if node is None:
            raise SystemExit(f"failed to locate {lang} statement for {task_url}")
        statements[lang] = _cleanup_markdown(md(str(node), heading_style="ATX"))

    return statements


def fetch_contest_metadata(contest_id: str) -> tuple[dict, list[dict]]:
    contest_id = contest_id.lower()
    tasks_url = f"https://atcoder.jp/contests/{contest_id}/tasks?lang=en"
    body = _fetch_text(tasks_url)

    parser = _TasksPageParser(contest_id)
    parser.feed(body)

    contest = {
        "id": contest_id,
        "title": _extract_contest_title(parser.page_title, contest_id),
        "url": f"https://atcoder.jp/contests/{contest_id}",
    }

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
