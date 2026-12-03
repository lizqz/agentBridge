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
    #: 父画像模板目录，仅当本画像缺少该模板时兜底使用。
    template_fallback_subdirs: tuple[str, ...] = ()
    #: Per-kind overrides of template file names (resolved on search path).
    template_overrides: dict[str, str] = field(default_factory=dict)

    #: Whether the profile emits the layered manager/impl/entry skeleton.
    layered: bool = False
    #: DTO base class names (also used as generated message-head class names).
    request_base_class: str = "BaseRequest"
    response_base_class: str = "BaseResponse"
    #: Optional parent classes for the generated message-head base classes.
    request_base_extends: str = ""
    response_base_extends: str = ""
    #: Emit per-entry controller tests.
    generate_entry_tests: bool = False
    #: Emit security/TokenService placeholders when a token field exists.
    token_support: bool = False
    #: Emit only the framework-specific skeleton (boot class + resources).
    minimal_skeleton: bool = False
    #: Suffix appended to the root artifact id (for example ``-app``).
    root_artifact_suffix: str = ""
    #: Root/module POM version.
    project_version: str = "1.0.0-SNAPSHOT"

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

    def module_properties_xml(
        self, module_key: str, project: dict[str, Any]
    ) -> str:
        """Extra <properties> block for a module pom."""
        return ""

    def extra_module_files(
        self,
        *,
        module_key: str,
        ir: dict[str, Any] | None = None,
        project: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        """Extra files keyed by path relative to the module root."""
        return {}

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
        if kind in self.template_overrides:
            return self.template_overrides[kind]
        return DEFAULT_TEMPLATES[kind]
