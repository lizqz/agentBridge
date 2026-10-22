"""Project-local runtime configuration."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ENV_FILE = PROJECT_ROOT / ".env"


def load_project_env(env_file: Path | None = None) -> bool:
    """Load project secrets without overriding a non-empty explicit environment."""
    for name in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_TIMEOUT",
        "DEEPSEEK_API_KEY",
    ):
        if name in os.environ and not os.environ[name].strip():
            os.environ.pop(name)
    return load_dotenv(dotenv_path=env_file or PROJECT_ENV_FILE, override=False)
