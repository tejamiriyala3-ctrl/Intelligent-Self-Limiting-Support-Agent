"""Settings that switch how the shop's tools behave.

SEARCH_MODE (an environment variable):
    helpful    (default) search_orders explains an empty or mixed result and advises the agent.
    unhelpful  search_orders returns only the bare result, the way many real search tools do.
               Models cope with this: they try a shorter name, or ask the customer.
    outage     search_orders is down: every search fails with "temporarily unavailable, please
               retry", like a real service outage. Models are trained to retry on that message,
               so this is the mode that can make an agent loop. The other tools keep working.
"""

import os

SEARCH_MODES = ("helpful", "unhelpful", "outage")


def search_mode():
    mode = os.environ.get("SEARCH_MODE", "").strip().lower() or "helpful"
    if mode not in SEARCH_MODES:
        raise ValueError(f"SEARCH_MODE must be one of {SEARCH_MODES}, not {mode!r}")
    return mode
