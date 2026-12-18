#!/usr/bin/env python3
"""
tester.py
=========
Tiny driver script that invokes cplib.tools.tester for the current task.
"""

from __future__ import annotations

from cplib.tools.tester import run_tester


CONFIG = dict(
    num_of_cases=100,
    interactive=False,
    judge="judge.py",
    generator="generator.py",
    naive="naive.py",
    timeout=2.0,
    random_seed=0,
    verbose=False,
    stop_on_failure=False,
)


def main() -> int:
    return 0 if run_tester(**CONFIG) else 1


if __name__ == "__main__":
    raise SystemExit(main())
