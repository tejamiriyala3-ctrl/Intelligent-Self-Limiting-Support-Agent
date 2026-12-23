"""Tests tune.py on made-up recorded runs. Run: python test_tune.py"""

import tempfile
import unittest
from pathlib import Path

import database
import tune
from budget import cost_of


def model(step, calls=(), text=None, tokens=(1000, 100)):
    return {"type": "model", "step": step, "text": text, "input_tokens": tokens[0], "output_tokens": tokens[1],
            "tool_requests": [{"name": n, "arguments": a} for n, a in calls]}


SEARCH = ("search_orders", {"customer": "Lucas Martin"})
LOOKUP = ("get_order", {"order_id": 4521})


def looping(n, answer="The search is down. Send me your order number."):
    """The model asks for the same search n times, then answers."""
    return [model(i + 1, [SEARCH]) for i in range(n)] + [model(n + 1, text=answer)]


TASKS = [
    {"id": "t01", "category": "easy", "input": "Find Lucas", "expected_tools": ["search_orders"], "note": ""},
    {"id": "t02", "category": "easy", "input": "Order 4521", "expected_tools": ["get_order"], "note": ""},
    {"id": "t03", "category": "easy", "input": "Find Lucas again", "expected_tools": ["search_orders"], "note": ""},
    {"id": "t04", "category": "easy", "input": "Order 4521 again", "expected_tools": ["get_order"], "note": ""},
]
TRACES = {
    "t01": looping(3),                                        # repeats 3 times, then answers (passes)
    "t02": [model(1, [LOOKUP]), model(2, text="Delivered.")],  # a normal quick task
    "t03": looping(6),                                        # repeats 6 times, then answers
    "t04": [model(1, [LOOKUP]), model(2, text="Delivered.")],
}


class ReplayBase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.init_db()
        self.rows = {}
        for task in TASKS:  # the "recorded baseline" is whatever an uncontrolled replay does
            result, (passed, _) = tune.replay(task, TRACES[task["id"]])
            self.rows[task["id"]] = {
                "steps": result["steps"], "success": passed, "cost": cost_of(result["input_tokens"], result["output_tokens"]),
                "tools_called": [n for n, _ in result["tool_calls"]],
                "looped": max([[n for n, _ in result["tool_calls"]].count("search_orders")] + [0]) >= 3,
            }


class ReplayTests(ReplayBase):
    def test_without_controls_the_recorded_run_comes_back_exactly(self):
        result, (passed, _) = tune.replay(TASKS[0], TRACES["t01"])
        self.assertEqual((result["steps"], result["stop_reason"], passed), (4, "reply", True))
        self.assertEqual(result["reply"], "The search is down. Send me your order number.")
        self.assertEqual(tune.check_replay_matches_baseline(TASKS, self.rows, TRACES), [])

    def test_a_replay_that_differs_from_the_recording_is_caught(self):
        self.rows["t02"]["steps"] = 9
        problems = tune.check_replay_matches_baseline(TASKS, self.rows, TRACES)
        self.assertEqual(len(problems), 1)
        self.assertIn("t02", problems[0])

    def test_the_repeat_limit_stops_the_run_on_the_nth_identical_call(self):
        result, (passed, _) = tune.replay(TASKS[2], TRACES["t03"], repeat_limit=4)
        self.assertEqual((result["stop_reason"], result["steps"], len(result["tool_calls"])), ("repeat", 4, 3))
        self.assertFalse(passed)

    def test_a_limit_above_the_longest_loop_changes_nothing(self):
        result, _ = tune.replay(TASKS[2], TRACES["t03"], repeat_limit=7)
        self.assertEqual((result["stop_reason"], result["steps"]), ("reply", 7))

    def test_the_step_limit_and_the_budget_stop_the_run(self):
        result, _ = tune.replay(TASKS[2], TRACES["t03"], max_steps=5)
        self.assertEqual((result["stop_reason"], result["steps"]), ("step_limit", 5))
        result, _ = tune.replay(TASKS[2], TRACES["t03"], budget=0.0003)  # $0.00015 a call: crossed on call 3
        self.assertEqual((result["stop_reason"], result["steps"]), ("budget", 3))

    def test_unparseable_arguments_are_replayed_as_they_were_sent(self):
        events = [model(1, [("get_order", {"_unparseable": "{oops"})]), model(2, text="Sorry.")]
        result, _ = tune.replay(TASKS[1], events)
        self.assertEqual(result["tool_calls"][0][1], {"_unparseable": "{oops"})

    def test_each_replay_starts_from_fresh_data(self):
        refund = [model(1, [("refund", {"order_id": 4521, "amount": 64.8})]), model(2, text="Done.")]
        first, _ = tune.replay(TASKS[1], refund)
        second, _ = tune.replay(TASKS[1], refund)
        self.assertEqual([e["output"] for e in first["trace"] if e["type"] == "tool"],
                         [e["output"] for e in second["trace"] if e["type"] == "tool"])


