"""Configuration for the da'vinci AG-UI backend."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Read backend/.env, then the project-root .env. Variables already set in the shell win.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if sys.platform != "emscripten":  # the browser version has no .env and no keys
    from dotenv import load_dotenv

    load_dotenv(_BACKEND_DIR / ".env")
    load_dotenv(_BACKEND_DIR.parent / ".env")


# The best mix for each provider's key. Names and rules are easy and reviewed by a person, so a small model does them.
GEMINI = {"advice": "google-gla:gemini-3.5-flash-lite", "code": "google-gla:gemini-3.8-flash", "chat": "google-gla:gemini-3.8-flash", "backup": "google-gla:gemini-4-carbon"}


def _models() -> dict[str, str]:
    """The model for each job: DAVINCI_MODEL_<JOB>, else DAVINCI_LLM_MODEL, else one that matches the key."""
    if os.getenv("DAVINCI_LLM_MODEL"):
        usual = {**dict.fromkeys(("advice", "code", "chat"), os.environ["DAVINCI_LLM_MODEL"]), "backup": ""}
    elif os.getenv("GEMINI_API_KEY"):
        usual = GEMINI
    else:
        only = "anthropic:claude-haiku-5-5" if os.getenv("ANTHROPIC_API_KEY") and not os.getenv("OPENAI_API_KEY") else "openai:gpt-4o-mini"
        usual = {**dict.fromkeys(("advice", "code", "chat"), only), "backup": ""}
    chosen = {job: os.getenv(f"DAVINCI_MODEL_{job.upper()}") or model for job, model in usual.items()}
    if chosen["backup"].lower() == "none":
        chosen["backup"] = ""
    return chosen


@dataclass(frozen=True)
class Settings:
    app_name: str = "da'vinci"
    version: str = "1.0.0"
    data_dir: Path = Path(os.getenv("DAVINCI_DATA_DIR", "./data")).resolve()
    cors_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "DAVINCI_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
        ).split(",")
        if origin.strip()
    )
    models: dict[str, str] = field(default_factory=_models)
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY") or None
    anthropic_api_key: str | None = os.getenv("ANTHROPIC_API_KEY") or None
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY") or None
    # "JEV_API_KEY" works too. The key comes from console.typesafe.ai
    jev_api_key: str | None = os.getenv("TYPESAFE_API_KEY") or os.getenv("JEV_API_KEY") or None
    jev_model: str = os.getenv("DAVINCI_JEV_MODEL") or "jev-latest"
    sample_row_count: int = int(os.getenv("DAVINCI_SAMPLE_ROWS", "120000"))

    @property
    def llm_model(self) -> str:
        """The model behind the sales tools."""
        return self.models["chat"]

    @property
    def has_llm_key(self) -> bool:
        return bool(self.openai_api_key or self.anthropic_api_key or self.gemini_api_key)


settings = Settings()
