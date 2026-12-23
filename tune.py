"""Tunes the control thresholds by REPLAYING the recorded baseline, so it costs nothing.

    python tune.py --baseline baseline_weak_outage

The baseline run has no controls, and its traces record what the model said, step by step. Here a
stand-in model "says" exactly those recorded things to the REAL agent loop, with the control being
tested switched on. The real code decides when to stop, so no rule is re-implemented by hand.

Before any setting is trusted, a replay with NO controls must reproduce the recorded baseline task
by task (steps, cost, tools, pass or fail). If it does not, the replay is wrong and nothing is written.

What a replay can and cannot tell us:
  * It is exact about WHEN a control would have stopped each recorded run.
  * It cannot show what the model would have done differently from that point or on a new run.
    A stopped run is simply cut off; the model is never asked again. The result is an estimate.

THE DECISION RULE (fixed here, before looking at any numbers):
  For each control separately, on the ODD-numbered tasks only (the selection half):
    1. A setting qualifies if it stops at most 5% (rounded down) of the tasks that PASSED in the
       baseline, and saves at least 5% of the cost.
    2. Of the qualifying settings, pick the one that saves the most cost (a tie goes to the looser one).
    3. If none qualifies, that control is left OFF: it does not pay for itself on this data.
  The chosen settings are then combined and checked on the EVEN-numbered tasks, which played no part
  in choosing, and on all 50.
"""

import argparse
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import agent_loop
import config
import database
import eval_runner
from budget import cost_of

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
DOCS_DIR = ROOT / "docs"

CONTROL_STOPS = ("step_limit", "budget", "repeat")
STEP_LIMITS = (5, 10, 15)
BUDGET_MULTIPLES = (1.5, 2, 3, 5)  # times the baseline average cost (1.5 is an addition of ours)
REPEAT_LIMITS = (2, 3, 4, 5)       # (not in the project document; step 1 showed it is the control that matters)
MAX_PASSING_STOPPED = 0.05         # the decision rule, see the top of this file
MIN_COST_SAVED = 0.05


class ReplayError(Exception):
    """The recorded run could not be replayed faithfully."""


# ---------- replaying one recorded run ----------

def _raw_arguments(arguments):
    """The recorded arguments as the text a model would have sent."""
    if set(arguments) == {"_unparseable"}:
        return arguments["_unparseable"]
    return json.dumps(arguments)


class ReplayClient:
    """Looks like the model API but answers with what the baseline's model said, in order."""

    def __init__(self, events):
        self.script = [e for e in events if e["type"] == "model"]
        self.used = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        if self.used >= len(self.script):
            raise ReplayError("the agent asked the model for more than the recording holds")
        event = self.script[self.used]
        self.used += 1
        calls = [
            SimpleNamespace(id=f"r{self.used}_{i}", type="function",
                            function=SimpleNamespace(name=r["name"], arguments=_raw_arguments(r["arguments"])))
            for i, r in enumerate(event["tool_requests"])
        ] or None
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=event["text"], tool_calls=calls))],
            usage=SimpleNamespace(prompt_tokens=event["input_tokens"], completion_tokens=event["output_tokens"]),
        )


def replay(task, events, max_steps=25, budget=None, repeat_limit=None):
    """Run the real agent loop on one recorded run, with the given controls. Returns (result, judgement)."""
    database.init_db()  # every recorded run started from fresh data, so every replay does too
    result = agent_loop.run_agent(task["input"], client=ReplayClient(events), model="replay",
                                  max_steps=max_steps, budget=budget, repeat_limit=repeat_limit)
    return result, eval_runner.judge(task, result)


def check_replay_matches_baseline(tasks, rows, traces):
    """With no controls, every replay must equal the recorded baseline. Returns a list of differences."""
    problems = []
    for task in tasks:
        row = rows[task["id"]]
        result, (passed, _) = replay(task, traces[task["id"]])
        want = (row["steps"], row["success"], row["tools_called"])
        got = (result["steps"], passed, [name for name, _ in result["tool_calls"]])
        cost = cost_of(result["input_tokens"], result["output_tokens"])
        if got != want or abs(cost - row["cost"]) > 1e-12:
            problems.append(f"{task['id']}: recorded {want} / ${row['cost']:.6f}, replay {got} / ${cost:.6f}")
    return problems


# ---------- measuring one setting ----------

def measure(setting, tasks, rows, traces):
    """Replay every task under one setting and total up what happened."""
    out = {"setting": setting, "tasks": len(tasks), "passing": 0, "stuck": 0,
           "stopped": 0, "stopped_stuck": 0, "stopped_passing": 0, "stopped_unstuck": 0,
           "stuck_not_caught": 0, "cost_before": 0.0, "cost_after": 0.0,
           "steps_before": 0, "steps_after": 0, "passed_after": 0, "stopped_ids": []}
    for task in tasks:
        row = rows[task["id"]]
        result, (passed, _) = replay(task, traces[task["id"]], **setting)
        stopped = result["stop_reason"] in CONTROL_STOPS
        out["passing"] += bool(row["success"])
        out["stuck"] += bool(row["looped"])
        out["stopped"] += stopped
        out["stopped_stuck"] += stopped and bool(row["looped"])
        out["stopped_passing"] += stopped and bool(row["success"])
        out["stopped_unstuck"] += stopped and not row["looped"]
        out["stuck_not_caught"] += bool(row["looped"]) and not stopped
        out["cost_before"] += row["cost"]
        out["cost_after"] += cost_of(result["input_tokens"], result["output_tokens"])
        out["steps_before"] += row["steps"]
        out["steps_after"] += result["steps"]
        out["passed_after"] += passed
        if stopped:
            out["stopped_ids"].append(task["id"])
    out["cost_saved"] = 1 - out["cost_after"] / out["cost_before"] if out["cost_before"] else 0.0
    out["steps_saved"] = out["steps_before"] - out["steps_after"]
    return out


