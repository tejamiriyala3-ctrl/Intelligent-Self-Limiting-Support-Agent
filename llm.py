"""Shared settings for both agents: which model, how to reach it, what it is told."""

import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from tool_schemas import get_tool_schemas

load_dotenv(Path(__file__).parent / ".env")

BASE_URL = "https://openrouter.ai/api/v1"

# One fixed model, so every run is comparable. Change it in .env (OPENROUTER_MODEL=...).
# Don't use "openrouter/free" or "...-latest": they switch models behind your back.
MODEL = os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")

# Safety net so a runaway agent cannot run forever. This is NOT the Phase 4 step limit.
HARD_CAP = 25

# Plain on purpose. Anti-looping rules are Phase 4's job, and we need an honest baseline.
SYSTEM_PROMPT = (
    "You are a customer support agent for an online shop. You can look up orders, "
    "search orders by customer name, issue refunds and update delivery addresses "
    "using the tools provided. Help the customer with their request, then reply to them."
)


def api_key():
    """Use OPENROUTER_API_KEY, or else the first variable named OPENROUTER_API_KEY_<something>."""
    names = ["OPENROUTER_API_KEY"] + sorted(n for n in os.environ if n.startswith("OPENROUTER_API_KEY_"))
    for name in names:
        key = os.getenv(name, "").strip()
        if key:
            return key
    raise RuntimeError("No OpenRouter key found. Put it in .env as OPENROUTER_API_KEY=... and save the file.")


def get_client(key=None):
    return OpenAI(base_url=BASE_URL, api_key=key or api_key())


def _to_openai_format(schema):
    """Our neutral schema -> the shape OpenAI-style APIs (OpenRouter included) expect."""
    return {"type": "function", "function": schema}


def openai_tools():
    """The tool list in OpenAI format. Built on each call so it follows SEARCH_MODE."""
    return [_to_openai_format(s) for s in get_tool_schemas()]
