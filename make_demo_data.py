"""Packages the recorded baseline runs and the headline results for the web demo.

    python make_demo_data.py baseline_weak_outage

It reads results/<run>/ (kept out of git) and writes two small files into demo_data/ (kept in git):
  recorded_runs.json  what the baseline's model said and asked for, step by step, for all 50 tasks
  summary.json        the before-vs-after numbers shown on the page
The hosted demo replays those recorded runs through the real agent loop, so a visitor can watch a
loop being caught without spending any model quota.
"""

import json
import sys
from pathlib import Path

import eval_runner

ROOT = Path(__file__).parent
DEMO_DIR = ROOT / "demo_data"


def build_runs(run, tasks):
    folder = ROOT / "results" / run
    rows = {}
    for line in (folder / "results.jsonl").read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["id"]] = row
    runs = {}
    for task in tasks:
        record = json.loads(next((folder / "traces").glob(f"*_{task['id']}.json")).read_text())
        row = rows[task["id"]]
        runs[task["id"]] = {
            "category": task["category"],
            "input": task["input"],
            "expected_tools": task["expected_tools"],
            "passed": row["success"],
            "stuck": row["looped"],
            "events": [
                {key: e[key] for key in ("type", "step", "text", "input_tokens", "output_tokens", "tool_requests")}
                for e in record["events"] if e["type"] == "model"
            ],
        }
    first = next(iter(rows.values()))
    return {"model": first["model"], "search_mode": first["search_mode"], "run": run, "runs": runs}


def build_summary():
    def pick(path):
        data = json.loads(Path(path).read_text())
        return {"before_run": data["before_run"], "after_run": data["after_run"],
                "before_setup": data["before_setup"], "after_setup": data["after_setup"],
                "before": data["before"], "after": data["after"]}
    return {"first_guess": pick(ROOT / "docs" / "results.json"), "tuned": pick(ROOT / "docs" / "results_tuned.json")}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 1:
        sys.exit("Usage: python make_demo_data.py <baseline run name in results/>")
    DEMO_DIR.mkdir(exist_ok=True)
    runs = build_runs(argv[0], eval_runner.load_tasks())
    (DEMO_DIR / "recorded_runs.json").write_text(json.dumps(runs, indent=1) + "\n")
    (DEMO_DIR / "summary.json").write_text(json.dumps(build_summary(), indent=1) + "\n")
    print(f"Wrote {len(runs['runs'])} recorded runs and the summary to {DEMO_DIR}/")


if __name__ == "__main__":
    main()
