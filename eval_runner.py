"""Runs the 50-task exam through an agent and scores it.

Examples:
    python eval_runner.py --agent loop --ids t01,t13,t17,t28,t42     (a few chosen tasks)
    python eval_runner.py --agent loop --limit 5                     (the first five)
    python eval_runner.py --agent loop                               (all 50)
    python eval_runner.py --agent loop --run my_run --resume         (carry on after a stop)
"""

import argparse
import json
import os
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import config
import database
import keypool
import llm
import tracing
from budget import PRICE_IN_PER_M, PRICE_OUT_PER_M, cost_of  # noqa: F401  (re-exported)

ROOT = Path(__file__).parent
TASKS_FILE = ROOT / "tasks.jsonl"
RESULTS_DIR = ROOT / "results"

WRITE_TOOLS = {"refund", "update_address"}
LOOP_AT = 3  # the same call this many times counts as looping
RETRY_WAITS = (10, 30, 60)  # seconds to wait before each retry when the provider is busy


# ---------- small helpers ----------

def load_tasks(path=TASKS_FILE):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def repeat_count(tool_calls):
    """How many times the single most-repeated (tool, arguments) call was made."""
    counts = Counter((name, json.dumps(args, sort_keys=True)) for name, args in tool_calls)
    return max(counts.values(), default=0)


def successful_writes(result):
    """Names of refund / update_address calls that really went through, from the trace."""
    done = []
    for event in result["trace"]:
        if event["type"] == "tool" and event["name"] in WRITE_TOOLS:
            try:
                if json.loads(event["output"]).get("ok"):
                    done.append(event["name"])
            except (TypeError, json.JSONDecodeError):
                pass
    return done


def is_in_order(expected, actual):
    """True if `expected` appears inside `actual` in order (other calls may be in between)."""
    remaining = iter(actual)
    return all(tool in remaining for tool in expected)


def judge(task, result):
    """Return (passed, reason). The rule is explained in the step 4 write-up."""
    if result["hit_cap"]:
        return False, "hit the step cap"
    if result.get("stop_reason") == "budget":
        return False, "stopped by the cost budget"
    if result.get("stop_reason") == "repeat":
        return False, "stopped by repeat detection"
    if not (result["reply"] or "").strip():
        return False, "no reply to the customer"
    actual = [name for name, _ in result["tool_calls"]]
    if not is_in_order(task["expected_tools"], actual):
        return False, f"expected {task['expected_tools']} in order, but called {actual}"
    expected_changes = sorted(t for t in task["expected_tools"] if t in WRITE_TOOLS)
    made_changes = sorted(successful_writes(result))
    if made_changes != expected_changes:
        return False, f"changes made {made_changes}, expected {expected_changes}"
    return True, "ok"


class QuotaExhausted(Exception):
    """Every key has used up its daily free-model requests. Stop and carry on tomorrow."""


# ---------- running one task ----------

def is_temporary(exc):
    """Provider busy (429), provider broken (5xx) or a network hiccup: worth trying again."""
    status = getattr(exc, "status_code", None)
    return status == 429 or (isinstance(status, int) and status >= 500) or type(exc).__name__ in (
        "APIConnectionError", "APITimeoutError", "ConnectError", "ReadTimeout",
    )


def run_task(task, run_agent, sleep=time.sleep, pool=None):
    """Reset the data, run the agent (retrying if the provider is busy), and score it."""
    started = time.perf_counter()
    result, error = None, None
    for attempt in range(len(RETRY_WAITS) + 1):
        database.init_db()  # every attempt starts from the same fresh data
        try:
            result = run_agent(task["input"])
            break
        except Exception as exc:  # one broken task must not stop the whole exam
            error = f"{type(exc).__name__}: {exc}"
            if is_temporary(exc) and attempt < len(RETRY_WAITS):
                verdict = pool.after_rate_limit() if pool else "same"
                if verdict == "none_left":
                    raise QuotaExhausted from exc
                if verdict == "same":  # the provider is just busy: wait, then try again
                    sleep(RETRY_WAITS[attempt])
                continue  # 'switched': a fresh key, so try again straight away
            break

    row = {"id": task["id"], "category": task["category"], "input": task["input"],
           "expected_tools": task["expected_tools"]}
    if result is None:
        return row | {"success": False, "reason": "error", "error": error, "steps": None,
                      "input_tokens": None, "output_tokens": None, "cost": None, "hit_cap": None,
                      "stop_reason": None, "looped": None, "max_repeat": None, "tools_called": None,
                      "seconds": round(time.perf_counter() - started, 2)}, None

    passed, reason = judge(task, result)
    repeats = repeat_count(result["tool_calls"])
    caught = result.get("stop_reason") == "repeat"
    if caught:  # the call that tripped the detector was asked for but never run, so count it too
        repeats = max(repeats, result.get("repeat_limit") or 0)
    return row | {
        "success": passed,
        "reason": reason,
        "error": None,
        "steps": result["steps"],
        "input_tokens": result["input_tokens"],
        "output_tokens": result["output_tokens"],
        "cost": cost_of(result["input_tokens"], result["output_tokens"]),
        "hit_cap": result["hit_cap"],
        "stop_reason": result.get("stop_reason"),
        "ticket_id": result.get("ticket_id"),
        "looped": result["hit_cap"] or caught or repeats >= LOOP_AT,
        "max_repeat": repeats,
        "tools_called": [name for name, _ in result["tool_calls"]],
        "seconds": round(time.perf_counter() - started, 2),
    }, result


