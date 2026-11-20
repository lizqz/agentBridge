"""Artifact role contracts shared by the generator and the extender.

Both paths must agree on which architecture layer each of the seven artifacts
belongs to, and on the IR decision field that names it.
"""

from __future__ import annotations

from project_distiller.models import LAYERS

ARTIFACT_ROLE_LAYERS: dict[str, str] = {
    "API_CONTRACT": "entry",
    "REQUEST_DTO": "entry",
    "RESPONSE_DTO": "entry",
    "ENTRY_CONTROLLER": "entry",
    "ORCHESTRATION": "orchestration",
    "BUSINESS_MANAGER": "business",
    "BUSINESS_CONTEXT": "business",
}

ARTIFACT_NAME_FIELDS: dict[str, str] = {
    "API_CONTRACT": "apiClassName",
    "REQUEST_DTO": "requestClassName",
    "RESPONSE_DTO": "responseClassName",
    "ENTRY_CONTROLLER": "controllerClassName",
    "ORCHESTRATION": "interactClassName",
    "BUSINESS_MANAGER": "managerClassName",
    "BUSINESS_CONTEXT": "contextClassName",
}

LAYER_CHECK_ROLES: dict[str, str] = {
    f"LAYER_ANCHOR_{layer.upper()}": layer for layer in LAYERS
}