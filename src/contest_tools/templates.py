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


def load_template_bundle(workspace_root: Path | None) -> TemplateBundle:
    if workspace_root is None:
        return TemplateBundle(workspace_root=None, overrides={})

    config_path = workspace_root / CONFIG_FILE_NAME
    if not config_path.is_file():
        return TemplateBundle(workspace_root=workspace_root, overrides={})

    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"failed to parse {config_path}: {exc}") from exc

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
