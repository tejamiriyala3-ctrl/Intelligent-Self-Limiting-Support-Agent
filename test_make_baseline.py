"""Tests make_baseline.py on made-up results. Run: python test_make_baseline.py"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import eval_runner
import make_baseline

TASKS = eval_runner.load_tasks()
SEARCH_TASKS = [t["id"] for t in TASKS if "search_orders" in t["expected_tools"]]


def make_rows(stuck_ids=(), **overrides):
    """One finished row per task. Tasks in stuck_ids repeated a call; the rest were quick."""
    rows = []
    for task in TASKS:
        stuck = task["id"] in stuck_ids
        rows.append({
            "id": task["id"], "category": task["category"], "error": None, "success": True,
            "steps": 6 if stuck else 2, "input_tokens": 3000 if stuck else 1000, "output_tokens": 200,
            "cost": 0.0004, "hit_cap": False, "looped": stuck, "max_repeat": 4 if stuck else 1,
            "seconds": 5.0, "model": "tiny-model", "search_mode": "outage", "max_steps": 25,
        } | overrides)
    return rows


class ValidationTests(unittest.TestCase):
    def test_a_complete_single_setup_run_is_accepted(self):
        self.assertEqual(make_baseline.problems_with(make_rows(), TASKS), [])

    def test_missing_tasks_are_named(self):
        rows = make_rows()[:-3]
        text = " ".join(make_baseline.problems_with(rows, TASKS))
        self.assertIn("3 task(s) not run yet", text)
        self.assertIn(TASKS[-1]["id"], text)

    def test_errored_tasks_are_refused(self):
        rows = make_rows()
        rows[4]["error"] = "RateLimitError"
        self.assertIn("errored", " ".join(make_baseline.problems_with(rows, TASKS)))

    def test_extra_and_duplicate_tasks_are_refused(self):
        rows = make_rows()
        rows.append({**rows[0]})
        rows.append({**rows[0], "id": "t99"})
        text = " ".join(make_baseline.problems_with(rows, TASKS))
        self.assertIn("recorded more than once: t01", text)
        self.assertIn("not in the exam: t99", text)

    def test_a_mixed_setup_is_refused(self):
        for field, other in (("model", "other-model"), ("max_steps", 10), ("search_mode", "unhelpful")):
            rows = make_rows()
            rows[7][field] = other
            self.assertIn(f"mixes different values of '{field}'", " ".join(make_baseline.problems_with(rows, TASKS)))

    def test_rows_that_do_not_record_the_setup_are_refused(self):
        rows = make_rows()
        del rows[0]["max_steps"]
        self.assertIn("do not record 'max_steps'", " ".join(make_baseline.problems_with(rows, TASKS)))


class NumbersTests(unittest.TestCase):
    def test_headline_numbers(self):
        stuck = SEARCH_TASKS[:10]
        r = make_baseline.compute(make_rows(stuck_ids=stuck), TASKS)
        self.assertEqual((r["tasks"], r["stuck_tasks"]), (50, 10))
        self.assertAlmostEqual(r["stuck_rate"], 0.2)
        self.assertAlmostEqual(r["avg_steps"], (10 * 6 + 40 * 2) / 50)
        self.assertAlmostEqual(r["avg_tokens"], (10 * 3200 + 40 * 1200) / 50)
        self.assertAlmostEqual(r["avg_cost"], 0.0004)
        self.assertEqual(r["most_repeats_of_one_call"], 4)
        self.assertEqual(r["search_dependent"], {"tasks": len(SEARCH_TASKS), "stuck_tasks": 10})
        self.assertEqual(r["hit_cap_tasks"], 0)

    def test_hitting_the_cap_is_counted_separately(self):
        rows = make_rows(stuck_ids=SEARCH_TASKS[:2])
        rows[0]["hit_cap"] = True
        self.assertEqual(make_baseline.compute(rows, TASKS)["hit_cap_tasks"], 1)


class FilesTests(unittest.TestCase):
    def run_main(self, rows, folder):
        run_dir = Path(folder) / "results" / "my_run"
        run_dir.mkdir(parents=True)
        (run_dir / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        out = Path(folder) / "docs"

        def go():  # the patches must still be in place when the script actually runs
            with mock.patch.object(make_baseline, "RESULTS_DIR", Path(folder) / "results"), \
                    contextlib.redirect_stdout(io.StringIO()):
                return make_baseline.main(["my_run", "--out", str(out)])

        return out, go

    def test_writes_json_and_markdown_for_a_complete_run(self):
        with tempfile.TemporaryDirectory() as folder:
            out, go = self.run_main(make_rows(stuck_ids=SEARCH_TASKS[:10]), folder)
            baseline = go()
            saved = json.loads((out / "baseline.json").read_text())
            text = (out / "baseline.md").read_text()
        self.assertEqual(saved["setup"]["model"], "tiny-model")
        self.assertEqual(saved["setup"]["step_cap"], 25)
        self.assertEqual(saved["results"]["stuck_tasks"], 10)
        self.assertEqual(baseline["run"], "my_run")
        for expected in ("**20%** (10 of 50 tasks)", "`tiny-model`", "`outage`", "Step cap:** 25",
                         "cannot be completed", "make_baseline.py my_run"):
            self.assertIn(expected, text)

    def test_the_outage_note_only_appears_for_the_outage_mode(self):
        rows = make_rows(search_mode="unhelpful")
        text = make_baseline.render_markdown(make_baseline.build("r", rows, TASKS))
        self.assertNotIn("cannot be completed", text)

    def test_an_incomplete_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            out, go = self.run_main(make_rows()[:20], folder)
            with self.assertRaises(SystemExit):
                go()
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
