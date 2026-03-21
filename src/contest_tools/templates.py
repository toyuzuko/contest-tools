from __future__ import annotations

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

CONFIG_FILE_NAME = "contest-tools.toml"
TEMPLATE_NAMES = ("main", "generator", "judge", "naive", "tester")


def _resolve_config_path(workspace_root: Path, raw_path: str) -> Path:
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = workspace_root / candidate
    return candidate.resolve()


def _default_template_path(name: str):
    return files("contest_tools").joinpath("assets", "default", f"{name}.py")


@dataclass(frozen=True)
class TemplateBundle:
    workspace_root: Path | None
    overrides: dict[str, Path]

    def read(self, name: str) -> str:
        if name not in TEMPLATE_NAMES:
            raise SystemExit(f"unknown template name: {name}")

        override = self.overrides.get(name)
        if override is not None:
            if not override.is_file():
                raise SystemExit(f"configured template file not found for {name}: {override}")
            return override.read_text(encoding="utf-8")

        return _default_template_path(name).read_text(encoding="utf-8")


@dataclass(frozen=True)
class SubmitDefaults:
    language: str | None = None
    python_version: str | None = None
    python_interpreter: str | None = None
    wait: float | None = None
    open: bool | None = None
    yes: bool | None = None
    guess: bool | None = None


@dataclass(frozen=True)
class OpenLayout:
    command: tuple[str, ...]
    print_path: bool | None = None


def _load_config(workspace_root: Path | None) -> tuple[dict, Path | None]:
    if workspace_root is None:
        return {}, None

    config_path = workspace_root / CONFIG_FILE_NAME
    if not config_path.is_file():
        return {}, config_path

    try:
        return tomllib.loads(config_path.read_text(encoding="utf-8")), config_path
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"failed to parse {config_path}: {exc}") from exc


def load_template_bundle(workspace_root: Path | None) -> TemplateBundle:
    config, config_path = _load_config(workspace_root)
    if workspace_root is None or config_path is None:
        return TemplateBundle(workspace_root=workspace_root, overrides={})

    templates = config.get("templates", {})
    if not isinstance(templates, dict):
        raise SystemExit(f"[templates] must be a table in {config_path}")

    overrides: dict[str, Path] = {}
    template_dir: Path | None = None

    raw_directory = templates.get("directory")
    if raw_directory is not None:
        if not isinstance(raw_directory, str):
            raise SystemExit(f"templates.directory must be a string in {config_path}")
        template_dir = _resolve_config_path(workspace_root, raw_directory)

    for name in TEMPLATE_NAMES:
        raw_path = templates.get(name)
        if raw_path is not None:
            if not isinstance(raw_path, str):
                raise SystemExit(f"templates.{name} must be a string in {config_path}")
            overrides[name] = _resolve_config_path(workspace_root, raw_path)
            continue

        if template_dir is None:
            continue

        candidate = template_dir / f"{name}.py"
        if candidate.is_file():
            overrides[name] = candidate.resolve()

    return TemplateBundle(workspace_root=workspace_root, overrides=overrides)


def load_submit_defaults(workspace_root: Path | None) -> SubmitDefaults:
    config, config_path = _load_config(workspace_root)
    if workspace_root is None or config_path is None:
        return SubmitDefaults()

    submit = config.get("submit", {})
    if not isinstance(submit, dict):
        raise SystemExit(f"[submit] must be a table in {config_path}")

    def get_optional_str(key: str) -> str | None:
        value = submit.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            raise SystemExit(f"submit.{key} must be a string in {config_path}")
        return value

    def get_optional_bool(key: str) -> bool | None:
        value = submit.get(key)
        if value is None:
            return None
        if not isinstance(value, bool):
            raise SystemExit(f"submit.{key} must be a boolean in {config_path}")
        return value

    def get_optional_float(key: str) -> float | None:
        value = submit.get(key)
        if value is None:
            return None
        if not isinstance(value, (int, float)):
            raise SystemExit(f"submit.{key} must be a number in {config_path}")
        return float(value)

    return SubmitDefaults(
        language=get_optional_str("language"),
        python_version=get_optional_str("python_version"),
        python_interpreter=get_optional_str("python_interpreter"),
        wait=get_optional_float("wait"),
        open=get_optional_bool("open"),
        yes=get_optional_bool("yes"),
        guess=get_optional_bool("guess"),
    )


def load_open_layouts(workspace_root: Path | None) -> dict[str, OpenLayout]:
    config, config_path = _load_config(workspace_root)
    if workspace_root is None or config_path is None:
        return {}

    open_config = config.get("open", {})
    if not isinstance(open_config, dict):
        raise SystemExit(f"[open] must be a table in {config_path}")

    layouts = open_config.get("layouts", {})
    if not isinstance(layouts, dict):
        raise SystemExit(f"[open.layouts] must be a table in {config_path}")

    result: dict[str, OpenLayout] = {}
    for layout_name, raw_layout in layouts.items():
        if not isinstance(raw_layout, dict):
            raise SystemExit(f"open.layouts.{layout_name} must be a table in {config_path}")

        raw_command = raw_layout.get("command")
        if not isinstance(raw_command, list) or not raw_command or not all(isinstance(part, str) for part in raw_command):
            raise SystemExit(f"open.layouts.{layout_name}.command must be a non-empty string array in {config_path}")

        raw_print_path = raw_layout.get("print_path")
        if raw_print_path is not None and not isinstance(raw_print_path, bool):
            raise SystemExit(f"open.layouts.{layout_name}.print_path must be a boolean in {config_path}")

        result[layout_name] = OpenLayout(command=tuple(raw_command), print_path=raw_print_path)
    return result
