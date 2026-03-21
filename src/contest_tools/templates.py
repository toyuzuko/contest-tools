from __future__ import annotations

MAIN_TEMPLATE = """#!/usr/bin/env python3


def main() -> None:
    pass


if __name__ == "__main__":
    main()
"""

GENERATOR_TEMPLATE = '''"""
generator.py
============
Random testcase generator **template** (non-interactive tasks).

Edit `generate_testcase()` to follow the exact input format and
constraints of your problem.
"""

from __future__ import annotations
import random


def generate_testcase() -> str:
    """
    Create ONE random input and return it as a string.

    Returns
    -------
    str
        Complete input including trailing newline.
    """
    # ---------- EXAMPLE: single integer --------------------------------
    n = random.randint(1, 1000)
    return f"{n}\\n"

    # TODO: Replace example with real generator logic.
'''

JUDGE_TEMPLATE = '''"""
judge.py
========
Template for custom judging logic.

Choose one of the two sections below and remove/comment the other.

A) Non-interactive checker
--------------------------
* Define `is_accepted(input_data, output, expected) -> bool`.

B) Interactive judge
--------------------
* Define class `InteractiveJudge` using the API described below.
"""

from __future__ import annotations
import random


# =============================================================================
# A) Non-interactive checker (keep if the problem is NOT interactive)
# =============================================================================
def is_accepted(input_data: str, output: str, expected: str) -> bool:
    """
    Decide whether `output` is correct for *input_data*.

    Adapt when multiple outputs are possible, whitespace differences
    are irrelevant, etc.
    """
    return output == expected


# =============================================================================
# B) Interactive judge (keep if the problem IS interactive)
# =============================================================================
class InteractiveJudge:
    """
    Skeleton for writing an interactive judge.

    Attributes
    ----------
    init_input : str
        First block sent to the contestant.
    finished : bool
        Set to **True** when no further interaction is necessary.
    accepted : bool
        Set to **True** if the contestant ultimately solves the task.

    Method
    ------
    next_input(output: str) -> str
        Called each time the contestant outputs a line.
        Must return the next line for the contestant (with newline).
    """

    def __init__(self) -> None:
        self.N = random.randint(1, 1000)
        self.limit = 2 * self.N + 1
        self.init_input: str = f"{self.N}\\n"
        self.finished: bool = False
        self.accepted: bool = False
        self._used = [False] * (self.limit + 1)

    def next_input(self, output: str) -> str:
        """
        Process one contestant line and return the judge's reply.
        """
        s = output.strip()
        if not s.isdigit():
            self.finished = True
            self.accepted = False
            return "0\\n"

        x = int(s)
        if not (1 <= x <= self.limit) or self._used[x]:
            self.finished = True
            self.accepted = False
            return "0\\n"

        self._used[x] = True
        for y in range(1, self.limit + 1):
            if not self._used[y]:
                self._used[y] = True
                return f"{y}\\n"

        self.finished = True
        self.accepted = True
        return "0\\n"
'''

NAIVE_TEMPLATE = '''"""
naive.py
========
Reference (slow but correct) solution template.

Two usage patterns
------------------
* **Import-mode** (default): tester imports this file and calls `solve()`.
* **Script-mode**          : run tester with `--naive-script` – in that
  case the `__main__` block is executed as a standalone program.
"""

from __future__ import annotations
import sys


def solve(input_data: str) -> str:
    """
    Compute the correct answer for *input_data*.

    Parameters
    ----------
    input_data : str
        Exactly what would appear on STDIN for one case.

    Returns
    -------
    str
        Output string, **including** its trailing newline.
    """
    return input_data

    # TODO: Implement real solution here.


def _main_script() -> None:
    """Entrypoint when executed as `python naive.py`."""
    data = sys.stdin.read()
    sys.stdout.write(solve(data))


if __name__ == "__main__":
    _main_script()
'''

TESTER_TEMPLATE = '''#!/usr/bin/env python3
"""
tester.py
=========
Tiny *driver script* that invokes the reusable tester
(`cplib.tools.tester`) for the current problem directory.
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


def main() -> None:
    run_tester(**CONFIG)


if __name__ == "__main__":
    main()
'''
