"""Records the official "before" numbers from a finished eval run.

    python make_baseline.py baseline_weak_outage

It writes docs/baseline.json and docs/baseline.md, but ONLY if the run is complete (all 50 tasks,
none errored) and every task ran under one single setup (same model, search mode and step cap).
"""

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import eval_runner

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
DOCS_DIR = ROOT / "docs"
SETUP_FIELDS = ("model", "search_mode", "max_steps")


def problems_with(rows, tasks):
    """Reasons this run cannot be the baseline. An empty list means it can."""
    problems = []
    expected = [t["id"] for t in tasks]
    seen = [r["id"] for r in rows]
    if missing := sorted(set(expected) - set(seen)):
        problems.append(f"{len(missing)} task(s) not run yet: {', '.join(missing)}")
    if extra := sorted(set(seen) - set(expected)):
        problems.append(f"results contain tasks that are not in the exam: {', '.join(extra)}")
    if duplicated := sorted({i for i in seen if seen.count(i) > 1}):
        problems.append(f"tasks recorded more than once: {', '.join(duplicated)}")
    if errored := sorted(r["id"] for r in rows if r["error"] is not None):
        problems.append(f"{len(errored)} task(s) errored and must be re-run (--resume): {', '.join(errored)}")
    for field in SETUP_FIELDS:
        values = {r.get(field) for r in rows}
        if None in values:
            problems.append(f"some rows do not record '{field}' (run made before this was tracked)")
        elif len(values) > 1:
            problems.append(f"the run mixes different values of '{field}': {sorted(map(str, values))}")
    return problems


def compute(rows, tasks):
    """All the baseline numbers, worked out from the rows."""
    needs_search = {t["id"] for t in tasks if "search_orders" in t["expected_tools"]}
    summary = eval_runner.summarize(rows)
    search_rows = [r for r in rows if r["id"] in needs_search]
    return {
        "tasks": len(rows),
        "stuck_tasks": sum(bool(r["looped"]) for r in rows),
        "stuck_rate": summary["stuck_rate"],
        "hit_cap_tasks": sum(bool(r["hit_cap"]) for r in rows),
        "avg_steps": summary["avg_steps"],
        "avg_tokens": summary["avg_tokens"],
        "avg_cost": summary["avg_cost"],
        "total_cost": summary["total_cost"],
        "avg_seconds": summary["avg_seconds"],
        "success_rate": summary["success_rate"],
        "most_repeats_of_one_call": max(r["max_repeat"] for r in rows),
        "search_dependent": {
            "tasks": len(search_rows),
            "stuck_tasks": sum(bool(r["looped"]) for r in search_rows),
        },
        "by_category": summary["by_category"],
    }


def git_state():
    """The code version, so the numbers can be traced to exact code."""
    try:
        run = lambda *args: subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()  # noqa: E731
        commit = run("rev-parse", "--short", "HEAD")
        return commit + (" (plus uncommitted changes)" if run("status", "--porcelain") else "")
    except Exception:
        return "unknown"


def build(run_name, rows, tasks, today=None):
    first = rows[0]
    return {
        "run": run_name,
        "date": str(today or date.today()),
        "code_version": git_state(),
        "setup": {
            "model": first["model"],
            "search_mode": first["search_mode"],
            "step_cap": first["max_steps"],
            "controls": "none (no repeat detection, budget or escalation; only the step cap above)",
            "tasks": f"tasks.jsonl, {len(tasks)} tasks",
            "stuck_means": f"hit the step cap, or made the same call (same tool and arguments) {eval_runner.LOOP_AT}+ times",
            "reference_price_per_million_tokens": {"input": eval_runner.PRICE_IN_PER_M, "output": eval_runner.PRICE_OUT_PER_M},
        },
        "results": compute(rows, tasks),
    }


