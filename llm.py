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

# What the customer is told when the step limit stops a task. Polite, and it does not claim
# that nothing happened: actions taken before the stop (a refund, say) stay taken.
FALLBACK_MESSAGE = (
    "I'm sorry, I wasn't able to finish this request. I've stopped here so you are not kept "
    "waiting. Please try again, or contact our support team and mention what you asked for."
)



def escalation_message(ticket_id):
    """What the customer is told when a control stops a task AND a ticket was saved for a person."""
    return (
        f"I'm sorry, I wasn't able to finish this request. I've passed it to our support team as "
        f"ticket #{ticket_id}, and someone will follow up with you. You don't need to do anything else."
    )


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
