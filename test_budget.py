"""Tests the cost tracker. Run: python test_budget.py"""

import unittest

import budget


class CostTests(unittest.TestCase):
    def test_tokens_become_dollars_at_the_reference_price(self):
        self.assertAlmostEqual(budget.cost_of(1_000_000, 0), 0.10)
        self.assertAlmostEqual(budget.cost_of(0, 1_000_000), 0.50)
        self.assertAlmostEqual(budget.cost_of(1000, 100), 0.00015)

    def test_the_total_builds_up_call_by_call(self):
        tracker = budget.CostTracker(1.0)
        self.assertAlmostEqual(tracker.add(1000, 100), 0.00015)
        self.assertAlmostEqual(tracker.add(1000, 100), 0.0003)
        self.assertAlmostEqual(tracker.total, 0.0003)

    def test_crossing_means_strictly_more_than_the_budget(self):
        tracker = budget.CostTracker(0.0003)
        tracker.add(1000, 100)
        self.assertFalse(tracker.exceeded)
        tracker.add(1000, 100)
        self.assertFalse(tracker.exceeded)  # exactly at the budget is not over it
        tracker.add(1, 0)
        self.assertTrue(tracker.exceeded)

    def test_no_budget_never_exceeds_but_still_counts(self):
        tracker = budget.CostTracker()
        tracker.add(10**9, 10**9)
        self.assertFalse(tracker.exceeded)
        self.assertGreater(tracker.total, 0)

    def test_a_budget_must_be_more_than_zero(self):
        for bad in (0, -0.01):
            with self.assertRaises(ValueError):
                budget.CostTracker(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
