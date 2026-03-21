"""
generator.py
============
Random testcase generator template.

Edit generate_testcase() to follow the exact input format and constraints
of your problem.
"""

from __future__ import annotations

import random


def generate_testcase() -> str:
    """
    Create one random input and return it as a string.
    """
    n = random.randint(1, 1000)
    return f"{n}\n"

    # TODO: Replace the example with real generator logic.
