"""
judge.py
========
Template for custom judging logic.

For ordinary tasks, implement is_accepted(input_data, output, expected).
For interactive tasks, replace this file with your own judge implementation.
"""

from __future__ import annotations


def is_accepted(input_data: str, output: str, expected: str) -> bool:
    return output == expected
