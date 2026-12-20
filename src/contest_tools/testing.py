"""Adapter for cplib's public tester API. Keep verdicts separate from process success."""

from __future__ import annotations

import argparse
import random
import subprocess
import threading
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cplib.tools.tester import CaseResult

from contest_tools import cases, judging, safety
from contest_tools.workspace import write_json

COMPARISONS = ("exact", "tokens", "numeric", "unordered_tokens", "unordered_lines", "custom")
HELPER_ERRORS = ("JUDGE_ERROR", "GENERATOR_ERROR", "REFERENCE_ERROR")
REPLAY_OPTIONS = (
    "comparison",
    "abs_tol",
    "rel_tol",
    "timeout",
    "naive_script",
    "generator_timeout",
    "judge_timeout",
    "reference_timeout",
)
HELPER_PATHS = ("solution", "judge", "generator", "naive")
DEFAULT_JUDGE = Path(__file__).parent / "assets/default/judge.py"
# Tester seeds the process-wide random module. Keep simultaneous batch tests independent.
_LOCK = threading.RLock()


@contextmanager
def isolated_random():
    with _LOCK:
        state = random.getstate()
        try:
            yield
        finally:
            random.setstate(state)


def seeds(value: str) -> list[int]:
    try:
        return [int(s) for s in value.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("expected comma-separated integer seeds") from None


def add_options(parser):
    parser.add_argument("--compare", choices=COMPARISONS)
    parser.add_argument("--abs-tol", type=float)
    parser.add_argument("--rel-tol", type=float)
    parser.add_argument("--judge", help="cplib Python module file, relative to the task")
    parser.add_argument("--judge-timeout", type=float)
    parser.add_argument("--python-executable")
    parser.add_argument("--interactive", action="store_true", help="use cplib InteractiveJudge")
    parser.add_argument("--cases", type=int)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--seed", type=int)
    group.add_argument("--seeds", type=seeds, help="comma-separated base seeds")
    group.add_argument("--case-seed", type=int, help="reproduce one independent case")
    parser.add_argument("--log-format", choices=("text", "json", "both"))


def overrides(args):
    options = {}
    for field in (
        "judge",
        "judge_timeout",
        "generator_timeout",
        "reference_timeout",
        "abs_tol",
        "rel_tol",
        "solution",
        "python_executable",
        "timeout",
        "log_format",
    ):
        if (value := getattr(args, field, None)) is not None:
            options[field] = value
    for field in ("verbose", "stop_on_failure", "naive_script", "interactive", "independent_case_seeds"):
        if getattr(args, field, False):
            options[field] = True
    for field, key in (("cases", "num_of_cases"), ("seed", "random_seed"), ("tester_mode", "mode")):
        if (value := getattr(args, field, None)) is not None:
            options[key] = value
    if options.get("judge") and not options.get("interactive"):
        options["comparison"] = "auto"
    if compare := getattr(args, "compare", None):
        options["comparison"] = "auto" if compare == "custom" else compare
    if getattr(args, "seeds", None) or options.get("interactive"):
        options["independent_case_seeds"] = True
    return options


def configure(task, args, config):
    config = dict(config)
    if config.get("num_of_cases", 1) < 1:
        raise SystemExit("--cases must be positive")
    if getattr(args, "case_seed", None) is not None and getattr(args, "cases", None) is not None:
        raise SystemExit("--case-seed runs one case and conflicts with --cases")
    interactive = config.get("interactive", False)
    if (interactive or getattr(args, "interactive", False)) and (
        getattr(args, "compare", None) or getattr(args, "tester_mode", None)
    ):
        raise SystemExit("--interactive cannot use a batch comparison or --mode")
    if (
        not interactive
        and config.get("mode") == "cases"
        and any(getattr(args, k, None) is not None for k in ("cases", "case_seed", "seed", "seeds"))
    ):
        raise SystemExit("fixed cases do not accept case counts or seeds")
    if getattr(args, "judge", None) and getattr(args, "compare", None) not in (None, "custom"):
        raise SystemExit("--judge requires custom comparison")
    if any(getattr(args, k, None) is not None for k in ("abs_tol", "rel_tol")):
        if config.get("comparison", "numeric") != "numeric":
            raise SystemExit("tolerances require numeric comparison")
        config["comparison"] = "numeric"
    config.setdefault("solution", "main.py")
    config.setdefault(
        "judge",
        "interactive_judge.py" if interactive and (task / "interactive_judge.py").exists() else "judge.py",
    )
    config.setdefault("generator", "generator.py")
    config.setdefault("naive", "naive.py")
    if config.pop("use_spj", False):
        if judging.saved_mode(task, args) != "special_judge":
            raise SystemExit("Missing saved special judge")
        safety.guard_script(args, task, task / "spj.py")
        adapter = safety.local(task) / "spj_adapter.py"
        source = (
            "from pathlib import Path\nfrom contest_tools.judge_runner import check\n"
            "def is_accepted(data, output, expected):\n"
            "    return check(Path(__file__).parent.parent / 'spj.py', data, output, expected)\n"
        )
        if adapter.is_symlink() or (adapter.exists() and adapter.read_text() != source):
            raise SystemExit("Unexpected local judge adapter")
        if not adapter.exists():
            adapter.write_text(source)
        config.update(comparison="auto", judge=str(adapter))
    active = {"solution"}
    mode = config.get("mode", "random")
    if interactive:
        config.setdefault("independent_case_seeds", True)
        active.add("judge")
    else:
        if mode != "cases":
            active.add("generator")
        if mode == "random":
            active.add("naive")
        # Fixed cases and stress runs may need is_valid when there is no reference output.
        if mode != "random" or config.get("comparison", "auto") == "auto":
            active.add("judge")
    for field in HELPER_PATHS:
        name = str(config[field])
        if field != "solution" and not name.endswith(".py") and "/" not in name:
            # Dotted imports are supported in trusted tester.py configurations.
            if field == "judge" and getattr(args, "judge", None):
                raise SystemExit("--judge requires a Python file")
            continue
        path = (task / name).resolve()
        if path.is_file():
            if field in active:
                safety.guard_script(args, task, path)
        elif field == "solution":
            raise SystemExit(f"Script not found: {path}")
        elif field == "judge":
            if (
                interactive
                or getattr(args, "judge", None)
                or getattr(args, "compare", None) == "custom"
                or name != "judge.py"
            ):
                raise SystemExit(f"Judge not found: {path}")
            path = DEFAULT_JUDGE
        config[field] = str(path)
    for limit in ("judge_timeout", "reference_timeout", "generator_timeout"):
        if config.get(limit) is None:
            config[limit] = 5.0
    config["log_dir"] = str(task / config.get("log_dir", "log"))
    config["cases_dir"] = str(task / config.get("cases_dir", "cases"))
    return config


def save_failure(task, case: CaseResult, config):
    root = safety.local(task) / "failures"
    root.mkdir(exist_ok=True)
    number = max((int(p.name) for p in root.iterdir() if p.name.isdecimal()), default=0) + 1
    folder = root / f"{number:03}"
    folder.mkdir()
    # Only retain replay parameters, never executable commands from a log.
    replay = {key: config[key] for key in REPLAY_OPTIONS if key in config}
    if config["judge"] == str(task / ".ct-local/spj_adapter.py"):
        replay["use_spj"] = True
    for key in HELPER_PATHS:
        path = Path(config[key])
        if path.is_absolute() and path.parent == task:
            replay[key] = path.name
    write_json(
        folder / "info.json",
        dict(
            seed=case.random_seed,
            case=case.case_id,
            case_seed=case.case_seed,
            mode=case.mode,
            status=case.verdict.name,
            stage=case.stage,
            diagnostic=case.diagnostic,
            query_count=case.query_count,
            query_limit=case.query_limit,
            replay=replay,
        ),
    )
    for label, value in (
        ("input", case.input_data),
        ("output", case.output),
        ("expected", case.expected_output),
        ("error", case.stderr),
    ):
        if value is not None:
            (folder / f"{label}.txt").write_text(value, encoding="utf-8")
    if case.dialogue:
        write_json(folder / "dialogue.json", {"dialogue": case.dialogue, "final_answer": case.final_answer})
    print(f"Saved failure {number} ({case.verdict.name}, seed={case.random_seed}, case={case.case_id})")


def describe(case: CaseResult):
    lines = [f"{case.verdict.name} {case.filename or f'case #{case.case_id}'} seed={case.random_seed}"]
    if case.case_seed is not None:
        lines.append(f"case_seed={case.case_seed}")
    if not case.passed:
        for key in ("stage", "diagnostic", "input_data", "output", "expected_output", "stderr", "dialogue"):
            value = getattr(case, key)
            if value or (value == "" and key != "stderr"):
                lines.append(f"{key}: {str(value)[:1200]}")
    return "\n".join(lines)


class TestFailure(subprocess.CalledProcessError):
    def __init__(self, verdict, output):
        super().__init__(1, ["cplib", "test"], output=output)
        self.verdict = verdict


def run(task, args, config, *, verify=True, save=False):
    try:
        from cplib.tools.tester import Result, Tester

        if not hasattr(Tester, "run_report"):
            raise ImportError("Tester.run_report is missing")
    except ImportError as exc:
        raise SystemExit(f"Update ../cplib to use structured tester reports: {exc}") from None

    config = configure(task, args, config)
    counts = Counter()
    examples = {}
    case_seed = getattr(args, "case_seed", None)

    def collect(case):
        name = case.verdict.name
        counts[name] += 1
        if case.verdict != Result.AC and name not in examples:
            examples[name] = describe(case)
        if config.get("verbose") or not case.passed:
            print(describe(case))
        if save and not case.passed:
            save_failure(task, case, config)

    with isolated_random():
        for seed in getattr(args, "seeds", None) or [config.get("random_seed", 0)]:
            config["random_seed"] = seed
            try:
                tester = Tester(**config)
                if case_seed is not None:
                    collect(tester.run_case(case_seed=case_seed))
                    break
                report = tester.run_report(retain="none", on_case=collect)
            except (ValueError, TypeError, OSError) as exc:
                raise SystemExit(f"cplib test failed: {exc}") from None
            if report.slowest_case is not None:
                print(f"Slowest: {report.slowest_elapsed:.4f}s (case #{report.slowest_case})")
            if report.query_cases:
                print(
                    f"Queries seed={seed} min={report.query_min} max={report.query_max} mean={report.query_mean:.2f}"
                )
            if report.json_dir:
                print(f"JSON logs: {report.json_dir}")
            if config.get("stop_on_failure") and not report.passed:
                break
    print("cplib:", " ".join(f"{k}={v}" for k, v in counts.items()))
    if not counts:
        raise TestFailure("UNCHECKED", "No cases executed")
    for verdict in (*HELPER_ERRORS, *examples):
        if verdict in examples and (verify or verdict != "UNCHECKED"):
            raise TestFailure(verdict, examples[verdict])
    return dict(counts)


def use_cplib(args):
    requested = any(
        getattr(args, key, None) is not None
        for key in (
            "compare",
            "judge",
            "abs_tol",
            "rel_tol",
            "judge_timeout",
            "python_executable",
            "log_format",
            "cases",
            "seeds",
            "seed",
            "case_seed",
        )
    ) or getattr(args, "interactive", False)
    backend = getattr(args, "backend", None)
    if backend == "oj" and requested:
        raise SystemExit("cplib test options cannot be combined with --backend oj")
    if not requested and backend != "cplib":
        return False
    if getattr(args, "ahc", False) or args.interactive_judge or args.judge_command:
        raise SystemExit("cplib cannot use --ahc, --interactive-judge or --judge-command")
    if getattr(args, "interactive", False):
        if (
            args.error
            or getattr(args, "suite", "all") != "all"
            or getattr(args, "on_save", False)
            or any(getattr(args, k, None) is not None for k in ("abs_tol", "rel_tol", "compare"))
        ):
            raise SystemExit("--interactive cannot use comparison options, case filters or --on-save")
    elif any(getattr(args, k, None) is not None for k in ("cases", "seeds", "seed", "case_seed")):
        raise SystemExit("case counts and seeds require --interactive or ct random test")
    return True


def fixed_or_interactive(task, script, args):
    config = overrides(args)
    config.update(
        solution=str(script),
        log_dir=str(safety.local(task) / "tests"),
        log_format=config.get("log_format", "json"),
    )
    if getattr(args, "use_spj", False):
        config["use_spj"] = True
    if config.get("interactive"):
        config.setdefault("num_of_cases", 1)
        return run(task, args, config, save=True)
    if args.error:
        if "abs_tol" in config or "rel_tol" in config:
            raise SystemExit("Use either --error or --abs-tol/--rel-tol")
        if config.get("comparison", "numeric") != "numeric" or getattr(args, "judge", None):
            raise SystemExit("--error requires numeric comparison")
        try:
            tolerance = float(args.error)
        except ValueError:
            raise SystemExit("invalid numeric tolerance") from None
        config.update(comparison="numeric", abs_tol=tolerance, rel_tol=tolerance)
    if "abs_tol" in config or "rel_tol" in config:
        config.setdefault("comparison", "numeric")
    config.setdefault("comparison", "auto" if getattr(args, "judge", None) else "tokens")
    suite = getattr(args, "suite", "all")
    paths = [args.case_path] if suite == "single" else cases.inputs(task, suite)
    with TemporaryDirectory(prefix="ct-inputs-") as tmp:
        for path in paths:
            for file in (path, path.with_suffix(".out")):
                if file.is_file():
                    (Path(tmp) / file.name).write_bytes(file.read_bytes())
        config.update(mode="cases", cases_dir=tmp)
        return run(task, args, config)
