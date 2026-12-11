"""Emitter profiles select how IR is rendered into Java projects.

A profile contributes three things without touching generator logic:

1. Maven dependency fragments (dependencyManagement + per-module deps);
2. class / field / method annotations and their imports;
3. optional template overrides resolved through the layered template engine.

The built-in ``plain-java`` profile reproduces the historical, dependency-free
output byte-for-byte semantics. ``spring-boot`` demonstrates the SPI.
"""

from __future__ import annotations

from ir_engine.emitters.base import EmitterProfile
from ir_engine.emitters.hades import HadesProfile
from ir_engine.emitters.plain import PlainJavaProfile
from ir_engine.emitters.spring_boot import SpringBootProfile

DEFAULT_PROFILE_NAME = "plain-java"

_PROFILES: dict[str, type[EmitterProfile]] = {
    "plain-java": PlainJavaProfile,
    "spring-boot": SpringBootProfile,
    "hades": HadesProfile,
}


def available_profiles() -> tuple[str, ...]:
    return tuple(_PROFILES)


def get_profile(name: str | EmitterProfile | None) -> EmitterProfile:
    if isinstance(name, EmitterProfile):
        return name
    if name is None:
        return PlainJavaProfile()
    try:
        return _PROFILES[name]()
    except KeyError as error:
        raise ValueError(
            f"unknown emitter profile: {name!r}; "
            f"available: {', '.join(_PROFILES)}"
        ) from error


__all__ = [
    "EmitterProfile",
    "HadesProfile",
    "PlainJavaProfile",
    "SpringBootProfile",
    "DEFAULT_PROFILE_NAME",
    "available_profiles",
    "get_profile",
]
