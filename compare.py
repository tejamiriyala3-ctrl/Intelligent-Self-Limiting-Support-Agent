"""Compares two finished eval runs: BEFORE (no controls) and AFTER (controls on).

    python compare.py --before baseline_weak_outage --after after_all_controls

It writes docs/results.json and docs/results.md, but ONLY if the comparison is fair:
  * both runs are complete (all 50 tasks, none errored) and each ran under one single setup;
  * both used the same model and the same search failure mode;
  * the BEFORE run had no controls on (no budget, no repeat limit, no escalation).
Only the controls may differ between the two runs.
"""

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import eval_runner
import make_baseline

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
DOCS_DIR = ROOT / "docs"
CONTROL_STOPS = ("step_limit", "budget", "repeat")  # the reasons a control can stop a task


def settings_of(rows):
    """The setup a run recorded. Rows made before a field existed read as 'off'."""
    first = rows[0]
    return {
        "model": first.get("model"),
        "search_mode": first.get("search_mode"),
        "max_steps": first.get("max_steps"),
        "budget": first.get("budget"),
        "repeat_limit": first.get("repeat_limit"),
        "escalate": bool(first.get("escalate")),
    }


def problems_with(before_rows, after_rows, tasks):
    """Reasons these two runs cannot be compared fairly. An empty list means they can."""
    problems = [f"BEFORE run: {p}" for p in make_baseline.problems_with(before_rows, tasks)]
    problems += [f"AFTER run: {p}" for p in make_baseline.problems_with(after_rows, tasks)]
    if problems:
        return problems
    before, after = settings_of(before_rows), settings_of(after_rows)
    for field in ("model", "search_mode"):
        if before[field] != after[field]:
            problems.append(f"the runs used different values of '{field}': "
                            f"{before[field]!r} before, {after[field]!r} after")
    controls_on = [name for name in ("budget", "repeat_limit") if before[name]] + (
        ["escalate"] if before["escalate"] else [])
    if controls_on:
        problems.append(f"the BEFORE run already had controls on ({', '.join(controls_on)}), so it is not a baseline")
    return problems


def measure(rows):
    """The headline numbers for one run, worked out from its rows."""
    summary = eval_runner.summarize(rows)
    stuck = [r for r in rows if r["looped"]]
    return {
        "tasks": len(rows),
        "stuck_tasks": len(stuck),
        "stuck_rate": summary["stuck_rate"],
        # stuck AND no ticket opened: the customer was left with nothing and nobody was told
        "stuck_unhandled_tasks": sum(r.get("ticket_id") is None for r in stuck),
        "stuck_unhandled_rate": sum(r.get("ticket_id") is None for r in stuck) / len(rows),
        "avg_steps": summary["avg_steps"],
        "avg_tokens": summary["avg_tokens"],
        "avg_cost": summary["avg_cost"],
        "total_cost": summary["total_cost"],
        "stuck_total_cost": sum(r["cost"] for r in stuck),
        "stuck_avg_steps": sum(r["steps"] for r in stuck) / len(stuck) if stuck else 0.0,
        "success_rate": summary["success_rate"],
        "tickets": sum(r.get("ticket_id") is not None for r in rows),
        "stopped_by": {reason: sum(r.get("stop_reason") == reason for r in rows) for reason in CONTROL_STOPS},
        "most_repeats_of_one_call": max(r["max_repeat"] for r in rows),
        "max_steps_used": max(r["steps"] for r in rows),
    }


def by_category(before_rows, after_rows):
    out = {}
    for category in sorted({r["category"] for r in before_rows}):
        b = [r for r in before_rows if r["category"] == category]
        a = [r for r in after_rows if r["category"] == category]
        out[category] = {
            "tasks": len(b),
            "stuck_before": sum(bool(r["looped"]) for r in b),
            "stuck_after": sum(bool(r["looped"]) for r in a),
            "success_before": sum(bool(r["success"]) for r in b),
            "success_after": sum(bool(r["success"]) for r in a),
            "avg_steps_before": sum(r["steps"] for r in b) / len(b),
            "avg_steps_after": sum(r["steps"] for r in a) / len(a),
            "avg_cost_before": sum(r["cost"] for r in b) / len(b),
            "avg_cost_after": sum(r["cost"] for r in a) / len(a),
        }
    return out