def single_settings(avg_cost):
    """Every setting that turns on ONE control. (name of the control, label, replay arguments)"""
    items = [("step limit", f"{n} steps", {"max_steps": n}) for n in STEP_LIMITS]
    items += [("cost budget", f"{m}x average (${m * avg_cost:.6f})", {"budget": m * avg_cost})
              for m in BUDGET_MULTIPLES]
    items += [("repeat limit", f"stop at call {n}", {"repeat_limit": n}) for n in REPEAT_LIMITS]
    return items


# ---------- the decision rule ----------

def qualifies(m):
    """Rule 1: stops few passing tasks, and saves enough cost."""
    return (m["stopped_passing"] <= int(MAX_PASSING_STOPPED * m["passing"])
            and m["cost_saved"] >= MIN_COST_SAVED)


def choose(candidates):
    """Rules 2 and 3. `candidates` is a list of measurements for ONE control, loosest setting first.

    Returns the winning measurement, or None when no setting qualifies (the control stays off).
    """
    good = [m for m in candidates if qualifies(m)]
    if not good:
        return None
    best = max(m["cost_saved"] for m in good)
    return next(m for m in good if m["cost_saved"] == best)  # first = loosest, so a tie goes to it


def split_halves(tasks):
    """Odd-numbered tasks choose the setting; even-numbered tasks check it."""
    odd = [t for t in tasks if int(t["id"][1:]) % 2 == 1]
    even = [t for t in tasks if int(t["id"][1:]) % 2 == 0]
    return odd, even


def run_tuning(tasks, rows, traces):
    """The whole sweep. Returns everything the report needs."""
    problems = check_replay_matches_baseline(tasks, rows, traces)
    if problems:
        raise ReplayError("the replay does not reproduce the baseline:\n  " + "\n  ".join(problems))

    avg_cost = sum(r["cost"] for r in rows.values()) / len(rows)
    odd, even = split_halves(tasks)
    sweep, chosen = {}, {}
    for control, label, args in single_settings(avg_cost):
        entry = {"label": label, "args": args,
                 "all": measure(args, tasks, rows, traces),
                 "selection": measure(args, odd, rows, traces)}
        sweep.setdefault(control, []).append(entry)
    for control, entries in sweep.items():
        # the loosest setting is the one that stops the fewest tasks, so look at it first for ties
        ordered = sorted(entries, key=lambda e: (e["selection"]["stopped"], e["label"]))
        winner = choose([e["selection"] for e in ordered])
        chosen[control] = next(e for e in ordered if e["selection"] is winner) if winner else None

    combined = {}
    for control, entry in chosen.items():
        if entry:
            combined.update(entry["args"])
    return {
        "avg_cost": avg_cost,
        "sweep": sweep,
        "chosen": {c: (e["label"] if e else None) for c, e in chosen.items()},
        "combined_setting": combined,
        "combined": {
            "selection_half": measure(combined, odd, rows, traces),
            "held_out_half": measure(combined, even, rows, traces),
            "all": measure(combined, tasks, rows, traces),
        },
        "step1_setting": {
            "setting": {"max_steps": 10, "budget": 0.001354, "repeat_limit": 3},
            "all": measure({"max_steps": 10, "budget": 0.001354, "repeat_limit": 3}, tasks, rows, traces),
        },
    }


# ---------- the report ----------

def pct(x):
    return f"{x:.0%}"


def table_row(label, m, mark=""):
    return (f"| {label}{mark} | {m['stopped']} | {m['stopped_stuck']} of {m['stuck']} | "
            f"{m['stopped_passing']} of {m['passing']} | {m['stopped_unstuck']} | "
            f"{pct(m['cost_saved'])} | {m['steps_saved']} |")


HEADER = ("| Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Not-stuck tasks stopped | "
          "Cost saved | Steps saved |\n|---|---|---|---|---|---|---|")


