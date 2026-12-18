"""Checks the tools by hand, on a throwaway database. Run: python3 test_tools.py"""

import inspect
import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import config
import database
import tools
from tool_schemas import get_tool_schemas


def snapshot():
    with closing(database.connect()) as conn:
        return (
            [tuple(r) for r in conn.execute("SELECT * FROM orders ORDER BY id")],
            [tuple(r) for r in conn.execute("SELECT * FROM refunds ORDER BY id")],
        )


class ToolTests(unittest.TestCase):
    def setUp(self):
        # A fresh temporary database for every test, so support.db is never touched.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.init_db()

    def assertError(self, result, code):
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"], code, result)

    def test_get_order(self):
        order = tools.get_order(4521)["order"]
        self.assertEqual(order["customer"], "Emily Johnson")
        self.assertEqual(order["refunded"], 0)

    def test_get_order_accepts_number_as_text(self):
        self.assertTrue(tools.get_order("4521")["ok"])

    def test_missing_and_garbage_ids(self):
        self.assertError(tools.get_order(9999), "order_not_found")
        for bad in ["#4521", "abc", None, True, 4521.5, -1, 10**30]:
            self.assertError(tools.get_order(bad), "invalid_order_id")

    def test_ambiguous_search(self):
        result = tools.search_orders("smith")
        self.assertEqual({o["customer"] for o in result["orders"]}, {"John Smith", "Jon Smith"})
        self.assertIn("More than one customer", result["message"])

    def test_one_customer_with_two_orders(self):
        result = tools.search_orders("John Smith")
        self.assertEqual(result["count"], 2)
        self.assertNotIn("message", result)

    def test_misspelled_search_finds_nothing(self):
        result = tools.search_orders("Jon Smyth")
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 0)

    def test_wildcards_are_not_special(self):
        self.assertEqual(tools.search_orders("%%")["count"], 0)

    def test_refund_then_over_refund(self):
        self.assertEqual(tools.refund(4521, 40)["left_to_refund"], 24.80)
        self.assertError(tools.refund(4521, 40), "amount_too_high")
        self.assertTrue(tools.refund(4521, 24.80)["ok"])  # exactly the rest
        self.assertError(tools.refund(4521, 0.01), "amount_too_high")
        self.assertEqual(tools.get_order(4521)["order"]["refunded"], 64.80)

    def test_bad_refunds_change_nothing(self):
        before = snapshot()
        for bad in [-5, 0, 0.001, "20", None, float("nan"), float("inf")]:
            self.assertError(tools.refund(4521, bad), "invalid_amount")
        self.assertError(tools.refund(9999, 5), "order_not_found")
        self.assertError(tools.refund(4519, 5), "order_cancelled")
        self.assertEqual(snapshot(), before)

    def test_update_address(self):
        new = "500 New Street, Austin, TX 78702"
        self.assertTrue(tools.update_address(4511, new)["ok"])
        self.assertEqual(tools.get_order(4511)["order"]["address"], new)

    def test_address_locked_or_empty(self):
        new = "500 New Street, Austin, TX 78702"
        self.assertError(tools.update_address(4512, new), "address_locked")  # shipped
        self.assertError(tools.update_address(4521, new), "address_locked")  # delivered
        self.assertError(tools.update_address(4511, "   "), "invalid_address")

    def test_crash_becomes_structured_error(self):
        database.DB_PATH = database.DB_PATH.with_name("missing.db")
        self.assertError(tools.get_order(4521), "internal_error")

    def test_run_tool(self):
        self.assertTrue(json.loads(tools.run_tool("get_order", {"order_id": 4521}))["ok"])
        self.assertError(json.loads(tools.run_tool("delete_order", {})), "unknown_tool")
        for args in [{}, {"id": 4521}, None]:
            self.assertError(json.loads(tools.run_tool("get_order", args)), "bad_arguments")

    def test_schemas_match_functions(self):
        for mode in config.SEARCH_MODES:
            self.check_schemas(get_tool_schemas(mode))

    def check_schemas(self, schemas):
        self.assertEqual({s["name"] for s in schemas}, set(tools.TOOLS))
        for s in schemas:
            params = list(inspect.signature(tools.TOOLS[s["name"]]).parameters)
            self.assertEqual(list(s["parameters"]["properties"]), params, s["name"])

    def test_reset_gives_identical_data(self):
        first = snapshot()
        tools.refund(4521, 10)
        database.init_db()
        self.assertEqual(snapshot(), first)
        self.assertEqual(len(first[0]), 20)



class SearchModeTests(unittest.TestCase):
    """SEARCH_MODE=unhelpful makes search_orders fail the way real search tools do."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.init_db()

    def mode(self, name):
        return mock.patch.dict(os.environ, {"SEARCH_MODE": name})

    def test_default_is_helpful(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("SEARCH_MODE", None)
            self.assertEqual(config.search_mode(), "helpful")
            self.assertIn("message", tools.search_orders("Jon Smyth"))

    def test_unhelpful_misspelling_is_just_no_results(self):
        with self.mode("unhelpful"):
            self.assertEqual(tools.search_orders("Jon Smyth"), {"ok": True, "count": 0, "orders": []})

    def test_unhelpful_still_finds_real_matches_without_advice(self):
        with self.mode("unhelpful"):
            result = tools.search_orders("smith")
        self.assertEqual(result["count"], 3)
        self.assertNotIn("message", result)  # no "ask which one" hint either

    def test_unhelpful_does_not_change_other_tools(self):
        with self.mode("unhelpful"):
            self.assertIn("order_not_found", json.dumps(tools.get_order(9999)))
            self.assertTrue(tools.refund(4521, 10)["ok"])

    def test_unhelpful_description_has_no_advice(self):
        helpful = {s["name"]: s for s in get_tool_schemas("helpful")}
        bare = {s["name"]: s for s in get_tool_schemas("unhelpful")}
        self.assertIn("do not repeat", helpful["search_orders"]["description"])
        text = bare["search_orders"]["description"].lower()
        for advice in ("repeat", "spelling", "ask", "correct"):
            self.assertNotIn(advice, text)
        for name in helpful:  # everything except search_orders' wording is identical
            if name != "search_orders":
                self.assertEqual(helpful[name], bare[name])
        self.assertEqual(helpful["search_orders"]["parameters"], bare["search_orders"]["parameters"])

    def test_outage_makes_every_search_fail_with_a_retry_message(self):
        with self.mode("outage"):
            for name in ("smith", "Jon Smyth", "Emily Johnson"):
                result = tools.search_orders(name)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], "service_unavailable")
                self.assertIn("retry", result["message"].lower())

    def test_outage_leaves_every_other_tool_working(self):
        with self.mode("outage"):
            self.assertTrue(tools.get_order(4521)["ok"])
            self.assertTrue(tools.refund(4521, 10)["ok"])
            self.assertTrue(tools.update_address(4511, "22 Summit Way, Denver, CO 80203")["ok"])
            self.assertEqual(tools.search_orders("")["error"], "invalid_customer")  # bad input is still bad input

    def test_outage_description_is_as_bare_as_unhelpful(self):
        unhelpful = {s["name"]: s for s in get_tool_schemas("unhelpful")}
        outage = {s["name"]: s for s in get_tool_schemas("outage")}
        self.assertEqual(unhelpful, outage)

    def test_typo_in_the_setting_is_an_error(self):
        with self.mode("unhelpfull"):
            with self.assertRaises(ValueError):
                config.search_mode()

if __name__ == "__main__":
    unittest.main(verbosity=2)
