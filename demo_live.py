"""Watch the exam work, one task at a time, and see exactly how each task is scored.

    python demo_live.py --fake                    no API needed: a scripted model (one normal run
                                                  and one SIMULATED loop, so you can see both)
    python demo_live.py                           real model, tasks t13 (refund) and t42 (misspelled name)
    python demo_live.py --ids t01,t28 --slow      pick tasks, and pause between events so you can read
    python demo_live.py --search unhelpful        the Phase 3 failing search tool
    python demo_live.py --save                    also write everything to demo_notes/ for your notes

Each task: the data is reset, the agent runs (every step is printed as it happens), then the
judge compares what the agent did with what the exam expected.
"""

import argparse
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import agent_loop
import config
import database
import eval_runner
import keypool
import llm
import tickets

NOTES_DIR = Path(__file__).parent / "demo_notes"


# ---------- a scripted model, for --fake ----------

def reply(text=None, calls=(), usage=(500, 40)):
    """Build what the API would return. calls = [(call id, tool name, argument text)]."""
    tool_calls = [
        SimpleNamespace(id=i, type="function", function=SimpleNamespace(name=n, arguments=a))
        for i, n, a in calls
    ] or None
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=tool_calls))],
        usage=SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]),
    )


class ScriptedClient:
    """Looks like the OpenAI client, but answers from a script. No network, no cost."""

    def __init__(self, script):
        self.calls = 0
        self.script = script
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        answer = self.script(self.calls)
        self.calls += 1
        return answer


def refund_script(n):  # a normal run: look up the order, refund it, tell the customer
    return [
        reply(calls=[("a", "get_order", '{"order_id": 4521}')]),
        reply(calls=[("b", "refund", '{"order_id": 4521, "amount": 64.8}')]),
        reply("Done! I have refunded $64.80 for order 4521."),
    ][n]


def looping_script(n):  # a MADE-UP model that never gives up on the same search
    return reply(calls=[(f"s{n}", "search_orders", '{"customer": "Jon Smyth"}')])


FAKE_SCRIPTS = {"t13": ("a normal run", refund_script), "t42": ("a SIMULATED loop (made up)", looping_script)}


# ---------- showing what happens ----------

def short(text, limit=100):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def describe(event):
    """Plain-words lines for one thing the agent just did."""
    if event["type"] == "model":
        lines = [f"Step {event['step']}: the model thought for {event['seconds']}s "
                 f"({event['input_tokens']:,} tokens in, {event['output_tokens']:,} out)"
                 + (f"   cost so far ${event['cost_so_far']:.6f}" if event.get("cost_so_far") is not None else "")]
        lines += [f"    it asks to use the tool  {r['name']}({json.dumps(r['arguments'])})"
                  for r in event["tool_requests"]]
        return lines
    if event["type"] == "tool":
        return [f"    our code ran the tool; it returned  {short(event['output'])}"]
    if event["reason"] == "reply":
        return [f"    the model answers the customer:  {short(event['reply'], 160)}"]
    if event["reason"] == "budget":
        return ["    !! the COST BUDGET stopped the run: the model's next tool calls were NOT carried out",
                f"    the customer is sent this polite message instead:  {short(event['reply'], 160)}"]
    if event["reason"] == "repeat":
        return ["    !! REPEAT DETECTION stopped the run: the model asked for the same call again, and it was NOT run",
                f"    the customer is sent this polite message instead:  {short(event['reply'], 160)}"]
    return ["    !! the STEP LIMIT stopped the run: the model never gave a final answer",
            f"    the customer is sent this polite message instead:  {short(event['reply'], 160)}"]


