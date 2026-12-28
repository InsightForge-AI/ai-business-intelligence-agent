"""Settings, read from INSIGHTFORGE_* environment variables."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(f"INSIGHTFORGE_{name}") or default


@dataclass(frozen=True)
class Settings:
    mode: str = field(default_factory=lambda: _env("MODE", "auto"))
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "ollama"))
    llm_url: str = field(default_factory=lambda: _env("LLM_URL", "http://127.0.0.1:11434"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "qwen3:4b-instruct"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", ""), repr=False)
    llm_timeout: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT", "120")))
    max_steps: int = field(default_factory=lambda: int(_env("MAX_STEPS", "6")))
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "data")))
    max_upload_mb: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_MB", "25")))
