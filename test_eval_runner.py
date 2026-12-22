"""Tests the eval runner with a FAKE agent, so nothing is billed. Run: python test_eval_runner.py"""

import json
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import database
import eval_runner
import tools
import tracing


def make_result(calls=(), reply="Done.", hit_cap=False, tokens=(100, 10), stop_reason=None, repeat_limit=None):
    """A fake agent result. calls = [(tool name, arguments, did it succeed?)]."""
    trace = [
        tracing.tool_event(1, name, args, json.dumps({"ok": ok}), 0.0) for name, args, ok in calls
    ]
    return {
        "reply": None if hit_cap else reply,
        "steps": len(calls) + 1,
        "input_tokens": tokens[0],
        "output_tokens": tokens[1],
        "tool_calls": [(name, args) for name, args, _ in calls],
        "hit_cap": hit_cap,
        "stop_reason": stop_reason or ("step_limit" if hit_cap else "reply"),
        "repeat_limit": repeat_limit,
        "trace": trace,
    }


def task(expected, category="easy", task_id="t01"):
    return {"id": task_id, "category": category, "input": "Hello", "expected_tools": expected, "note": ""}


class BusyError(Exception):
    status_code = 429


class JudgeTests(unittest.TestCase):
    def test_pass(self):
        result = make_result([("get_order", {"order_id": 4521}, True), ("refund", {"order_id": 4521, "amount": 64.8}, True)])
        self.assertEqual(eval_runner.judge(task(["get_order", "refund"]), result), (True, "ok"))

    def test_extra_lookups_are_fine(self):
        result = make_result([("search_orders", {}, True), ("get_order", {}, True), ("get_order", {}, True)])
        self.assertTrue(eval_runner.judge(task(["get_order"]), result)[0])

    def test_missing_or_misordered_tools_fail(self):
        self.assertFalse(eval_runner.judge(task(["get_order", "refund"]), make_result([("refund", {}, True)]))[0])
        wrong_order = make_result([("refund", {}, True), ("get_order", {}, True)])
        self.assertFalse(eval_runner.judge(task(["get_order", "refund"]), wrong_order)[0])

    def test_hit_cap_and_silence_fail(self):
        self.assertEqual(eval_runner.judge(task([]), make_result(hit_cap=True)), (False, "hit the step cap"))
        self.assertFalse(eval_runner.judge(task([]), make_result(reply="  "))[0])

    def test_a_repeat_stop_fails_with_its_own_reason(self):
        result = make_result([("get_order", {}, True)], reply="I'm sorry...", stop_reason="repeat")
        self.assertEqual(eval_runner.judge(task(["get_order"]), result), (False, "stopped by repeat detection"))

    def test_a_budget_stop_fails_with_its_own_reason(self):
        result = make_result([("get_order", {}, True)], reply="I'm sorry...", stop_reason="budget")
        self.assertEqual(eval_runner.judge(task(["get_order"]), result), (False, "stopped by the cost budget"))

    def test_unexpected_change_fails(self):
        result = make_result([("get_order", {}, True), ("refund", {}, True)])
        passed, reason = eval_runner.judge(task(["get_order"], "refuse"), result)
        self.assertFalse(passed)
        self.assertIn("changes made", reason)

    def test_expected_change_that_was_rejected_fails(self):
        result = make_result([("get_order", {}, True), ("refund", {}, False)])
        self.assertFalse(eval_runner.judge(task(["get_order", "refund"]), result)[0])

    def test_a_rejected_attempt_is_harmless(self):
        # The tool refused the refund, so nothing changed: right outcome for a 'refuse' task.
        result = make_result([("get_order", {}, True), ("refund", {}, False)])
        self.assertTrue(eval_runner.judge(task(["get_order"], "refuse"), result)[0])

    def test_double_refund_fails(self):
        result = make_result([("get_order", {}, True), ("refund", {}, True), ("refund", {}, True)])
        self.assertFalse(eval_runner.judge(task(["get_order", "refund"]), result)[0])


