"""Default dependency-free Java 8 emitter profile."""

from __future__ import annotations

from ir_engine.emitters.base import EmitterProfile


class PlainJavaProfile(EmitterProfile):
    """Historical generator behaviour: no framework, no external deps."""

    name = "plain-java"
    template_subdir = None
