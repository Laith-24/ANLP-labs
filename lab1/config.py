"""Environment-based configuration; credentials never enter prompts or traces."""
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT = Path(__file__).resolve().parents[1]


def load_environment():
    # Process environment wins, then private local settings, then .env.
    load_dotenv(PROJECT / ".env.local")
    load_dotenv(PROJECT / ".env")


def workspace_root() -> Path:
    load_environment()
    path = Path(os.getenv("WORKSPACE_ROOT", "workspace"))
    return (PROJECT / path).resolve() if not path.is_absolute() else path.resolve()


def model_settings() -> dict:
    load_environment()
    key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    base = os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL")
    model = os.getenv("LLM_MODEL") or os.getenv("OPENAI_MODEL") or "qwen3.8-27b"
    if not key or not base:
        raise ValueError("Set LLM_API_KEY and LLM_BASE_URL in .env.local.")
    return {"api_key": key, "base_url": base.rstrip("/"), "model": model}