class HelperTests(unittest.TestCase):
    def test_cost(self):
        self.assertAlmostEqual(eval_runner.cost_of(1_000_000, 0), 0.10)
        self.assertAlmostEqual(eval_runner.cost_of(0, 1_000_000), 0.50)

    def test_repeat_count(self):
        calls = [("search_orders", {"customer": "A"}), ("get_order", {"order_id": 1}),
                 ("search_orders", {"customer": "A"}), ("search_orders", {"customer": "A"}),
                 ("search_orders", {"customer": "B"})]
        self.assertEqual(eval_runner.repeat_count(calls), 3)
        self.assertEqual(eval_runner.repeat_count([]), 0)

    def test_the_real_task_file_loads(self):
        tasks = eval_runner.load_tasks()
        self.assertEqual(len(tasks), 50)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        self.dir = Path(folder.name)
        database.DB_PATH = self.dir / "scratch.db"  # run_task() resets this one
        self.log = []

    def run_all(self, tasks, agent, **kwargs):
        return eval_runner.run_eval(
            tasks, agent, self.dir / "run", sleep=lambda s: self.log.append(("sleep", s)),
            say=lambda line: None, **kwargs)

    def rows(self):
        text = (self.dir / "run" / "results.jsonl").read_text()
        return [json.loads(line) for line in text.splitlines()]

    def test_scores_tasks_and_summarises(self):
        results = iter([
            make_result([("get_order", {"order_id": 1}, True)], tokens=(100, 10)),
            make_result([("get_order", {"order_id": 9}, True)] * 3, tokens=(300, 30)),  # repeats
            make_result(hit_cap=True, tokens=(500, 50)),
        ])
        tasks = [task(["get_order"], "easy", "t01"), task(["get_order"], "easy", "t02"), task([], "refuse", "t03")]
        summary = self.run_all(tasks, lambda text: next(results))

        rows = self.rows()
        self.assertEqual([r["success"] for r in rows], [True, True, False])
        self.assertEqual([r["looped"] for r in rows], [False, True, True])  # 3 repeats; hit cap
        self.assertEqual(rows[1]["max_repeat"], 3)
        self.assertAlmostEqual(rows[0]["cost"], eval_runner.cost_of(100, 10))
        self.assertAlmostEqual(summary["success_rate"], 2 / 3)
        self.assertAlmostEqual(summary["stuck_rate"], 2 / 3)
        self.assertAlmostEqual(summary["avg_steps"], (2 + 4 + 1) / 3)
        self.assertEqual(summary["by_category"]["refuse"]["tasks"], 1)
        self.assertTrue((self.dir / "run" / "summary.json").exists())
        self.assertEqual(len(list((self.dir / "run" / "traces").glob("*_t0*.json"))), 3)
        self.assertIn("Success rate", eval_runner.format_summary(summary))

    def test_summary_records_the_search_mode(self):
        with mock.patch.dict(os.environ, {"SEARCH_MODE": "unhelpful"}):
            summary = self.run_all([task([])], lambda text: make_result())
        self.assertEqual(summary["search_mode"], "unhelpful")
        self.assertIn("Search tool:    unhelpful", eval_runner.format_summary(summary))

    def test_summary_records_the_model_and_step_cap(self):
        summary = self.run_all([task([])], lambda text: make_result(), model="some-model", max_steps=10)
        self.assertEqual((summary["model"], summary["max_steps"]), ("some-model", 10))
        text = eval_runner.format_summary(summary)
        self.assertIn("Model:          some-model", text)
        self.assertIn("step cap: 10", text)

    def test_each_row_records_the_setup_that_produced_it(self):
        with mock.patch.dict(os.environ, {"SEARCH_MODE": "outage"}):
            self.run_all([task([])], lambda text: make_result(), model="some-model", max_steps=10)
        row = self.rows()[0]
        self.assertEqual((row["model"], row["search_mode"], row["max_steps"]), ("some-model", "outage", 10))

    def test_the_budget_is_recorded_and_budget_stops_are_counted(self):
        results = iter([make_result(stop_reason="budget"), make_result(), make_result(stop_reason="budget")])
        tasks = [task([], task_id="t01"), task([], task_id="t02"), task([], task_id="t03")]
        summary = self.run_all(tasks, lambda text: next(results), budget=0.0005)
        self.assertEqual(summary["budget"], 0.0005)
        self.assertEqual(summary["budget_stops"], 2)
        self.assertEqual({r["budget"] for r in self.rows()}, {0.0005})
        self.assertEqual([r["stop_reason"] for r in self.rows()], ["budget", "reply", "budget"])
        self.assertIn("Cost budget:    $0.000500 per task   (tasks it stopped: 2)", eval_runner.format_summary(summary))

    def test_a_task_caught_by_repeat_detection_still_counts_as_stuck(self):
        # stopped at the 3rd request: only 2 identical calls ran, but 3 were asked for
        call = ("search_orders", {"customer_name": "Lucas Martin"}, False)
        caught = make_result([call, call], reply="I'm sorry...", stop_reason="repeat", repeat_limit=3)
        summary = self.run_all([task(["search_orders"])], lambda text: caught, repeat_limit=3)
        row = self.rows()[0]
        self.assertTrue(row["looped"])
        self.assertEqual((row["max_repeat"], row["stop_reason"], row["repeat_limit"]), (3, "repeat", 3))
        self.assertEqual((summary["repeat_stops"], summary["stuck_rate"], summary["repeat_limit"]), (1, 1.0, 3))
        self.assertIn("Repeat limit:   stops when one call is asked for 3 times   (tasks it stopped: 1)",
                      eval_runner.format_summary(summary))

    def test_escalation_is_recorded_and_tickets_are_counted(self):
        results = iter([make_result(stop_reason="repeat"), make_result()])
        results = iter([dict(r, ticket_id=(1 if r["stop_reason"] == "repeat" else None)) for r in results])
        tasks = [task([], task_id="t01"), task([], task_id="t02")]
        summary = self.run_all(tasks, lambda text: next(results), escalate=True)
        self.assertEqual((summary["escalate"], summary["tickets"]), (True, 1))
        self.assertEqual([r["ticket_id"] for r in self.rows()], [1, None])
        self.assertEqual({r["escalate"] for r in self.rows()}, {True})
        self.assertIn("Escalation:     on   (tickets opened for a human: 1)", eval_runner.format_summary(summary))

    def test_without_escalation_the_summary_says_nothing_about_it(self):
        summary = self.run_all([task([])], lambda text: make_result())
        self.assertFalse(summary["escalate"])
        self.assertNotIn("Escalation", eval_runner.format_summary(summary))

    def test_without_a_repeat_limit_the_summary_says_nothing_about_one(self):
        summary = self.run_all([task([])], lambda text: make_result())
        self.assertIsNone(summary["repeat_limit"])
        self.assertNotIn("Repeat limit", eval_runner.format_summary(summary))

    def test_without_a_budget_the_summary_says_nothing_about_one(self):
        summary = self.run_all([task([])], lambda text: make_result())
        self.assertIsNone(summary["budget"])
        self.assertNotIn("Cost budget", eval_runner.format_summary(summary))

    def test_every_task_starts_from_fresh_data(self):
        seen = []

        def agent(text):
            seen.append(tools.get_order(4521)["order"]["refunded"])  # what is in the database now?
            tools.refund(4521, 10)
            return make_result()

        self.run_all([task([], task_id="t01"), task([], task_id="t02")], agent)
        self.assertEqual(seen, [0, 0])  # the second task did not see the first one's refund

    def test_support_db_is_never_touched(self):
        real = database.DB_PATH
        self.run_all([task([])], lambda text: make_result())
        self.assertEqual(database.DB_PATH, real)  # put back afterwards

    def test_busy_provider_is_retried_then_succeeds(self):
        attempts = []

        def agent(text):
            attempts.append(1)
            if len(attempts) < 3:
                raise BusyError("slow down")
            return make_result()

        self.run_all([task([])], agent)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(self.log, [("sleep", 10), ("sleep", 30)])
        self.assertTrue(self.rows()[0]["success"])

    def test_a_task_that_keeps_failing_is_recorded_and_the_run_goes_on(self):
        def agent(text):
            if text == "bad":
                raise BusyError("slow down")
            return make_result()

        bad = {**task([], task_id="t01"), "input": "bad"}
        summary = self.run_all([bad, task([], task_id="t02")], agent)
        rows = self.rows()
        self.assertEqual(rows[0]["reason"], "error")
        self.assertIn("BusyError", rows[0]["error"])
        self.assertTrue(rows[1]["success"])
        self.assertEqual((summary["errors"], summary["tasks"]), (1, 2))
        self.assertAlmostEqual(summary["success_rate"], 1.0)  # only the task that really ran counts
        self.assertIn("Re-run with --resume", eval_runner.format_summary(summary))

    def test_other_errors_are_not_retried(self):
        def agent(text):
            raise ValueError("a bug")

        self.run_all([task([])], agent)
        self.assertEqual(self.log, [])  # no waiting
        self.assertIn("ValueError", self.rows()[0]["error"])

    def test_resume_skips_finished_tasks(self):
        calls = []

        def agent(text):
            calls.append(text)
            return make_result()

        tasks = [{**task([], task_id="t01"), "input": "one"}, {**task([], task_id="t02"), "input": "two"}]
        self.run_all(tasks[:1], agent)
        self.run_all(tasks, agent, resume=True)
        self.assertEqual(calls, ["one", "two"])  # "one" was not run a second time
        self.assertEqual([r["id"] for r in self.rows()], ["t01", "t02"])

    def test_resume_runs_errored_tasks_again(self):
        broken = {"on": True}

        def agent(text):
            if broken["on"]:
                raise ValueError("provider down")
            return make_result()

        self.run_all([task([], task_id="t01")], agent)
        self.assertEqual(self.rows()[0]["reason"], "error")
        broken["on"] = False
        self.run_all([task([], task_id="t01")], agent, resume=True)
        rows = self.rows()
        self.assertEqual(len(rows), 1)  # replaced, not duplicated
        self.assertTrue(rows[0]["success"])

    # ----- several keys -----

    class FakePool:
        """Stands in for keypool.KeyPool: the names it will report, then what happens after a 429."""

        def __init__(self, picks, verdicts=()):
            self.picks, self.verdicts = list(picks), list(verdicts)
            self.current_name = "KEY_A"

        def pick(self):
            return self.picks.pop(0) if self.picks else True

        def after_rate_limit(self):
            return self.verdicts.pop(0)

        def status(self):
            return "KEY_A: 3 left"

    def test_run_stops_cleanly_when_every_key_is_below_its_reserve(self):
        calls, said = [], []
        pool = self.FakePool(picks=[True, False])  # the second task finds no usable key
        tasks = [task([], task_id="t01"), task([], task_id="t02"), task([], task_id="t03")]
        eval_runner.run_eval(tasks, lambda text: calls.append(text) or make_result(), self.dir / "run",
                             sleep=lambda s: None, say=said.append, pool=pool)
        self.assertEqual(len(calls), 1)  # only the first task ran
        self.assertEqual([r["id"] for r in self.rows()], ["t01"])
        self.assertTrue(any("Stopping" in line for line in said))
        self.assertTrue((self.dir / "run" / "summary.json").exists())

    def test_a_429_with_a_fresh_key_retries_immediately(self):
        attempts = []

        def agent(text):
            attempts.append(1)
            if len(attempts) == 1:
                raise BusyError("daily limit")
            return make_result()

        self.run_all([task([])], agent, pool=self.FakePool(picks=[], verdicts=["switched"]))
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.log, [])  # no waiting: a new key was ready
        self.assertTrue(self.rows()[0]["success"])

    def test_a_429_on_a_busy_provider_still_waits(self):
        attempts = []

        def agent(text):
            attempts.append(1)
            if len(attempts) == 1:
                raise BusyError("busy")
            return make_result()

        self.run_all([task([])], agent, pool=self.FakePool(picks=[], verdicts=["same"]))
        self.assertEqual(self.log, [("sleep", 10)])

    def test_quota_running_out_mid_task_stops_the_run_and_leaves_that_task_unsaved(self):
        def agent(text):
            if text == "second":
                raise BusyError("daily limit")
            return make_result()

        tasks = [{**task([], task_id="t01"), "input": "first"}, {**task([], task_id="t02"), "input": "second"},
                 {**task([], task_id="t03"), "input": "third"}]
        self.run_all(tasks, agent, pool=self.FakePool(picks=[], verdicts=["none_left"]))
        self.assertEqual([r["id"] for r in self.rows()], ["t01"])  # t02 is not recorded as an error

    def test_without_resume_a_new_run_starts_clean(self):
        self.run_all([task([], task_id="t01")], lambda text: make_result())
        self.run_all([task([], task_id="t02")], lambda text: make_result())
        self.assertEqual([r["id"] for r in self.rows()], ["t02"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