def render_markdown(b):
    s, r = b["setup"], b["results"]
    lines = [
        "# Baseline: the agent before any controls",
        "",
        f"Measured on {b['date']} from run `{b['run']}`, code version `{b['code_version']}`.",
        "",
        "## Setup",
        "",
        f"- **Model:** `{s['model']}`",
        f"- **Search tool mode:** `{s['search_mode']}`",
        f"- **Step cap:** {s['step_cap']} (a safety net, not a control)",
        f"- **Controls:** {s['controls']}",
        f"- **Exam:** {s['tasks']}",
        f"- **Stuck means:** {s['stuck_means']}",
        f"- **Cost:** tokens at a fixed reference price of ${s['reference_price_per_million_tokens']['input']:.2f} (input) "
        f"and ${s['reference_price_per_million_tokens']['output']:.2f} (output) per million tokens, since the model is free",
        "",
        "## Headline numbers",
        "",
        "| Metric | Baseline |",
        "|---|---|",
        f"| **Stuck rate** | **{r['stuck_rate']:.0%}** ({r['stuck_tasks']} of {r['tasks']} tasks) |",
        f"| Tasks that hit the step cap | {r['hit_cap_tasks']} |",
        f"| Most repeats of one identical call | {r['most_repeats_of_one_call']} |",
        f"| **Average steps per task** | **{r['avg_steps']:.2f}** |",
        f"| Average tokens per task | {r['avg_tokens']:,.0f} |",
        f"| **Average cost per task** | **${r['avg_cost']:.6f}** (total ${r['total_cost']:.6f}) |",
        f"| Average time per task | {r['avg_seconds']:.1f}s |",
        f"| Tasks that need name search | {r['search_dependent']['tasks']} "
        f"({r['search_dependent']['stuck_tasks']} of them stuck) |",
        "",
        "## By category",
        "",
        "| Category | Tasks | Stuck | Avg steps | Avg cost |",
        "|---|---|---|---|---|",
    ]
    for name, c in r["by_category"].items():
        lines.append(f"| {name} | {c['tasks']} | {c['stuck_rate']:.0%} | {c['avg_steps']:.2f} | ${c['avg_cost']:.6f} |")
    lines += ["", "## Notes", ""]
    if s["search_mode"] == "outage":
        lines += [
            f"- In `outage` mode every name search fails, so the {r['search_dependent']['tasks']} tasks that need one cannot "
            f"be completed. The exam's pass/fail score ({r['success_rate']:.0%} here) therefore says little. "
            "The numbers to compare after adding controls are the stuck rate, steps and cost.",
        ]
    lines += [
        f"- The model was chosen because it repeats calls under this failure (a stronger model retried once and stopped). "
        "These numbers describe that setup, not every model.",
        f"- Reproduce with: `OPENROUTER_MODEL=\"{s['model']}\" python eval_runner.py --agent loop "
        f"--search {s['search_mode']} --run {b['run']}`, then `python make_baseline.py {b['run']}`.",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write the baseline from a finished eval run.")
    parser.add_argument("run", help="run name, the folder inside results/")
    parser.add_argument("--out", default=str(DOCS_DIR), help="where to write baseline.json and baseline.md")
    args = parser.parse_args(argv)

    results_file = RESULTS_DIR / args.run / "results.jsonl"
    if not results_file.exists():
        sys.exit(f"No results found at {results_file}")
    rows = [json.loads(line) for line in results_file.read_text().splitlines() if line.strip()]
    tasks = eval_runner.load_tasks()

    problems = problems_with(rows, tasks)
    if problems:
        print("This run cannot be the baseline yet:")
        print("\n".join(f"  - {p}" for p in problems))
        sys.exit(1)

    baseline = build(args.run, rows, tasks)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "baseline.json").write_text(json.dumps(baseline, indent=2) + "\n")
    (out / "baseline.md").write_text(render_markdown(baseline))
    print(f"Wrote {out / 'baseline.json'} and {out / 'baseline.md'}")
    return baseline


if __name__ == "__main__":
    main()
