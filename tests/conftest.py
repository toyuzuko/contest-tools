from __future__ import annotations

from types import SimpleNamespace

import pytest

from contest_tools import network


@pytest.fixture
def network_clock(monkeypatch):
    clock = SimpleNamespace(now=0.0, sleeps=[])

    def sleep(delay):
        clock.sleeps.append(delay)
        clock.now += delay

    monkeypatch.setattr(network, "_last_finished", {})
    monkeypatch.setattr(
        network,
        "time",
        SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now, sleep=sleep),
    )
    return clock
