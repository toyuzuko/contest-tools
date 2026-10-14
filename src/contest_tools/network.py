from __future__ import annotations

import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit


REQUEST_INTERVAL = 1.0
MAX_RATE_LIMIT_RETRIES = 4
_last_finished: dict[str, float] = {}
_request_lock = threading.Lock()


@contextmanager
def download_slot(url: str) -> Iterator[None]:
    """Space page fetches and oj downloads using the same per-host clock."""
    host = urlsplit(url).netloc
    with _request_lock:
        if host in _last_finished:
            delay = _last_finished[host] + REQUEST_INTERVAL - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        try:
            yield
        finally:
            _last_finished[host] = time.monotonic()


def wait_for_rate_limit(url: str, retry: int, retry_after: str | None = None) -> None:
    """Wait before a retry, respecting Retry-After when the caller has headers."""
    delay = 5.0 * 2**retry
    if retry_after:
        value = retry_after.strip()
        try:
            if value.isascii() and value.isdigit():
                server_delay = float(value)
            else:
                server_delay = parsedate_to_datetime(value).timestamp() - time.time()
            delay = max(delay, server_delay)
        except (ValueError, TypeError, OverflowError):
            pass
    print(
        f"HTTP 429 for {url}; retrying in {delay:g}s "
        f"({retry + 1}/{MAX_RATE_LIMIT_RETRIES})",
        file=sys.stderr,
        flush=True,
    )
    time.sleep(delay)
