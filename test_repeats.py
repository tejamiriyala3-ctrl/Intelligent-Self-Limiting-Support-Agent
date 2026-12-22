"""Tests the repeat tracker. Run: python test_repeats.py"""

import unittest

from repeats import RepeatTracker, signature


class RepeatTests(unittest.TestCase):
    def test_the_limit_is_the_call_that_gets_refused(self):
        tracker = RepeatTracker(3)
        call = [("search_orders", {"customer_name": "Lucas Martin"})]
        self.assertFalse(tracker.check(call))  # 1st
        self.assertFalse(tracker.check(call))  # 2nd
        self.assertTrue(tracker.check(call))   # 3rd hits the limit

    def test_a_limit_of_two_refuses_the_first_repeat(self):
        tracker = RepeatTracker(2)
        call = [("get_order", {"order_id": 1})]
        self.assertFalse(tracker.check(call))
        self.assertTrue(tracker.check(call))

    def test_different_arguments_are_not_repeats(self):
        tracker = RepeatTracker(2)
        for name in ("Lucas Martin", "Lucas", "Martin", "L. Martin"):
            self.assertFalse(tracker.check([("search_orders", {"customer_name": name})]))

    def test_the_same_arguments_on_a_different_tool_are_not_repeats(self):
        tracker = RepeatTracker(2)
        self.assertFalse(tracker.check([("get_order", {"order_id": 1})]))
        self.assertFalse(tracker.check([("refund", {"order_id": 1})]))

    def test_calls_in_between_do_not_reset_the_count(self):
        tracker = RepeatTracker(3)
        a, b = [("get_order", {"order_id": 1})], [("get_order", {"order_id": 2})]
        for call in (a, b, a, b):
            self.assertFalse(tracker.check(call))
        self.assertTrue(tracker.check(a))  # the third time for a, even with b calls between

    def test_the_order_of_the_arguments_does_not_matter(self):
        self.assertEqual(signature("refund", {"order_id": 1, "amount": 5}),
                         signature("refund", {"amount": 5, "order_id": 1}))
        tracker = RepeatTracker(2)
        self.assertFalse(tracker.check([("refund", {"order_id": 1, "amount": 5})]))
        self.assertTrue(tracker.check([("refund", {"amount": 5, "order_id": 1})]))

    def test_the_same_call_twice_in_one_batch_counts_twice(self):
        tracker = RepeatTracker(2)
        self.assertTrue(tracker.check([("get_order", {"order_id": 1})] * 2))

    def test_no_limit_counts_but_never_flags(self):
        tracker = RepeatTracker()
        for _ in range(20):
            self.assertFalse(tracker.check([("get_order", {"order_id": 1})]))

    def test_a_limit_below_two_is_refused(self):
        for bad in (1, 0, -3):
            with self.assertRaises(ValueError):
                RepeatTracker(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
