"""Settings that switch how the shop's tools behave.

SEARCH_MODE (an environment variable):
    helpful    (default) search_orders explains an empty or mixed result and advises the agent.
    unhelpful  search_orders returns only the bare result, the way many real search tools do.
               Used in Phase 3 to make failures happen for real.
"""

import os

SEARCH_MODES = ("helpful", "unhelpful")


def search_mode():
    mode = os.environ.get("SEARCH_MODE", "").strip().lower() or "helpful"
    if mode not in SEARCH_MODES:
        raise ValueError(f"SEARCH_MODE must be one of {SEARCH_MODES}, not {mode!r}")
    return mode
