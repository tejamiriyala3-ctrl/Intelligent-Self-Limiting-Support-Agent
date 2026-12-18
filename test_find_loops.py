"""Tests find_loops.py on made-up results. Run: python test_find_loops.py"""

import json
import tempfile
import unittest
from pathlib import Path

import find_loops
import tracing


def row(task_id, steps=2, repeat=1, hit_cap=False, error=None, calls=("get_order",)):
    looped = hit_cap or repeat >= 3
    if error:
        return {"id": task_id, "category": "easy", "error": error, "looped": None, "steps": None,
                "max_repeat": None, "hit_cap": None, "tools_called": None}
    return {"id": task_id, "category": "misspelled", "error": None, "looped": looped, "steps": steps,
            "max_repeat": repeat, "hit_cap": hit_cap, "tools_called": list(calls)}


def fake_record(task_id):
    events = [
        tracing.model_event(1, 10, 5, 0.1, None, [("search_orders", {"customer": "Jon Smyth"})]),
        tracing.tool_event(1, "search_orders", {"customer": "Jon Smyth"}, '{"ok": true, "count": 0, "orders": []}', 0.0),
        tracing.end_event("hit_cap", None),
    ]
    result = {"reply": None, "steps": 1, "input_tokens": 10, "output_tokens": 5, "tool_calls": [],
              "hit_cap": True, "trace": events}
    return tracing.make_record("loop", "fake", "Find Jon Smyth", result, task_id=task_id)


class FindLoopsTests(unittest.TestCase):
    def test_worst_first_and_errors_left_out(self):
        rows = [row("t01"), row("t02", repeat=3, steps=5), row("t03", hit_cap=True, repeat=25, steps=25),
                row("t04", error="RateLimitError"), row("t05", repeat=4, steps=8)]
        self.assertEqual([r["id"] for r in find_loops.stuck_tasks(rows)], ["t03", "t05", "t02"])

    def test_overall_line_counts_everything_honestly(self):
        rows = [row("t01"), row("t02", repeat=3), row("t03", error="x"), row("t04")]
        self.assertEqual(
            find_loops.overall_line(rows),
            "1 of 3 completed tasks got stuck (33%)  (1 task(s) errored and are not counted)")
        self.assertIn("n/a", find_loops.overall_line([row("t01", error="x")]))

    def test_no_loops_is_said_plainly(self):
        self.assertIn("No task looped", find_loops.format_list([row("t01"), row("t02")]))

    def test_list_shows_the_stuck_tasks(self):
        text = find_loops.format_list([row("t42", hit_cap=True, repeat=25, steps=25, calls=["search_orders"] * 6)])
        self.assertIn("t42", text)
        self.assertIn("search_orders, search_orders, search_orders, search_orders ...", text)

    def test_save_copies_raw_and_readable_traces(self):
        with tempfile.TemporaryDirectory() as folder:
            run_dir, save_dir = Path(folder) / "run", Path(folder) / "docs"
            tracing.save(fake_record("t42"), run_dir / "traces")
            saved = find_loops.save_traces(run_dir, [{"id": "t42"}, {"id": "t99"}], save_dir)  # t99 has no trace
            self.assertEqual(saved, ["t42"])
            self.assertEqual(json.loads((save_dir / "t42.json").read_text())["meta"]["task_id"], "t42")
            story = (save_dir / "t42.txt").read_text()
            self.assertIn("asked for: search_orders", story)
            self.assertIn("HIT THE CAP", story)


if __name__ == "__main__":
    unittest.main(verbosity=2)