def task_changes(before_rows, after_rows):
    """Tasks whose outcome changed, so nothing is hidden inside an average."""
    before = {r["id"]: r for r in before_rows}
    changes = {"regressions": [], "improvements": [], "good_tasks_stopped_by_a_control": [],
               "newly_stuck": [], "no_longer_stuck_without_a_control": [],
               "recovered_on_their_own_before_but_stopped_now": []}
    for after in after_rows:
        b = before[after["id"]]
        stop = after.get("stop_reason")
        info = {"id": after["id"], "category": after["category"], "stop_reason": stop,
                "steps_before": b["steps"], "steps_after": after["steps"],
                "cost_before": b["cost"], "cost_after": after["cost"],
                "reason_before": b["reason"], "reason_after": after["reason"]}
        if b["success"] and not after["success"]:
            changes["regressions"].append(info)
        if not b["success"] and after["success"]:
            changes["improvements"].append(info)
        if not b["looped"] and stop in CONTROL_STOPS:
            changes["good_tasks_stopped_by_a_control"].append(info)
        if not b["looped"] and after["looped"]:
            changes["newly_stuck"].append(info)
        if b["looped"] and b["success"] and stop in CONTROL_STOPS:
            # Looped before, but then recovered by itself and passed. The control cut that short.
            changes["recovered_on_their_own_before_but_stopped_now"].append(info)
        if b["looped"] and not after["looped"]:
            # Not stuck now, and no control stopped it: the model simply behaved differently this time.
            changes["no_longer_stuck_without_a_control"].append(info)
    return changes


def build(before_name, after_name, before_rows, after_rows, tasks, code_version=None):
    before, after = measure(before_rows), measure(after_rows)
    return {
        "date": date.today().isoformat(),
        "code_version": code_version,
        "before_run": before_name,
        "after_run": after_name,
        "before_setup": settings_of(before_rows),
        "after_setup": settings_of(after_rows),
        "tasks": [t["id"] for t in tasks],
        "before": before,
        "after": after,
        "by_category": by_category(before_rows, after_rows),
        "changes": task_changes(before_rows, after_rows),
    }


# ---------- writing the report ----------

def pct(x):
    return f"{x:.0%}"


def moved(before, after):
    """How much a number moved, as a percentage of where it started."""
    if before == 0:
        return "n/a" if after == 0 else "up from 0"
    return f"{(after - before) / before:+.0%}"


