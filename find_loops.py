"""Finds the tasks where the agent got stuck, and saves the clearest traces as evidence.

Examples:
    python find_loops.py before_trial               (list the stuck tasks of a run)
    python find_loops.py before_trial --save 3      (also copy the 3 worst traces to docs/before/)
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

import tracing

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
SAVE_DIR = ROOT / "docs" / "before"


def load_rows(run_dir):
    text = (Path(run_dir) / "results.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def stuck_tasks(rows):
    """Tasks that looped (hit the cap, or repeated one call 3+ times), worst first."""
    stuck = [r for r in rows if r["error"] is None and r["looped"]]
    return sorted(stuck, key=lambda r: (r["hit_cap"], r["max_repeat"], r["steps"]), reverse=True)


def overall_line(rows):
    """The honest big picture, so showing a few bad traces is not cherry-picking."""
    done = [r for r in rows if r["error"] is None]
    stuck = [r for r in done if r["looped"]]
    errors = len(rows) - len(done)
    rate = f"{len(stuck) / len(done):.0%}" if done else "n/a"
    note = f"  ({errors} task(s) errored and are not counted)" if errors else ""
    return f"{len(stuck)} of {len(done)} completed tasks got stuck ({rate}){note}"


def find_trace(run_dir, task_id):
    """The newest saved trace file for a task, or None."""
    found = sorted((Path(run_dir) / "traces").glob(f"*_{task_id}.json"))
    return found[-1] if found else None


def save_traces(run_dir, tasks, save_dir=SAVE_DIR):
    """Copy each task's trace (raw JSON plus a readable text version) into save_dir."""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for task in tasks:
        source = find_trace(run_dir, task["id"])
        if source is None:
            continue
        shutil.copy(source, save_dir / f"{task['id']}.json")
        record = json.loads(source.read_text())
        (save_dir / f"{task['id']}.txt").write_text(tracing.format_trace(record) + "\n")
        saved.append(task["id"])
    return saved


def format_list(rows):
    lines = [overall_line(rows), ""]
    stuck = stuck_tasks(rows)
    if not stuck:
        lines.append("No task looped in this run.")
        return "\n".join(lines)
    lines.append(f"{'task':<6}{'category':<12}{'steps':>6}{'repeats':>9}  hit cap  calls")
    for r in stuck:
        calls = ", ".join(r["tools_called"][:4]) + (" ..." if len(r["tools_called"]) > 4 else "")
        lines.append(f"{r['id']:<6}{r['category']:<12}{r['steps']:>6}{r['max_repeat']:>9}  {str(r['hit_cap']):<8} {calls}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="List the stuck tasks of an eval run.")
    parser.add_argument("run", help="run name, e.g. before_trial (the folder inside results/)")
    parser.add_argument("--save", type=int, default=0, help="copy the worst N traces to docs/before/")
    args = parser.parse_args()

    run_dir = RESULTS_DIR / args.run
    if not (run_dir / "results.jsonl").exists():
        sys.exit(f"No results found in {run_dir}")
    rows = load_rows(run_dir)
    print(format_list(rows))
    if args.save:
        saved = save_traces(run_dir, stuck_tasks(rows)[: args.save])
        print(f"\nSaved {len(saved)} trace(s) to docs/before/: {', '.join(saved) or 'none'}")


if __name__ == "__main__":
    main()
