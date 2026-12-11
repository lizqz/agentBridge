"""Default Java 8 emitter profile.

Framework-free and dependency-free by default; the only exception is when the
IR declares a non-NONE cryptography scheme, in which case the SM/AES primitives
need BouncyCastle, so ``bcprov`` is added to the impl module on demand.
"""

from __future__ import annotations

from typing import Any

from ir_engine.emitters.base import EmitterProfile

BCPROV_VERSION = "1.78.1"

_CRYPTO_SCHEMES = {"STATIC_SM4_ECB", "ENVELOPE_SM2_SM4", "SYMMETRIC", "ENVELOPE"}


class PlainJavaProfile(EmitterProfile):
    """Historical generator behaviour: no framework, external deps only for crypto."""

    name = "plain-java"
    template_subdir = None

    def module_dependency_xml(
        self,
        module_key: str,
        project: dict[str, Any],
        *,
        ir: dict[str, Any] | None = None,
    ) -> str:
        if module_key != "impl":
            return ""
        schemes = {
            str(policy.get("schemeId") or "").upper()
            for policy in ((ir or {}).get("cryptography") or {}).get("policies") or []
            if isinstance(policy, dict)
        }
        if not schemes & _CRYPTO_SCHEMES:
            return ""
        return (
            "        <dependency>\n"
            "            <groupId>org.bouncycastle</groupId>\n"
            "            <artifactId>bcprov-jdk15to18</artifactId>\n"
            f"            <version>{BCPROV_VERSION}</version>\n"
            "        </dependency>"
        )
