"""Tests compare.py on made-up results. Run: python test_compare.py"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import compare
import eval_runner

TASKS = eval_runner.load_tasks()
STUCK = ("t10", "t11", "t19")  # pretend these looped in the BEFORE run


def make_rows(**overrides):
    """One finished row per task, quick and passing, under the baseline's setup."""
    rows = []
    for task in TASKS:
        rows.append({
            "id": task["id"], "category": task["category"], "error": None, "success": True, "reason": "ok",
            "steps": 2, "input_tokens": 1000, "output_tokens": 100, "cost": 0.0002, "hit_cap": False,
            "stop_reason": "reply", "looped": False, "max_repeat": 1, "seconds": 1.0,
            "model": "tiny-model", "search_mode": "outage", "max_steps": 25,
        } | overrides)
    return rows


def before_rows():
    rows = make_rows()
    for row in rows:
        if row["id"] in STUCK:
            row |= {"steps": 6, "cost": 0.0008, "looped": True, "max_repeat": 5, "success": False,
                    "reason": "expected search_orders"}
    return rows


def after_rows(**setup):
    """The AFTER run: the stuck tasks are stopped by repeat detection and get a ticket."""
    rows = make_rows(**({"max_steps": 10, "budget": None, "repeat_limit": 3, "escalate": True} | setup))
    for number, row in enumerate(rows, start=1):
        if row["id"] in STUCK:
            row |= {"steps": 3, "cost": 0.0003, "looped": True, "max_repeat": 3, "success": False,
                    "stop_reason": "repeat", "ticket_id": number, "reason": "stopped by repeat detection"}
    return rows


class FairnessTests(unittest.TestCase):
    def test_a_fair_pair_is_accepted(self):
        self.assertEqual(compare.problems_with(before_rows(), after_rows(), TASKS), [])

    def test_a_different_model_is_refused(self):
        problems = compare.problems_with(before_rows(), after_rows(model="other"), TASKS)
        self.assertTrue(any("model" in p for p in problems), problems)

    def test_a_different_failure_mode_is_refused(self):
        problems = compare.problems_with(before_rows(), after_rows(search_mode="helpful"), TASKS)
        self.assertTrue(any("search_mode" in p for p in problems), problems)

    def test_an_incomplete_or_errored_run_is_refused_and_says_which(self):
        problems = compare.problems_with(before_rows(), after_rows()[:-3], TASKS)
        self.assertTrue(any(p.startswith("AFTER run: 3 task(s) not run yet") for p in problems), problems)
        rows = before_rows()
        rows[0]["error"] = "boom"
        problems = compare.problems_with(rows, after_rows(), TASKS)
        self.assertTrue(any(p.startswith("BEFORE run:") and "errored" in p for p in problems), problems)

    def test_a_before_run_that_already_had_controls_is_not_a_baseline(self):
        problems = compare.problems_with(make_rows(repeat_limit=3), after_rows(), TASKS)
        self.assertTrue(any("not a baseline" in p and "repeat_limit" in p for p in problems), problems)

    def test_rows_made_before_the_controls_existed_read_as_off(self):
        self.assertEqual(compare.settings_of(before_rows()),
                         {"model": "tiny-model", "search_mode": "outage", "max_steps": 25,
                          "budget": None, "repeat_limit": None, "escalate": False})