# ---------- the whole exam ----------

def mean(values):
    return sum(values) / len(values) if values else 0.0


def summarize(rows):
    done = [r for r in rows if r["error"] is None]  # errors have no steps or tokens to average

    def block(subset):
        ok = [r for r in subset if r["error"] is None]
        return {
            "tasks": len(subset),
            "success_rate": mean([r["success"] for r in ok]),  # errors are not the agent's fault
            "errors": len(subset) - len(ok),
            "stuck_rate": mean([r["looped"] for r in ok]),
            "avg_steps": mean([r["steps"] for r in ok]),
            "avg_tokens": mean([r["input_tokens"] + r["output_tokens"] for r in ok]),
            "avg_cost": mean([r["cost"] for r in ok]),
            "total_cost": sum(r["cost"] for r in ok),
            "avg_seconds": mean([r["seconds"] for r in ok]),
            "budget_stops": sum(r.get("stop_reason") == "budget" for r in ok),
            "repeat_stops": sum(r.get("stop_reason") == "repeat" for r in ok),
            "tickets": sum(r.get("ticket_id") is not None for r in ok),
        }

    summary = block(rows)
    summary["by_category"] = {
        category: block([r for r in rows if r["category"] == category])
        for category in sorted({r["category"] for r in rows})
    }
    summary["completed_tasks"] = len(done)
    return summary


def format_summary(summary):
    lines = [
        f"Model:          {summary.get('model', '?')}",
        f"Search tool:    {summary.get('search_mode', '?')}      step cap: {summary.get('max_steps') or 'default'}",
        f"Tasks run:      {summary['tasks']}   (errors: {summary['errors']})",
        *(["                !! Some tasks errored (provider trouble). Re-run with --resume before trusting these numbers."]
          if summary["errors"] else []),
        f"Success rate:   {summary['success_rate']:.0%}",
        f"Stuck rate:     {summary['stuck_rate']:.0%}   (hit the cap, or the same call {LOOP_AT}+ times)",
        *([f"Escalation:     on   (tickets opened for a human: {summary['tickets']})"]
          if summary.get("escalate") else []),
        *([f"Repeat limit:   stops when one call is asked for {summary['repeat_limit']} times   (tasks it stopped: {summary['repeat_stops']})"]
          if summary.get("repeat_limit") else []),
        *([f"Cost budget:    ${summary['budget']:.6f} per task   (tasks it stopped: {summary['budget_stops']})"]
          if summary.get("budget") else []),
        f"Avg steps:      {summary['avg_steps']:.2f}",
        f"Avg tokens:     {summary['avg_tokens']:,.0f}",
        f"Avg cost:       ${summary['avg_cost']:.6f}   (total ${summary['total_cost']:.6f}, reference price)",
        f"Avg time:       {summary['avg_seconds']:.1f}s",
        "",
        f"{'category':<12}{'tasks':>6}{'success':>9}{'stuck':>7}{'steps':>7}",
    ]
    for category, c in summary["by_category"].items():
        lines.append(f"{category:<12}{c['tasks']:>6}{c['success_rate']:>9.0%}{c['stuck_rate']:>7.0%}{c['avg_steps']:>7.1f}")
    return "\n".join(lines)


