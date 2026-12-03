"""Deterministic template resolution and rendering.

Resolution order (OpenAPI Generator style override directories):

    1. caller-supplied override directories (``--template-dir``)
    2. emitter profile template sub-directory (``templates/<profile>/``)
    3. built-in base templates (``templates/``)

Two engines are supported:

- ``*.tpl``  — stdlib ``string.Template`` (``${name}``), byte-stable, no deps
- ``*.j2``   — Jinja2 with whitespace controls pinned for deterministic output

Only files physically present in an earlier directory override later ones;
teams therefore ship only the templates they need to change.
"""

from __future__ import annotations

from pathlib import Path
from string import Template
from typing import Any, Iterable, Sequence

BUILTIN_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
JINJA_EXTENSIONS = (".j2", ".jinja2")


class TemplateNotFoundError(FileNotFoundError):
    """Raised when a template cannot be resolved on any search path."""


def _jinja_environment(search_dirs: Sequence[Path]):
    from jinja2 import Environment, FileSystemLoader

    loader = FileSystemLoader([str(path) for path in search_dirs if path.is_dir()])
    # 代码模板禁止 HTML 转义（@JsonProperty 中的引号必须原样输出）。
    return Environment(
        loader=loader,
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=False,
    )


class TemplateEngine:
    """Resolve template names against layered directories and render them."""

    def __init__(
        self,
        *,
        override_dirs: Iterable[Path] = (),
        profile_subdir: str | None = None,
        fallback_subdirs: Iterable[str] = (),
        base_dir: Path | None = None,
    ) -> None:
        self.base_dir = (base_dir or BUILTIN_TEMPLATE_DIR).resolve()
        self.override_dirs = tuple(
            Path(item).resolve() for item in override_dirs if item is not None
        )
        self.profile_dir = (
            (self.base_dir / profile_subdir).resolve() if profile_subdir else None
        )
        #: 派生画像可复用父画像目录下的模板（例如 hades 复用 spring-boot 的公共设施模板）。
        self.fallback_dirs = tuple(
            (self.base_dir / name).resolve() for name in fallback_subdirs
        )

    @property
    def search_dirs(self) -> tuple[Path, ...]:
        dirs = self.override_dirs
        if self.profile_dir is not None:
            dirs = dirs + (self.profile_dir,)
        dirs = dirs + self.fallback_dirs
        return dirs + (self.base_dir,)

    def resolve(self, template_name: str) -> Path:
        for directory in self.search_dirs:
            candidate = directory / template_name
            if candidate.is_file():
                return candidate
        searched = "\n- ".join(str(item) for item in self.search_dirs)
        raise TemplateNotFoundError(
            f"template not found: {template_name}; searched:\n- {searched}"
        )

    def render(self, template_name: str, values: dict[str, Any]) -> str:
        path = self.resolve(template_name)
        source = path.read_text(encoding="utf-8")
        if path.suffix in JINJA_EXTENSIONS or path.name.endswith(".tpl.j2"):
            env = _jinja_environment(self.search_dirs)
            template = env.from_string(source)
            return template.render(**values)
        return Template(source).substitute(values)
