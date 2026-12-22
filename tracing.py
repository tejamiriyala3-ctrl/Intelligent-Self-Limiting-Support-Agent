"""Records what an agent does and prints it as a story.

Print a saved trace:  python tracing.py traces/<file>.json
"""

import json
import sys
from datetime import datetime
from pathlib import Path

import config

TRACE_DIR = Path(__file__).parent / "traces"


# ---------- the three kinds of thing an agent does ----------

def model_event(step, input_tokens, output_tokens, seconds, text, requests, cost=None):
    """One call to the model. `requests` = the (tool name, arguments) pairs it asked for.

    `cost` is the running cost of the task so far, after this call (reference price).
    """
    return {
        "type": "model",
        "step": step,
        "seconds": round(seconds, 3),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "text": text or None,  # "no text" is always None, whichever agent recorded it
        "tool_requests": [{"name": name, "arguments": args} for name, args in requests],
        "cost_so_far": cost,
    }


def tool_event(step, name, arguments, output, seconds):
    """One tool being run, with exactly what it returned."""
    return {
        "type": "tool",
        "step": step,
        "seconds": round(seconds, 3),
        "name": name,
        "arguments": arguments,
        "output": output,
    }


def end_event(reason, reply, ticket_id=None):
    """How the run finished: 'reply' (the model answered), or we stopped it: 'step_limit', 'budget' or 'repeat'."""
    event = {"type": "end", "reason": reason, "reply": reply}
    if ticket_id is not None:  # only present when a "needs human" ticket was opened
        event["ticket_id"] = ticket_id
    return event


# ---------- saving ----------

def make_record(agent, model, user_message, result, task_id=None):
    """Bundle one run (who, what was asked, the summary and every event) for saving."""
    summary = {key: value for key, value in result.items() if key != "trace"}
    return {
        "meta": {
            "agent": agent,
            "model": model,
            "search_mode": config.search_mode(),
            "task_id": task_id,
            "input": user_message,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
        },
        "result": summary,
        "events": result["trace"],
    }


def save(record, folder=TRACE_DIR):
    """Write the record as one JSON file and return its path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    label = record["meta"]["task_id"] or record["meta"]["agent"]
    path = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}_{label}.json"
    path.write_text(json.dumps(record, indent=2))
    return path


# ---------- reading ----------

def _short(text, limit=110):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def format_trace(record):
    """Turn a saved record into plain, readable lines."""
    meta, result = record["meta"], record["result"]
    lines = [
        f"Customer: {meta['input']}",
        f"Agent: {meta['agent']}   Model: {meta['model']}   Task: {meta['task_id'] or '-'}",
        "",
    ]
    for event in record["events"]:
        if event["type"] == "model":
            lines.append(
                f"Step {event['step']}  model  {event['input_tokens']:,} in / "
                f"{event['output_tokens']:,} out tokens  ({event['seconds']}s)"
                + (f"  cost so far ${event['cost_so_far']:.6f}" if event.get("cost_so_far") is not None else "")
            )
            for request in event["tool_requests"]:
                lines.append(f"    asked for: {request['name']}({json.dumps(request['arguments'])})")
        elif event["type"] == "tool":
            lines.append(f"    {event['name']} returned: {_short(event['output'])}")
        else:
            if event["reason"] == "reply":
                lines.append(f"    reply: {_short(event['reply'], 200)}")
            else:
                what = {
                    "budget": "cost budget, before running the model's next tool calls",
                    "repeat": "repeat detector (the same call asked for again), before running that call",
                }.get(event["reason"], "step limit")
                lines.append(f"    STOPPED by the {what}, before the model gave a final answer")
                if event.get("ticket_id") is not None:
                    lines.append(f"    handed to a human: ticket #{event['ticket_id']} (status open)")
                if event["reply"]:
                    lines.append(f"    customer was told: {_short(event['reply'], 200)}")
    lines += [
        "",
        f"{result['steps']} steps, {result['input_tokens']:,} in / {result['output_tokens']:,} out tokens, "
        f"{'HIT THE CAP' if result['hit_cap'] else 'finished normally'}",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python tracing.py traces/<file>.json")
    print(format_trace(json.loads(Path(sys.argv[1]).read_text())))
