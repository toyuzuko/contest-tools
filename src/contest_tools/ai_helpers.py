"""Guarded generation and smoke checks for independent local test helpers."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from contest_tools import ai, judging, safety
from contest_tools.templates import load_template_bundle
from contest_tools.workspace import require_workspace_root

FILES = {
    "interactive": "interactive_judge.py",
    "special_judge": "spj.py",
    "generator": "generator.py",
    "naive": "naive.py",
}
ERRORS = {
    "interactive": "JUDGE_ERROR",
    "special_judge": "JUDGE_ERROR",
    "generator": "GENERATOR_ERROR",
    "naive": "REFERENCE_ERROR",
}


def judge_model(config, args, solver=None):
    provider = getattr(args, "judge_provider", None) or config.judge_provider
    model = getattr(args, "judge_model", None)
    if not model and (not provider or provider == config.judge_provider):
        model = config.judge_model
    if solver is None:
        provider = args.provider or provider
        model = args.model or (model if not args.provider or args.provider == config.judge_provider else None)
    else:
        provider = provider or solver[0]
        if not model and provider == solver[0]:
            return solver
    return ai.resolve_provider_and_model(config, provider=provider, model=model)


def prompt_for(task, kind):
    if kind in ("interactive", "special_judge"):
        return ai.build_auxiliary_judge_prompt(task, mode=kind)
    requirement = {
        "generator": (
            "Write generator.py. Define generate_testcase() -> str to generate SMALL valid randomized inputs "
            "including edge cases for a brute force solver. Use Python random without reseeding. "
            "Define is_valid_input(data: str) -> bool to check all constraints, returning False on malformed input. "
            "Optionally define generate_max_testcase() -> str for stress tests."
        ),
        "naive": (
            "Write naive.py. Define solve(input_data: str) -> str. Use an independent, simple correct "
            "brute force algorithm for small valid inputs. Return the expected output including a trailing newline."
        ),
    }[kind]
    return f"{requirement}\nReturn only a Python module. No top-level execution or I/O.\nProblem statement:\n{ai.read_problem_statement(task)}"


_PROBE = """
import json, random, runpy, sys
random.seed(0)
kind = sys.argv[1]
m = runpy.run_path('candidate.py')
if kind == 'interactive':
    for seed in (0, 1):
        random.seed(seed)
        judge = m['InteractiveJudge']()
        assert isinstance(judge.init_input, str) and not judge.finished and not judge.accepted
        reply = judge.next_input('@@invalid-query@@\\n')
        assert isinstance(reply, str) and not judge.accepted
        assert judge.finished or getattr(judge, 'protocol_error', None)
elif kind == 'generator':
    for _ in range(5):
        data = m['generate_testcase']()
        assert isinstance(data, str) and data.strip() and m['is_valid_input'](data) is True
    assert m['is_valid_input']('@@invalid-input@@') is False
else:
    assert callable(m['solve'])
    for data, answer in json.load(sys.stdin):
        output = m['solve'](data)
        assert isinstance(output, str)
        if answer is not None:
            assert output.split() == answer.split(), 'reference disagrees with sample'