class MeasureTests(ReplayBase):
    def test_a_measurement_counts_what_was_stopped(self):
        m = tune.measure({"repeat_limit": 3}, TASKS, self.rows, TRACES)
        self.assertEqual((m["stopped"], m["stuck"], m["stopped_stuck"]), (2, 2, 2))
        self.assertEqual((m["stopped_passing"], m["passing"], m["stopped_unstuck"]), (2, 4, 0))
        self.assertEqual(m["stopped_ids"], ["t01", "t03"])
        self.assertGreater(m["cost_saved"], 0)
        self.assertEqual(m["steps_saved"], (4 + 7) - (3 + 3))

    def test_no_controls_means_nothing_changes(self):
        m = tune.measure({}, TASKS, self.rows, TRACES)
        self.assertEqual((m["stopped"], m["cost_saved"], m["steps_saved"]), (0, 0.0, 0))
        self.assertEqual(m["passed_after"], 4)


def fake_measure(stopped_passing, cost_saved, stopped=0, passing=40):
    return {"stopped_passing": stopped_passing, "cost_saved": cost_saved, "passing": passing, "stopped": stopped}


class RuleTests(unittest.TestCase):
    def test_a_setting_must_save_enough_and_lose_few_passes(self):
        self.assertTrue(tune.qualifies(fake_measure(2, 0.10)))       # 5% of 40 passing = 2
        self.assertFalse(tune.qualifies(fake_measure(3, 0.10)))      # loses too many passes
        self.assertFalse(tune.qualifies(fake_measure(0, 0.04)))      # saves too little
        self.assertTrue(tune.qualifies(fake_measure(0, 0.05)))       # exactly the minimum counts

    def test_the_rounding_is_down(self):
        self.assertFalse(tune.qualifies(fake_measure(1, 0.20, passing=19)))  # 5% of 19 rounds down to 0

    def test_the_biggest_saving_among_the_qualifying_wins(self):
        a, b, c = fake_measure(0, 0.06), fake_measure(1, 0.12), fake_measure(9, 0.40)  # c loses too many
        self.assertIs(tune.choose([a, b, c]), b)

    def test_a_tie_goes_to_the_looser_setting_listed_first(self):
        loose, tight = fake_measure(0, 0.10, stopped=2), fake_measure(0, 0.10, stopped=5)
        self.assertIs(tune.choose([loose, tight]), loose)

    def test_when_nothing_qualifies_the_control_stays_off(self):
        self.assertIsNone(tune.choose([fake_measure(0, 0.01), fake_measure(9, 0.5)]))

    def test_odd_tasks_choose_and_even_tasks_check(self):
        odd, even = tune.split_halves(TASKS)
        self.assertEqual([t["id"] for t in odd], ["t01", "t03"])
        self.assertEqual([t["id"] for t in even], ["t02", "t04"])


class SweepTests(ReplayBase):
    def test_the_whole_sweep_runs_and_reports_the_halves_separately(self):
        report = tune.run_tuning(TASKS, self.rows, TRACES)
        self.assertEqual(set(report["sweep"]), {"step limit", "cost budget", "repeat limit"})
        self.assertEqual(len(report["sweep"]["repeat limit"]), len(tune.REPEAT_LIMITS))
        for key in ("selection_half", "held_out_half", "all"):
            self.assertIn(key, report["combined"])
        self.assertEqual(report["combined"]["selection_half"]["tasks"], 2)
        self.assertEqual(report["combined"]["all"]["tasks"], 4)

    def test_a_replay_that_does_not_match_stops_the_tuning(self):
        self.rows["t01"]["cost"] = 1.0
        with self.assertRaises(tune.ReplayError):
            tune.run_tuning(TASKS, self.rows, TRACES)

    def test_the_report_states_the_rule_and_the_limits(self):
        report = tune.run_tuning(TASKS, self.rows, TRACES)
        text = tune.render_markdown(report, "some_baseline")
        for expected in ("written before looking at any numbers", "odd-numbered tasks", "even-numbered tasks",
                         "estimates, not measurements", "Repeat limit", "Held-out half"):
            self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
