"""Spots an agent asking for the exact same tool call again and again (a loop).

One tracker lives for one task. Before the agent runs the tools a model asked for, it shows the
requests to the tracker. The tracker counts each (tool name, arguments) pair; when one pair has
been asked for `limit` times, that is a loop, and the agent stops BEFORE running that call.

limit=3 means: the 1st and 2nd identical call run, the 3rd is refused.
limit=None means no detection: calls are still counted, but nothing is ever called a loop.
"""

import json


def signature(name, arguments):
    """A fingerprint of a call. Sorted keys, so {"a":1,"b":2} and {"b":2,"a":1} match."""
    return name, json.dumps(arguments, sort_keys=True, default=str)


class RepeatTracker:
    def __init__(self, limit=None):
        if limit is not None and limit < 2:
            raise ValueError(f"repeat limit must be at least 2 (one call is never a repeat), not {limit!r}")
        self.limit = limit
        self.counts = {}

    def check(self, requests):
        """Count these (tool name, arguments) requests. True if any call has now hit the limit."""
        looping = False
        for name, arguments in requests:
            key = signature(name, arguments)
            self.counts[key] = self.counts.get(key, 0) + 1
            if self.limit is not None and self.counts[key] >= self.limit:
                looping = True
        return looping