print('CT_PROBE_OK')
"""


def check(task, kind, source):
    issues = ai.validate_auxiliary_code(source)
    if kind != "special_judge":
        issues.extend(ai.validate_generated_code(source))
    if issues:
        return issues
    if kind == "special_judge":
        return judging.validate(task, source)
    samples = []
    if kind == "naive":
        exact = (
            not judging.multiple_outputs(task)
            and judging.classify(task, ai.AITestDirective()).mode == "normal"
        )
        samples = [(i, o if exact else None) for i, o in ai.collect_samples(task) if len(i) <= 512][:3]
    with TemporaryDirectory(prefix="ct-validate-") as tmp:
        (Path(tmp) / "candidate.py").write_text(source, encoding="utf-8")
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", _PROBE, kind],
                cwd=tmp,
                env={},
                input=json.dumps(samples),
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=5,
            )
        except subprocess.TimeoutExpired:
            return [f"{kind} smoke check timed out"]
        if result.returncode or result.stdout.strip() != "CT_PROBE_OK":
            return [f"{kind} smoke check failed: {result.stderr[-600:]}"]
    return []


def generated_here(task, path):
    state = safety.read_state(task / ".ct-local/generated.json")
    return (
        path.is_file() and not path.is_symlink() and state.get(safety.digest(path.read_bytes())) == path.name
    )


def generate(task, kind, *, mode, provider, model, config, request, force=False, feedback=""):
    path = task / FILES[kind]
    safety.require_ai(task.parent, mode)
    if path.is_symlink() or (path.exists() and not force):
        raise SystemExit(f"{ERRORS[kind]}: {path.name} exists. Inspect it before replacing with --force.")
    if kind == "special_judge":
        judging.sample_inputs(task)
    base = prompt_for(task, kind)
    prompt = base + (f"\nPrevious helper failed:\n{feedback[:1200]}" if feedback else "")
    for attempt in range(1, config.max_attempts + 1):
        print(f"Generating {path.name} using {provider} / {model} ({attempt}/{config.max_attempts})")
        safety.require_ai(task.parent, mode)
        response = request(
            provider=provider, model=model, prompt=prompt, config=config, system=ai.JUDGE_SYSTEM
        )
        safety.require_ai(task.parent, mode)
        source = f"# Generated by contest-tools.\n# AI provider: {provider}\n" + ai.extract_code(
            response.text
        )
        issues = ["generation timed out"] if response.timed_out else check(task, kind, source)
        if not issues:
            return source
        prompt = ai.build_retry_prompt(
            base,
            previous_code=source,
            feedback="\n".join(issues),
            attempt=attempt,
            failure_label="helper verification",
        )
    raise SystemExit(f"{ERRORS[kind]}: generated {path.name} failed checks:\n" + "\n".join(issues))


def install(task, kind, source):
    if kind in ("interactive", "special_judge"):
        judging.save(task, source, mode=kind)
    else:
        path = task / FILES[kind]
        with TemporaryDirectory(dir=task) as tmp:
            staged = Path(tmp) / path.name
            staged.write_text(source, encoding="utf-8")
            staged.replace(path)
        safety.remember_generated(task, path)
    print(f"Verified and saved {task / FILES[kind]}")


def prepare(task, kind, *, missing_only=False, **kwargs):
    kinds = ("generator", "naive") if kind == "tester" else (kind,)
    if (
        kind in ("generator", "naive", "tester")
        and judging.classify(task, ai.AITestDirective()).mode == "interactive"
    ):
        raise SystemExit("Use ct ai judge --interactive for interactive tasks")
    if missing_only:
        defaults = load_template_bundle(None)
        for k in kinds:
            path = task / FILES[k]
            if path.is_file() and path.read_text(encoding="utf-8") == defaults.read(k):
                raise SystemExit(f"{ERRORS[k]}: {path.name} is a template. Edit it or use ct ai {k} --force.")
    selected = [k for k in kinds if not (missing_only and (task / FILES[k]).exists())]
    if not kwargs.get("force"):
        for k in selected:
            if (task / FILES[k]).exists():
                raise SystemExit(f"{ERRORS[k]}: {FILES[k]} exists. Inspect it before replacing with --force.")
    scaffolds = {}
    if kind == "tester":
        templates = load_template_bundle(require_workspace_root(task, None))
        for name in ("tester", "judge"):
            path = task / f"{name}.py"
            if not path.exists() and not path.is_symlink():
                scaffolds[path] = templates.read(name)
    # Finish verification of the entire batch before replacing any files.
    sources = {k: generate(task, k, **kwargs) for k in selected}
    safety.require_ai(task.parent, kwargs["mode"])
    for k, source in sources.items():
        install(task, k, source)
    for path, source in scaffolds.items():
        with path.open("x", encoding="utf-8") as file:
            file.write(source)
