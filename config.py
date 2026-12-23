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
from contextlib import contextmanager
from contextvars import ContextVar

SEARCH_MODES = ("helpful", "unhelpful", "outage")

# A web server handles several requests at once, so one request must not change os.environ for the
# others. This holds a mode for the current request only (None means: use SEARCH_MODE as usual).
_request_mode = ContextVar("search_mode_for_this_request", default=None)


def search_mode():
    mode = _request_mode.get() or os.environ.get("SEARCH_MODE", "").strip().lower() or "helpful"
    if mode not in SEARCH_MODES:
        raise ValueError(f"SEARCH_MODE must be one of {SEARCH_MODES}, not {mode!r}")
    return mode


@contextmanager
def use_search_mode(mode):
    """Run a block with `mode` as the search mode, for this request only. SEARCH_MODE is not touched."""
    if mode not in SEARCH_MODES:
        raise ValueError(f"search mode must be one of {SEARCH_MODES}, not {mode!r}")
    token = _request_mode.set(mode)
    try:
        yield
    finally:
        _request_mode.reset(token)
