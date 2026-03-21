from __future__ import annotations

from pathlib import Path

from contest_tools import atcoder


class _DummyResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> _DummyResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def read(self) -> bytes:
        return self._body


class _DummyOpener:
    def __init__(self, body: bytes, seen: dict[str, object]) -> None:
        self._body = body
        self._seen = seen

    def open(self, request, timeout: int):
        self._seen["url"] = request.full_url
        self._seen["timeout"] = timeout
        return _DummyResponse(self._body)


def test_fetch_text_uses_resolved_cookie_path(monkeypatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}
    cookie_path = tmp_path / "cookie.jar"

    def fake_build_url_opener(path: Path | None):
        seen["cookie_path"] = path
        return _DummyOpener(b"ok", seen)

    monkeypatch.setattr(atcoder, "_build_url_opener", fake_build_url_opener)

    body = atcoder._fetch_text("https://example.com/tasks/abc999_a", cookie_path=cookie_path)

    assert body == "ok"
    assert seen["cookie_path"] == cookie_path
    assert seen["url"] == "https://example.com/tasks/abc999_a"
    assert seen["timeout"] == 10


def test_resolve_cookie_path_prefers_environment_override(monkeypatch, tmp_path: Path) -> None:
    cookie_path = tmp_path / "contest-tools-cookie.jar"
    monkeypatch.setenv("CONTEST_TOOLS_COOKIE_PATH", str(cookie_path))

    resolved = atcoder._resolve_cookie_path()

    assert resolved == cookie_path


def test_build_url_opener_uses_cookie_jar_when_cookie_file_exists(monkeypatch, tmp_path: Path) -> None:
    cookie_path = tmp_path / "cookie.jar"
    cookie_path.write_text("#LWP-Cookies-2.0\n", encoding="utf-8")

    calls: list[tuple[object, ...]] = []

    class _FakeCookieJar:
        def __init__(self, filename: str) -> None:
            calls.append(("jar", filename))

        def load(self, *, ignore_discard: bool, ignore_expires: bool) -> None:
            calls.append(("load", ignore_discard, ignore_expires))

    monkeypatch.setattr(atcoder, "LWPCookieJar", _FakeCookieJar)
    monkeypatch.setattr(atcoder, "HTTPCookieProcessor", lambda jar: ("processor", jar))
    monkeypatch.setattr(atcoder, "urllib_build_opener", lambda *handlers: ("opener", handlers))

    opener = atcoder._build_url_opener(cookie_path)

    assert calls == [
        ("jar", str(cookie_path)),
        ("load", True, True),
    ]
    assert opener[0] == "opener"
    assert opener[1][0][0] == "processor"


def test_build_url_opener_uses_lwp_cookie_jar(monkeypatch, tmp_path: Path) -> None:
    cookie_path = tmp_path / "cookie.jar"
    cookie_path.write_text("#LWP-Cookies-2.0\n", encoding="utf-8")

    created: list[tuple[str, str]] = []

    class _FakeLWPCookieJar:
        def __init__(self, filename: str) -> None:
            created.append(("jar", filename))

        def load(self, *, ignore_discard: bool, ignore_expires: bool) -> None:
            created.append(("load", f"{ignore_discard}:{ignore_expires}"))

    monkeypatch.setattr(atcoder, "LWPCookieJar", _FakeLWPCookieJar)
    monkeypatch.setattr(atcoder, "HTTPCookieProcessor", lambda jar: ("processor", jar))
    monkeypatch.setattr(atcoder, "urllib_build_opener", lambda *handlers: ("opener", handlers))

    opener = atcoder._build_url_opener(cookie_path)

    assert created == [
        ("jar", str(cookie_path)),
        ("load", "True:True"),
    ]
    assert opener[0] == "opener"
