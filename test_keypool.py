"""Tests the key pool with FAKE keys and a fake quota lookup. Run: python test_keypool.py"""

import unittest

import keypool


def pool_with(left, reserve=5):
    """A pool whose keys have the given daily requests left, e.g. {"A": 10, "B": None}."""
    keys = [(name, f"secret-{name}") for name in left]
    lookup = {f"secret-{name}": value for name, value in left.items()}
    return keypool.KeyPool(keys, reserve=reserve, fetch=lambda key: lookup[key]), lookup


class KeysFromEnvTests(unittest.TestCase):
    def test_finds_keys_in_name_order_and_skips_empty_and_duplicates(self):
        environ = {
            "OPENROUTER_API_KEY_6": "b", "OPENROUTER_API_KEY_5": "a", "OPENROUTER_API_KEY_7": "",
            "OPENROUTER_API_KEY_8": "a", "OPENROUTER_API_KEY": "main", "UNRELATED_KEY": "x",
            "OPENROUTER_MODEL": "some-model",
        }
        self.assertEqual(keypool.keys_from_env(environ),
                         [("OPENROUTER_API_KEY", "main"), ("OPENROUTER_API_KEY_5", "a"), ("OPENROUTER_API_KEY_6", "b")])

    def test_no_keys(self):
        self.assertEqual(keypool.keys_from_env({}), [])


class KeyPoolTests(unittest.TestCase):
    def test_stays_on_the_first_key_while_it_has_quota(self):
        pool, _ = pool_with({"A": 20, "B": 50})
        self.assertTrue(pool.pick())
        self.assertEqual(pool.current_name, "A")

    def test_moves_on_when_a_key_is_below_the_reserve(self):
        pool, _ = pool_with({"A": 4, "B": 50}, reserve=5)
        self.assertTrue(pool.pick())
        self.assertEqual((pool.current_name, pool.current_key()), ("B", "secret-B"))

    def test_the_reserve_is_inclusive(self):
        pool, _ = pool_with({"A": 5, "B": 50}, reserve=5)
        pool.pick()
        self.assertEqual(pool.current_name, "A")

    def test_nothing_left(self):
        pool, _ = pool_with({"A": 0, "B": 3})
        self.assertFalse(pool.pick())

    def test_unknown_quota_counts_as_usable(self):
        pool, _ = pool_with({"A": None})
        self.assertTrue(pool.pick())

    def test_no_keys_at_all(self):
        self.assertFalse(keypool.KeyPool([]).pick())

    def test_it_comes_back_to_an_earlier_key_if_it_recovers(self):
        pool, lookup = pool_with({"A": 50, "B": 50})
        lookup["secret-A"] = 0
        pool.pick()
        self.assertEqual(pool.current_name, "B")
        lookup["secret-A"], lookup["secret-B"] = 50, 0  # a new day for A, B is used up
        pool.pick()
        self.assertEqual(pool.current_name, "A")

    def test_after_a_rate_limit(self):
        pool, lookup = pool_with({"A": 50, "B": 50})
        pool.pick()
        self.assertEqual(pool.after_rate_limit(), "same")  # A still has quota: provider is just busy
        lookup["secret-A"] = 0
        self.assertEqual(pool.after_rate_limit(), "switched")
        lookup["secret-B"] = 0
        self.assertEqual(pool.after_rate_limit(), "none_left")

    def test_status_never_shows_the_key_itself(self):
        pool, _ = pool_with({"A": 12, "B": None})
        pool.pick()
        pool.after_rate_limit()
        text = pool.status()
        self.assertIn("A: 12 left", text)
        self.assertIn("B: ? left", text)
        self.assertNotIn("secret", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