def render_markdown(result):
    b, a = result["before"], result["after"]
    bs, as_ = result["before_setup"], result["after_setup"]
    money = lambda x: f"${x:.6f}"  # noqa: E731
    rows = [
        ("Stuck tasks (the agent looped)", f"{b['stuck_tasks']} ({pct(b['stuck_rate'])})",
         f"{a['stuck_tasks']} ({pct(a['stuck_rate'])})", ""),
        ("Stuck and left unhandled (no ticket)", f"{b['stuck_unhandled_tasks']} ({pct(b['stuck_unhandled_rate'])})",
         f"{a['stuck_unhandled_tasks']} ({pct(a['stuck_unhandled_rate'])})", ""),
        ("Average steps per task", f"{b['avg_steps']:.2f}", f"{a['avg_steps']:.2f}",
         moved(b["avg_steps"], a["avg_steps"])),
        ("Average cost per task", money(b["avg_cost"]), money(a["avg_cost"]),
         moved(b["avg_cost"], a["avg_cost"])),
        ("Total cost, all 50 tasks", money(b["total_cost"]), money(a["total_cost"]),
         moved(b["total_cost"], a["total_cost"])),
        ("Cost spent on the stuck tasks", money(b["stuck_total_cost"]), money(a["stuck_total_cost"]),
         moved(b["stuck_total_cost"], a["stuck_total_cost"])),
        ("Average steps of a stuck task", f"{b['stuck_avg_steps']:.2f}", f"{a['stuck_avg_steps']:.2f}",
         moved(b["stuck_avg_steps"], a["stuck_avg_steps"])),
        ("Longest run (steps)", str(b["max_steps_used"]), str(a["max_steps_used"]), ""),
        ("Most repeats of one identical call", str(b["most_repeats_of_one_call"]),
         str(a["most_repeats_of_one_call"]), ""),
        ("Tickets opened for a human", str(b["tickets"]), str(a["tickets"]), ""),
        ("Success rate", pct(b["success_rate"]), pct(a["success_rate"]), ""),
    ]
    ch = result["changes"]

    def setting(s):
        return (f"model `{s['model']}`, search `{s['search_mode']}`, step cap {s['max_steps']}, "
                f"budget {('$%.6f' % s['budget']) if s['budget'] else 'off'}, "
                f"repeat limit {s['repeat_limit'] or 'off'}, escalation {'on' if s['escalate'] else 'off'}")

    lines = [
        "# Before vs after: results",
        "",
        f"Compared on {result['date']}" + (f" (code version `{result['code_version']}`)" if result["code_version"] else "")
        + f". Same {len(result['tasks'])} tasks, same model, same failure; only the controls differ.",
        "",
        f"- **BEFORE** (`{result['before_run']}`): {setting(bs)}",
        f"- **AFTER** (`{result['after_run']}`): {setting(as_)}",
        "",
        "| Measure | Before | After | Change |",
        "|---|---|---|---|",
        *[f"| {name} | {x} | {y} | {z} |" for name, x, y, z in rows],
        "",
        f"Tasks stopped by a control in the AFTER run: step limit {a['stopped_by']['step_limit']}, "
        f"cost budget {a['stopped_by']['budget']}, repeat detection {a['stopped_by']['repeat']}.",
        "",
        "## By category",
        "",
        "| Category | Tasks | Stuck before > after | Passed before > after | Avg steps before > after | Avg cost before > after |",
        "|---|---|---|---|---|---|",
    ]
    for category, c in result["by_category"].items():
        lines.append(
            f"| {category} | {c['tasks']} | {c['stuck_before']} > {c['stuck_after']} | "
            f"{c['success_before']} > {c['success_after']} | "
            f"{c['avg_steps_before']:.2f} > {c['avg_steps_after']:.2f} | "
            f"${c['avg_cost_before']:.6f} > ${c['avg_cost_after']:.6f} |")

    def task_list(title, items, note):
        out = ["", f"## {title}", "", note, ""]
        if not items:
            return out + ["None."]
        out += ["| Task | Category | Stopped by | Steps | Cost | Result before | Result after |", "|---|---|---|---|---|---|---|"]
        for i in items:
            out.append(f"| {i['id']} | {i['category']} | {i['stop_reason'] or 'nothing'} | "
                       f"{i['steps_before']} > {i['steps_after']} | "
                       f"${i['cost_before']:.6f} > ${i['cost_after']:.6f} | {i['reason_before']} | {i['reason_after']} |")
        return out

    lines += task_list("Good tasks a control stopped by mistake",
                       ch["good_tasks_stopped_by_a_control"],
                       "Tasks that were NOT stuck before but were stopped by a control after. A repeat stop means the same call was asked "
                       "for the limit number of times, which is 'stuck' by our own definition. So these are most likely the model "
                       "behaving differently this run, not proof that a harmless task was cut off.")
    lines += task_list("Stuck before, but recovered on their own and passed (now stopped)",
                       ch["recovered_on_their_own_before_but_stopped_now"],
                       "The agent repeated a call, then finished by itself and passed the judge. A control now stops these "
                       "earlier and hands them to a person. The judge counts a stopped task as a fail, so this is the main reason "
                       "the success rate falls. It is the price of stopping loops early.")
    lines += task_list("Tasks that passed before and fail now", ch["regressions"],
                       "A stopped task always fails the judge. Check each one: was it stuck before, or a good task?")
    lines += task_list("Tasks that failed before and pass now", ch["improvements"],
                       "Without a control stopping anything, these are the model behaving differently, not the controls helping.")
    lines += task_list("Tasks that became stuck", ch["newly_stuck"],
                       "Not stuck before, stuck now.")
    lines += task_list("Stuck before, not stuck now, with no control involved", ch["no_longer_stuck_without_a_control"],
                       "The model simply did something different this run. This is run-to-run noise, not an effect of the controls.")
    lines += [
        "",
        "## How to read this honestly",
        "",
        "- **Stuck means the agent looped, whether or not a control caught it.** A task a control stopped still counts as stuck, "
        "so the stuck rate is not expected to fall. What the controls change is the steps and cost wasted on loops, and "
        "whether the customer is left with nothing (no ticket) or handed to a person.",
        "- **A stopped task always fails the judge.** Escalation makes a failure safe; it does not turn it into a pass.",
        "- **One run each, one weak model, one failure type.** The model is not fully repeatable, so small differences "
        "(including the last two tables) can be run-to-run noise.",
        "- **The settings were picked from the baseline of these same 50 tasks,** so they may look better here than they would on new tasks.",
        "",
    ]
    return "\n".join(lines)


def code_version():
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True)
        return out.stdout.strip() or None
    except OSError:
        return None


def load_rows(run):
    path = RESULTS_DIR / run / "results.jsonl"
    if not path.exists():
        sys.exit(f"No results found at {path}")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare a BEFORE run with an AFTER run.")
    parser.add_argument("--before", required=True, help="run name of the no-controls baseline (folder in results/)")
    parser.add_argument("--after", required=True, help="run name of the run with controls on")
    parser.add_argument("--out", default=str(DOCS_DIR), help="where to write results.json and results.md")
    args = parser.parse_args(argv)

    before_rows, after_rows = load_rows(args.before), load_rows(args.after)
    tasks = eval_runner.load_tasks()
    problems = problems_with(before_rows, after_rows, tasks)
    if problems:
        print("These runs cannot be compared fairly yet:")
        print("\n".join(f"  - {p}" for p in problems))
        sys.exit(1)

    result = build(args.before, args.after, before_rows, after_rows, tasks, code_version())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "results.md").write_text(render_markdown(result))
    print(f"Wrote {out / 'results.json'} and {out / 'results.md'}")
    return result


if __name__ == "__main__":
    main()
