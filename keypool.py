"""Chooses which OpenRouter key to use, and moves on when a key's daily free quota runs low.

Keys are read from the environment: OPENROUTER_API_KEY, OPENROUTER_API_KEY_1, _2, ... (any
suffix). Free models allow a fixed number of requests per key per day, and OpenRouter reports
how many are left. Keys are never printed: only their variable names are shown.
"""

import json
import os
import urllib.request

KEY_URL = "https://openrouter.ai/api/v1/key"


def keys_from_env(environ=None):
    """[(variable name, key), ...] in name order, skipping empty and duplicate keys."""
    environ = os.environ if environ is None else environ
    names = ["OPENROUTER_API_KEY"] + sorted(n for n in environ if n.startswith("OPENROUTER_API_KEY_"))
    keys, seen = [], set()
    for name in names:
        value = (environ.get(name) or "").strip()
        if value and value not in seen:
            seen.add(value)
            keys.append((name, value))
    return keys


def fetch_remaining(key):
    """Free-model requests left today for this key, or None if OpenRouter does not say."""
    request = urllib.request.Request(KEY_URL, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)["data"]["free_model_daily_requests"]["remaining"]
    except Exception:  # no such field (e.g. credits bought), or a network hiccup
        return None


class KeyPool:
    """Holds several keys and points at one that still has quota.

    A key counts as usable while it has at least `reserve` requests left (a typical task
    needs a handful). A key whose quota is unknown (None) is assumed usable.
    """

    def __init__(self, keys, reserve=5, fetch=fetch_remaining):
        self.keys = list(keys)
        self.reserve = reserve
        self.fetch = fetch
        self.index = 0
        self.remaining = {}

    @property
    def current_name(self):
        return self.keys[self.index][0] if self.keys else None

    def current_key(self):
        return self.keys[self.index][1]

    def _usable(self, name):
        left = self.remaining.get(name)
        return left is None or left >= self.reserve

    def pick(self):
        """Point at the first usable key, starting with the current one. False if none is left."""
        for offset in range(len(self.keys)):
            i = (self.index + offset) % len(self.keys)
            name, key = self.keys[i]
            self.remaining[name] = self.fetch(key)
            if self._usable(name):
                self.index = i
                return True
        return False

    def after_rate_limit(self):
        """Call after a 429. Returns 'same' (provider is just busy), 'switched' or 'none_left'."""
        before = self.index
        if not self.pick():
            return "none_left"
        return "switched" if self.index != before else "same"

    def status(self):
        def show(name):
            left = self.remaining.get(name)
            return f"{name}: {'?' if left is None else left} left"
        return ", ".join(show(name) for name, _ in self.keys) or "no keys found"
