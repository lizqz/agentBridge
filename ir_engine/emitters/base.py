"""Emitter profile SPI.

Profiles are immutable declarative hooks consumed by the deterministic
generator. They must never call LLMs or perform IO beyond reading template
files through the :class:`~ir_engine.templating.TemplateEngine`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Logical template kinds used by the generator; mapped to file names by the
# active profile so profiles can replace individual templates.
DEFAULT_TEMPLATES: dict[str, str] = {
    "empty-class": "empty-class.java.tpl",
    "dto": "dto.java.tpl",
    "api": "api.java.tpl",
    "context": "context.java.tpl",
    "manager": "manager.java.tpl",
    "interact": "interact.java.tpl",
    "repository": "repository.java.tpl",
    "repository-inmemory": "repository_inmemory.java.tpl",
    "exception-handler": "exception_handler.java.tpl",
    "token-service": "token_service.java.tpl",
    "token-store": "token_store.java.tpl",
    "controller-test": "controller_test.java.tpl",
    "entry": "entry.java.tpl",
    "constants": "constants.java.tpl",
    "code-table": "code-table.java.tpl",
    "downstream": "downstream.java.tpl",
    "root-pom": "root-pom.xml.tpl",
    "module-pom": "module-pom.xml.tpl",
}


@dataclass(frozen=True)
class EntryAnnotationHooks:
    """Annotation contributions for a generated entry class."""

    class_annotations: tuple[str, ...] = ()
    method_annotations: tuple[str, ...] = ()
    extra_imports: tuple[str, ...] = ()
    #: Annotation rendered inline before the request parameter type.
    parameter_annotations: tuple[str, ...] = ()


@dataclass(frozen=True)
class EmitterProfile:
    """Declarative emitter profile. Subclass/override fields to specialise."""

    #: Profile identifier persisted into generation-manifest.json.
    name: str = "plain-java"
    #: Sub-directory under ir_engine/templates/ checked before base templates.
    template_subdir: str | None = None
    #: Per-kind overrides of template file names (resolved on search path).
    template_overrides: dict[str, str] = field(default_factory=dict)

    # -- Maven -------------------------------------------------------------

    def dependency_management_xml(self, project: dict[str, Any]) -> str:
        """Raw XML inserted into the root pom <dependencyManagement>."""
        return ""

    def module_dependency_xml(
        self,
        module_key: str,
        project: dict[str, Any],
        *,
        ir: dict[str, Any] | None = None,
    ) -> str:
        """Extra <dependency> elements (already indented) for a module pom."""
        return ""

    # -- Scaffold resources -------------------------------------------------

    def scaffold_resource_overrides(
        self,
        *,
        ir: dict[str, Any] | None = None,
        project: dict[str, Any] | None = None,
    ) -> dict[str, str | None]:
        """Override scaffold resources; a ``None`` value removes the default file.

        ``ir`` lets a profile render resources such as ``application.yml`` from
        the confirmed IR instead of hardcoding socket/XML/GBK defaults.
        """
        return {}

    def module_build_xml(self, module_key: str, project: dict[str, Any]) -> str:
        """Extra <build> block for a module pom (for example packaging plugins)."""
        return ""

    # -- Java annotations --------------------------------------------------

    def dto_class_annotations(
        self, message_format: str = "JSON", class_name: str = ""
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return (class-level annotations, required import statements)."""
        return (), ()

    def dto_field_annotations(
        self, field_def: dict[str, Any], message_format: str = "JSON"
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return (field-level annotations, required import statements)."""
        return (), ()

    def entry_annotations(
        self,
        entry_type: str,
        communication: dict[str, Any],
        transaction: dict[str, Any],
    ) -> EntryAnnotationHooks:
        """Annotation contributions for entry classes (Controller/Handler)."""
        return EntryAnnotationHooks()

    # -- Post processing ---------------------------------------------------

    def formatter_command(self) -> list[str] | None:
        """External formatter argv applied to emitted Java files, if present."""
        return None

    # -- Template resolution ----------------------------------------------

    def template(self, kind: str) -> str:
        return self.template_overrides.get(kind, DEFAULT_TEMPLATES[kind])
