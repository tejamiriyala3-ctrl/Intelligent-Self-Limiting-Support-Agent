"""Tests the live demo in fake mode (no API). Run: python test_demo_live.py"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import database
import demo_live


def run_demo(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rows = demo_live.main(list(argv))
    return rows, out.getvalue()


class DemoTests(unittest.TestCase):
    def test_fake_demo_shows_a_normal_run_and_a_simulated_loop(self):
        before = database.DB_PATH
        rows, text = run_demo("--fake")
        self.assertEqual([(r["id"], r["verdict"]) for r in rows], [("t13", "PASS"), ("t42", "FAIL")])
        self.assertEqual(database.DB_PATH, before)  # support.db was never pointed at
        for expected in ("FAKE MODE", "SIMULATED", "it asks to use the tool  get_order",
                         "VERDICT: PASS", "VERDICT: FAIL", "hit the step cap", "stuck/looping: YES",
                         "STEP LIMIT stopped the run", "polite message"):
            self.assertIn(expected, text)
        self.assertEqual(rows[1]["steps"], 8)  # the fake loop is cut off at the demo's cap of 8

    def test_a_budget_stops_the_fake_loop_before_the_step_limit(self):
        # each fake call costs $0.00007, so a $0.0002 budget is crossed on the third call
        rows, text = run_demo("--fake", "--ids", "t42", "--budget", "0.0002")
        self.assertEqual(rows[0]["steps"], 3)
        for expected in ("cost budget: $0.000200", "COST BUDGET stopped the run", "NOT carried out",
                         "cost so far $0.000210", "stopped by the cost budget"):
            self.assertIn(expected, text)
        self.assertNotIn("STEP LIMIT stopped", text)

    def test_repeat_detection_stops_the_fake_loop_before_the_step_limit(self):
        rows, text = run_demo("--fake", "--ids", "t42", "--repeat-limit", "3")
        self.assertEqual(rows[0]["steps"], 3)
        for expected in ("repeat limit: 3", "REPEAT DETECTION stopped the run", "was NOT run",
                         "stopped by repeat detection", "stuck/looping: YES"):
            self.assertIn(expected, text)
        self.assertNotIn("STEP LIMIT stopped", text)

    def test_escalation_opens_a_ticket_and_shows_it(self):
        rows, text = run_demo("--fake", "--ids", "t42", "--repeat-limit", "3", "--escalate")
        for expected in ("escalation: on", "'needs human' ticket was opened: #1", "ticket #1 for a person",
                         "status open, stopped by repeat", "someone will follow up"):
            self.assertIn(expected, text)

    def test_fake_loop_is_marked_as_made_up_every_time(self):
        _, text = run_demo("--fake", "--ids", "t42")
        self.assertIn("a SIMULATED loop (made up)", text)

    def test_save_writes_the_same_text_to_a_notes_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(demo_live, "NOTES_DIR", Path(folder) / "notes"):
                _, text = run_demo("--fake", "--ids", "t13", "--save")
                files = list((Path(folder) / "notes").glob("demo-*.txt"))
            self.assertEqual(len(files), 1)
            self.assertIn("VERDICT: PASS", files[0].read_text())

    def test_unknown_task_and_unscripted_fake_task_are_refused(self):
        for argv in (["--ids", "t99"], ["--fake", "--ids", "t01"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                demo_live.main(argv)


if __name__ == "__main__":
    unittest.main(verbosity=2)