class NumbersTests(unittest.TestCase):
    def setUp(self):
        self.result = compare.build("before", "after", before_rows(), after_rows(), TASKS, "abc1234")

    def test_the_stuck_rate_does_not_fall_but_unhandled_stuck_tasks_do(self):
        b, a = self.result["before"], self.result["after"]
        self.assertEqual((b["stuck_tasks"], a["stuck_tasks"]), (3, 3))  # a caught loop is still a loop
        self.assertEqual((b["stuck_unhandled_tasks"], a["stuck_unhandled_tasks"]), (3, 0))
        self.assertEqual((b["tickets"], a["tickets"]), (0, 3))

    def test_steps_and_cost_are_worked_out_from_the_rows(self):
        b, a = self.result["before"], self.result["after"]
        self.assertAlmostEqual(b["avg_steps"], (47 * 2 + 3 * 6) / 50)
        self.assertAlmostEqual(a["avg_steps"], (47 * 2 + 3 * 3) / 50)
        self.assertAlmostEqual(b["stuck_total_cost"], 3 * 0.0008)
        self.assertAlmostEqual(a["stuck_total_cost"], 3 * 0.0003)
        self.assertEqual((b["stuck_avg_steps"], a["stuck_avg_steps"]), (6, 3))
        self.assertEqual(a["stopped_by"], {"step_limit": 0, "budget": 0, "repeat": 3})

    def test_a_stopped_task_that_was_stuck_before_is_not_collateral_damage(self):
        ch = self.result["changes"]
        self.assertEqual(ch["good_tasks_stopped_by_a_control"], [])
        self.assertEqual(ch["regressions"], [])  # they failed before as well
        self.assertEqual(ch["newly_stuck"], [])

    def test_a_good_task_stopped_by_a_control_is_named(self):
        after = after_rows()
        row = next(r for r in after if r["id"] == "t12")  # fine before
        row |= {"stop_reason": "budget", "success": False, "looped": False, "reason": "stopped by the cost budget"}
        ch = compare.build("b", "a", before_rows(), after, TASKS)["changes"]
        self.assertEqual([i["id"] for i in ch["good_tasks_stopped_by_a_control"]], ["t12"])
        self.assertEqual([i["id"] for i in ch["regressions"]], ["t12"])
        self.assertEqual(ch["regressions"][0]["stop_reason"], "budget")

    def test_model_noise_is_reported_separately_from_the_controls(self):
        after = after_rows()
        row = next(r for r in after if r["id"] == "t10")  # stuck before, fine after, nothing stopped it
        row |= {"stop_reason": "reply", "looped": False, "success": True, "ticket_id": None, "max_repeat": 1}
        ch = compare.build("b", "a", before_rows(), after, TASKS)["changes"]
        self.assertEqual([i["id"] for i in ch["no_longer_stuck_without_a_control"]], ["t10"])
        self.assertEqual([i["id"] for i in ch["improvements"]], ["t10"])

    def test_tasks_that_recovered_alone_but_are_now_stopped_are_listed(self):
        rows = before_rows()
        row = next(r for r in rows if r["id"] == "t10")
        row |= {"success": True, "reason": "ok"}  # stuck, then recovered
        ch = compare.build("b", "a", rows, after_rows(), TASKS)["changes"]
        self.assertEqual([i["id"] for i in ch["recovered_on_their_own_before_but_stopped_now"]], ["t10"])
        self.assertIn("recovered on their own and passed", compare.render_markdown(
            compare.build("b", "a", rows, after_rows(), TASKS)))

    def test_the_category_table_adds_up(self):
        cats = self.result["by_category"]
        self.assertEqual(sum(c["tasks"] for c in cats.values()), 50)
        self.assertEqual(sum(c["stuck_before"] for c in cats.values()), 3)
        self.assertEqual(sum(c["stuck_after"] for c in cats.values()), 3)

    def test_the_report_says_what_it_should(self):
        text = compare.render_markdown(self.result)
        for expected in ("| Stuck tasks (the agent looped) | 3 (6%) | 3 (6%) |",
                         "| Stuck and left unhandled (no ticket) | 3 (6%) | 0 (0%) |",
                         "| Tickets opened for a human | 0 | 3 |", "repeat detection 3",
                         "repeat limit 3", "escalation on", "How to read this honestly", "Good tasks a control stopped by mistake",
                         "A stopped task always fails the judge"):
            self.assertIn(expected, text)

    def test_moved_handles_zero(self):
        self.assertEqual(compare.moved(0, 0), "n/a")
        self.assertEqual(compare.moved(0, 2), "up from 0")
        self.assertEqual(compare.moved(10, 5), "-50%")


class CommandTests(unittest.TestCase):
    def run_main(self, before, after):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, rows in (("b", before), ("a", after)):
                (root / "results" / name).mkdir(parents=True)
                (root / "results" / name / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            out = root / "docs"
            with mock.patch.object(compare, "RESULTS_DIR", root / "results"), \
                    contextlib.redirect_stdout(io.StringIO()):
                try:
                    compare.main(["--before", "b", "--after", "a", "--out", str(out)])
                except SystemExit as exc:
                    return exc.code, out
                written = {p.name: p.read_text() for p in out.iterdir()}
            return written, out

    def test_a_fair_pair_writes_both_files(self):
        written, _ = self.run_main(before_rows(), after_rows())
        self.assertEqual(set(written), {"results.json", "results.md"})
        self.assertEqual(json.loads(written["results.json"])["after"]["tickets"], 3)

    def test_an_unfair_pair_writes_nothing(self):
        code, out = self.run_main(before_rows(), after_rows(model="other"))
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