def run_one(task, client, say, slow, max_steps, budget=None, repeat_limit=None, escalate=False):
    """Reset the data, run the agent while narrating it, then score it. Returns a summary row."""
    say("")
    say("=" * 78)
    say(f"TASK {task['id']}  ({task['category']})")
    say(f"  customer says:   {task['input']}")
    say(f"  exam expects:    these tools in this order -> {task['expected_tools'] or 'none (should just ask the customer)'}")
    say("  [data reset to the 20 fresh orders]")
    database.init_db()

    def watch(event):
        for line in describe(event):
            say(line)
        if event["type"] == "end" and event.get("ticket_id") is not None:
            say(f"    !! a 'needs human' ticket was opened: #{event['ticket_id']}")
        if slow:
            time.sleep(slow)

    try:
        result = agent_loop.run_agent(task["input"], client=client, max_steps=max_steps, on_event=watch,
                                      budget=budget, repeat_limit=repeat_limit, escalate=escalate)
    except Exception as exc:
        busy = eval_runner.is_temporary(exc)
        say(f"  !! the model call failed: {type(exc).__name__}"
            + ("  (the free provider is busy or rate-limited. Wait a minute and run again.)" if busy else f": {exc}"))
        return {"id": task["id"], "verdict": "ERROR", "steps": "-", "tokens": "-", "cost": 0.0}

    passed, why = eval_runner.judge(task, result)
    repeats = eval_runner.repeat_count(result["tool_calls"])
    caught = result.get("stop_reason") == "repeat"
    if caught:  # the call that tripped the detector was asked for but never run
        repeats = max(repeats, result.get("repeat_limit") or 0)
    looped = result["hit_cap"] or caught or repeats >= eval_runner.LOOP_AT
    tokens = result["input_tokens"] + result["output_tokens"]
    cost = eval_runner.cost_of(result["input_tokens"], result["output_tokens"])
    say("  --- scoring ---")
    say(f"  tools actually called:  {[name for name, _ in result['tool_calls']]}")
    say(f"  steps: {result['steps']}   tokens: {tokens:,}   cost: ${cost:.6f} (reference price)")
    say(f"  same call repeated at most {repeats}x   ->   stuck/looping: {'YES' if looped else 'no'}")
    if result.get("ticket_id") is not None:
        ticket = tickets.get_ticket(result["ticket_id"])
        say(f"  ticket #{ticket['id']} for a person: status {ticket['status']}, stopped by {ticket['stop_reason']}, "
            f"holds the customer's message and {len(ticket['trace'])} recorded events")
    say(f"  VERDICT: {'PASS' if passed else 'FAIL'}" + ("" if passed else f"   because: {why}"))
    return {"id": task["id"], "verdict": "PASS" if passed else "FAIL", "steps": result["steps"],
            "tokens": f"{tokens:,}", "cost": cost}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Watch the exam run live.")
    parser.add_argument("--fake", action="store_true", help="scripted model, no API, no cost")
    parser.add_argument("--ids", help="tasks to run, e.g. t13,t42 (default: t13,t42)")
    parser.add_argument("--search", choices=config.SEARCH_MODES, help="how search_orders behaves")
    parser.add_argument("--slow", type=float, nargs="?", const=1.0, default=0.0,
                        help="pause this many seconds after each event (default 1.0 if given)")
    parser.add_argument("--max-steps", type=int, help="safety cap (default 25; the fake demo uses 8)")
    parser.add_argument("--budget", type=float, help="most one task may cost, in dollars (default: none)")
    parser.add_argument("--repeat-limit", type=int, help="stop when the same call is asked for this many times, e.g. 3")
    parser.add_argument("--escalate", action="store_true", help="open a 'needs human' ticket when a control stops a task")
    parser.add_argument("--save", action="store_true", help="also write the output to demo_notes/")
    args = parser.parse_args(argv)

    if args.search:
        os.environ["SEARCH_MODE"] = args.search
    lines = []

    def say(text=""):
        print(text, flush=True)
        lines.append(text)

    wanted = [i.strip() for i in (args.ids or "t13,t42").split(",")]
    tasks = {t["id"]: t for t in eval_runner.load_tasks()}
    unknown = [i for i in wanted if i not in tasks]
    if unknown:
        parser.error(f"unknown task ids: {unknown}")
    if args.fake:
        unscripted = [i for i in wanted if i not in FAKE_SCRIPTS]
        if unscripted:
            parser.error(f"--fake only has scripts for {sorted(FAKE_SCRIPTS)}")

    say(f"LIVE DEMO  {datetime.now():%Y-%m-%d %H:%M}   search tool: {config.search_mode()}"
        + (f"   cost budget: ${args.budget:.6f}" if args.budget else "")
        + (f"   repeat limit: {args.repeat_limit}" if args.repeat_limit else "")
        + ("   escalation: on" if args.escalate else ""))
    pool = None
    if args.fake:
        say("FAKE MODE: a scripted model answers. No API calls. Anything marked SIMULATED is made up,")
        say("so it is for learning what a loop looks like, not evidence about a real model.")
    else:
        pool = keypool.KeyPool(keypool.keys_from_env())
        if not pool.pick():
            parser.error("no usable OpenRouter key (none found, or all are below their daily reserve)")
        say(f"REAL MODEL: {llm.MODEL}   key: {pool.current_name}   ({pool.status()})")

    original = database.DB_PATH
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        database.DB_PATH = Path(folder) / "demo.db"  # a private copy: support.db is never touched
        try:
            for task_id in wanted:
                task = tasks[task_id]
                if args.fake:
                    what, script = FAKE_SCRIPTS[task_id]
                    say(f"\n(fake model for {task_id}: {what})")
                    client, cap = ScriptedClient(script), args.max_steps or 8
                else:
                    client, cap = llm.get_client(pool.current_key()), args.max_steps or llm.HARD_CAP
                rows.append(run_one(task, client, say, args.slow, cap, args.budget, args.repeat_limit, args.escalate))
        finally:
            database.DB_PATH = original

    say("")
    say("=" * 78)
    say(f"{'task':<6}{'verdict':<9}{'steps':>6}{'tokens':>10}{'cost':>12}")
    for r in rows:
        say(f"{r['id']:<6}{r['verdict']:<9}{r['steps']:>6}{r['tokens']:>10}{r['cost']:>12.6f}")

    if args.save:
        NOTES_DIR.mkdir(exist_ok=True)
        path = NOTES_DIR / f"demo-{datetime.now():%Y%m%d-%H%M%S}.txt"
        path.write_text("\n".join(lines) + "\n")
        say(f"\nSaved to {path.relative_to(path.parent.parent)}")
    return rows


if __name__ == "__main__":
    main()
