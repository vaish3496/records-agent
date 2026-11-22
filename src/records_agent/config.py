"""Paths, model factory and other settings."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.language_models import BaseChatModel

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
SCENARIO_DATA_DIR = DATA_DIR / "scenarios"  # extra fictional records for test scenarios
SCENARIO_DOCUMENTS_DIR = SCENARIO_DATA_DIR / "documents"  # contents of seeded case documents, <docId>.pdf|.txt
POLICY_DIR = ROOT / "policies"  # enforced per-firm execution settings, maintained by people
STUBS_DIR = ROOT / "stubs"
SKILLS_DIR = ROOT / "skills"
VAR_DIR = ROOT / "var"
DB_PATH = Path(os.environ.get("RECORDS_AGENT_DB", VAR_DIR / "records_agent.db"))

load_dotenv(ROOT / ".env")

MAIN_MODEL = os.environ.get("RECORDS_AGENT_MODEL", "anthropic/claude-sonnet-5.5")
FAST_MODEL = os.environ.get("RECORDS_AGENT_FAST_MODEL", "anthropic/claude-haiku-5.5")

# Firm memory changes are applied when the curator scores them at or above this (1-5 scale).
CURATOR_THRESHOLD = 3


def chat_model(model: str = MAIN_MODEL, **kwargs) -> BaseChatModel:
    """Chat model via OpenRouter, or directly via Anthropic when ANTHROPIC_API_KEY is set."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        from langchain_anthropic import ChatAnthropic

        # OpenRouter slugs look like "anthropic/claude-sonnet-5.5"; Anthropic ids like "claude-sonnet-5-5".
        anthropic_id = model.split("/", 1)[-1].replace(".", "-")
        return ChatAnthropic(model=anthropic_id, **kwargs)

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        base_url="https://openrouter.ai/api/v1",
        api_key=os.environ["OPEN_ROUTER_API_KEY"],
        **kwargs,
    )