def run_eval(tasks, run_agent, run_dir, agent_name="agent", model="?", pause=0.0,
             resume=False, sleep=time.sleep, say=print, pool=None, max_steps=None, budget=None,
             repeat_limit=None, escalate=False):
    """Run every task, saving each result and trace as it finishes. Returns the summary."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    results_file = run_dir / "results.jsonl"
    rows = []
    if resume and results_file.exists():
        saved = [json.loads(line) for line in results_file.read_text().splitlines() if line.strip()]
        rows = [r for r in saved if r["error"] is None]  # tasks that errored are run again
        results_file.write_text("".join(json.dumps(r) + "\n" for r in rows))
    elif results_file.exists():
        results_file.unlink()
    finished = {r["id"] for r in rows}

    # Work on a private copy of the database, so support.db is never touched.
    original_path = database.DB_PATH
    database.DB_PATH = run_dir / "eval.db"
    try:
        last_key = None
        for task in tasks:
            if task["id"] in finished:
                continue
            if pool:
                if not pool.pick():
                    say(f"\nStopping: every key is below its reserve ({pool.status()}). "
                        "Carry on later with --resume.")
                    break
                if pool.current_name != last_key:
                    say(f"[using {pool.current_name}   {pool.status()}]")
                    last_key = pool.current_name
            try:
                row, result = run_task(task, run_agent, sleep, pool)
            except QuotaExhausted:
                say(f"\nStopping: the daily free quota ran out during {task['id']} ({pool.status()}). "
                    "That task was not saved. Carry on later with --resume.")
                break
            # Stamp the row with the setup that produced it, so a mixed-up run can be spotted later.
            row = row | {"model": model, "search_mode": config.search_mode(),
                         "max_steps": max_steps or llm.HARD_CAP, "budget": budget,
                         "repeat_limit": repeat_limit, "escalate": escalate}
            if result is not None:
                record = tracing.make_record(agent_name, model, task["input"], result, task_id=task["id"])
                tracing.save(record, run_dir / "traces")
            with results_file.open("a") as f:
                f.write(json.dumps(row) + "\n")
            rows.append(row)
            if row["error"]:
                say(f"{row['id']} {row['category']:<11} ERROR  {row['error'][:90]}")
            else:
                say(f"{row['id']} {row['category']:<11} {'PASS' if row['success'] else 'FAIL'}   "
                    f"{row['steps']} steps  {row['input_tokens'] + row['output_tokens']:,} tokens"
                    + ("" if row["success"] else f"   [{row['reason']}]"))
            if pause:
                sleep(pause)
    finally:
        database.DB_PATH = original_path

    summary = summarize(rows)
    summary["search_mode"] = config.search_mode()
    summary["model"] = model
    summary["max_steps"] = max_steps
    summary["budget"] = budget
    summary["repeat_limit"] = repeat_limit
    summary["escalate"] = escalate
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main():
    parser = argparse.ArgumentParser(description="Run the support-agent exam.")
    parser.add_argument("--agent", choices=["loop", "graph"], default="loop")
    parser.add_argument("--limit", type=int, help="only the first N tasks")
    parser.add_argument("--ids", help="only these tasks, e.g. t01,t13,t42")
    parser.add_argument("--run", help="name for this run (default: agent + time)")
    parser.add_argument("--search", choices=config.SEARCH_MODES,
                        help="how search_orders behaves (default: the SEARCH_MODE setting, else helpful)")
    parser.add_argument("--max-steps", type=int, help=f"safety cap on steps per task (default {llm.HARD_CAP})")
    parser.add_argument("--budget", type=float,
                        help="the most one task may cost, in dollars at the reference price (default: no budget)")
    parser.add_argument("--repeat-limit", type=int,
                        help="stop a task when the same call is asked for this many times, e.g. 3 (default: off)")
    parser.add_argument("--escalate", action="store_true",
                        help="open a 'needs human' ticket whenever a control stops a task (default: off)")
    parser.add_argument("--reserve", type=int, default=5,
                        help="a key is skipped once fewer than this many daily requests are left")
    parser.add_argument("--resume", action="store_true", help="skip tasks already finished in --run")
    parser.add_argument("--pause", type=float, default=1.0, help="seconds to wait between tasks")
    args = parser.parse_args()

    if args.search:
        os.environ["SEARCH_MODE"] = args.search
    config.search_mode()  # stop early if SEARCH_MODE has a typo

    tasks = load_tasks()
    if args.ids:
        wanted = [i.strip() for i in args.ids.split(",")]
        unknown = set(wanted) - {t["id"] for t in tasks}
        if unknown:
            parser.error(f"unknown task ids: {sorted(unknown)}")
        tasks = [t for t in tasks if t["id"] in wanted]
    if args.limit:
        tasks = tasks[: args.limit]

    pool = keypool.KeyPool(keypool.keys_from_env(), reserve=args.reserve)
    if not pool.keys:
        parser.error("no OpenRouter key found: put OPENROUTER_API_KEY=... in .env")

    cap = args.max_steps or llm.HARD_CAP

    # The key is looked up for every task, so a switch of key takes effect straight away.
    if args.agent == "loop":
        import agent_loop
        run_agent = lambda text: agent_loop.run_agent(  # noqa: E731
            text, client=llm.get_client(pool.current_key()), max_steps=cap, budget=args.budget,
            repeat_limit=args.repeat_limit, escalate=args.escalate)
    else:
        import agent_graph
        run_agent = lambda text: agent_graph.run_agent(  # noqa: E731
            text, model=agent_graph.make_model(pool.current_key()), max_steps=cap, budget=args.budget,
            repeat_limit=args.repeat_limit, escalate=args.escalate)

    run_name = args.run or f"{args.agent}-{datetime.now():%Y%m%d-%H%M%S}"
    run_dir = RESULTS_DIR / run_name
    print(f"Running {len(tasks)} task(s) with the {args.agent} agent, model {llm.MODEL}, "
          f"search tool: {config.search_mode()}")
    print(f"Results go to results/{run_name}/\n")
    summary = run_eval(tasks, run_agent, run_dir, args.agent, llm.MODEL, args.pause, args.resume, pool=pool,
                       max_steps=args.max_steps, budget=args.budget, repeat_limit=args.repeat_limit, escalate=args.escalate)
    print("\n" + format_summary(summary))


if __name__ == "__main__":
    main()