def render_markdown(report, baseline_name, code_version=None):
    lines = [
        "# Tuning the thresholds",
        "",
        f"Replayed the recorded baseline `{baseline_name}` through the real agent loop"
        + (f" (code version `{code_version}`)" if code_version else "")
        + ". Nothing was run live for these tables, so every number here is an **estimate**: "
        "a control cuts a recorded run off, and we assume nothing else would have changed.",
        "",
        "First check: a replay with **no controls reproduces all 50 recorded baseline runs exactly** "
        "(steps, cost, tools called, pass or fail). Without that, nothing below would be trusted.",
        "",
        "## The decision rule (written before looking at any numbers)",
        "",
        "For each control separately, using only the **odd-numbered tasks**:",
        "1. A setting qualifies if it stops at most 5% (rounded down) of the tasks that passed in the baseline, "
        "and saves at least 5% of the cost.",
        "2. Of the qualifying settings, pick the one that saves the most cost (a tie goes to the looser one).",
        "3. If none qualifies, that control stays off: it does not pay for itself on this data.",
        "",
        "The chosen settings are then combined and checked on the **even-numbered tasks**, which played no part in choosing.",
        "",
        f"Budgets are multiples of the baseline average cost, ${report['avg_cost']:.6f} per task. "
        "The 1.5x budget and the repeat-limit sweep are our additions to the project document's list.",
        "",
        "## Every setting, on all 50 tasks",
        "",
        "\"Passing\" means the task passed the judge in the baseline. A stopped task always fails the judge, "
        "so a passing task that gets stopped is a lost pass. \"Not-stuck\" tasks never repeated a call 3 times.",
    ]
    for control, entries in report["sweep"].items():
        lines += ["", f"### {control.capitalize()}", "", HEADER]
        for e in entries:
            mark = " **(chosen)**" if report["chosen"][control] == e["label"] else ""
            lines.append(table_row(e["label"], e["all"], mark))
    lines += ["", "## What was chosen, and why", "", "| Control | Chosen setting |", "|---|---|"]
    for control, label in report["chosen"].items():
        lines.append(f"| {control} | {label or 'OFF (no setting met the rule)'} |")
    c = report["combined"]
    lines += [
        "",
        "Chosen settings combined, replayed:",
        "",
        HEADER,
        table_row("Selection half (odd tasks)", c["selection_half"]),
        table_row("Held-out half (even tasks)", c["held_out_half"]),
        table_row("All 50 tasks", c["all"]),
    ]
    s = report["step1_setting"]["all"]
    lines += [
        "",
        "For comparison, the first guess from Phase 5 step 1 (step limit 10, repeat limit 3, budget $0.001354), replayed:",
        "",
        HEADER,
        table_row("Step 1 setting", s),
        "",
        "## How to read this honestly",
        "",
        "- **These are estimates, not measurements.** A replay is exact about when a control would stop a recorded run, "
        "but it cannot say what a model would do on a new run.",
        "- **The settings were chosen on these same 50 tasks.** The odd/even split makes that less flattering, but it is "
        "still a small test and not new data.",
        "- **One weak model and one failure type.** Another model or failure could want different settings.",
        "- **Loops here are short.** The longest baseline run was 8 steps and the most repeats of one call was 7, "
        "so a limit above those changes nothing.",
        "",
    ]
    return "\n".join(lines)


# ---------- loading the recorded run ----------

def load_baseline(run):
    folder = RESULTS_DIR / run
    results_file = folder / "results.jsonl"
    if not results_file.exists():
        raise SystemExit(f"No results found at {results_file}")
    rows = {}
    for line in results_file.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["id"]] = row
    traces = {}
    for path in sorted((folder / "traces").glob("*.json")):
        record = json.loads(path.read_text())
        traces[record["meta"]["task_id"]] = record["events"]
    return rows, traces


def main(argv=None):
    parser = argparse.ArgumentParser(description="Tune the control thresholds by replaying the baseline.")
    parser.add_argument("--baseline", required=True, help="run name of the no-controls baseline (folder in results/)")
    parser.add_argument("--out", default=str(DOCS_DIR), help="where to write tuning.json and tuning.md")
    args = parser.parse_args(argv)

    tasks = eval_runner.load_tasks()
    rows, traces = load_baseline(args.baseline)
    missing = [t["id"] for t in tasks if t["id"] not in rows or t["id"] not in traces]
    if missing:
        raise SystemExit(f"The baseline is missing results or traces for: {', '.join(missing)}")
    modes = {r.get("search_mode") for r in rows.values()}
    if len(modes) != 1:
        raise SystemExit(f"The baseline mixes search modes: {sorted(map(str, modes))}")

    previous_mode, previous_path = os.environ.get("SEARCH_MODE"), database.DB_PATH
    os.environ["SEARCH_MODE"] = modes.pop()  # tools must behave as they did in the recording
    config.search_mode()
    with tempfile.TemporaryDirectory() as folder:
        database.DB_PATH = Path(folder) / "replay.db"  # a private copy: support.db is never touched
        database.init_db()
        try:
            report = run_tuning(tasks, rows, traces)
        except ReplayError as exc:
            raise SystemExit(f"Cannot tune: {exc}")
        finally:
            database.DB_PATH = previous_path
            if previous_mode is None:
                os.environ.pop("SEARCH_MODE", None)
            else:
                os.environ["SEARCH_MODE"] = previous_mode

    import subprocess
    version = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "tuning.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / "tuning.md").write_text(render_markdown(report, args.baseline, version or None))
    print(f"Wrote {out / 'tuning.json'} and {out / 'tuning.md'}")
    return report


if __name__ == "__main__":
    main()
