from __future__ import annotations

import pytest

from contest_tools import network


def test_download_spacing_accounts_for_elapsed_time_and_host(network_clock):
    with network.download_slot("https://atcoder.jp/first"):
        network_clock.now += 2
    network_clock.now += 0.25
    with network.download_slot("https://atcoder.jp/second"):
        assert network_clock.now == 3
    with network.download_slot("https://example.com/first"):
        assert network_clock.now == 3
    network_clock.now += 2
    with network.download_slot("https://atcoder.jp/third"):
        assert network_clock.now == 5
    assert network_clock.sleeps == [0.75]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, 5),
        ("invalid", 5),
        ("-1", 5),
        ("0", 5),
        ("60", 60),
        ("Thu, 01 Jan 1970 00:01:00 GMT", 60),
    ],
)
def test_retry_after(header, expected, network_clock, capsys):
    network.wait_for_rate_limit("https://atcoder.jp/tasks", 0, header)
    assert network_clock.sleeps == [expected]
    assert f"retrying in {expected}s (1/4)" in capsys.readouterr().err
