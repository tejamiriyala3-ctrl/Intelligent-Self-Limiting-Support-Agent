"""The support agent as a plain Python loop. Run: python agent_loop.py "Where is order 4521?" """

import json
import sys
import time

import llm
import tracing
from budget import CostTracker
import tickets
from repeats import RepeatTracker
from tools import run_tool


def parse_arguments(raw):
    """Models send tool arguments as text. Return (dict, None) or (None, error message)."""
    if raw is None or not raw.strip():
        return {}, None
    try:
        args = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"Arguments were not valid JSON ({exc}). Send them again as a JSON object."
    if args is None:
        return {}, None
    if not isinstance(args, dict):
        return None, "Arguments must be a JSON object such as {\"order_id\": 4521}."
    return args, None


def run_agent(user_message, client=None, model=None, max_steps=llm.HARD_CAP, on_event=None, budget=None,
              repeat_limit=None, escalate=False):
    """Let the model use tools until it replies. A step is one call to the model.

    `budget` (dollars, reference price) is the most this task may cost. None means no budget.
    `repeat_limit` stops the task when the same tool call (same arguments) is asked for this many
    times, before that call runs. None means no repeat detection.
    `escalate=True` opens a "needs human" ticket whenever a control stops the task, and tells the
    customer a person will follow up. False (the default) just sends the polite fallback message.
    """
    client = client or llm.get_client()
    model = model or llm.MODEL

    messages = [
        {"role": "system", "content": llm.SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]
    trace = []  # a record of everything that happens, see tracing.py
    tracker = CostTracker(budget)
    repeats = RepeatTracker(repeat_limit)

    def record(event):
        trace.append(event)
        if on_event:  # lets a caller watch the run as it happens (the live demo does this)
            on_event(event)

    result = {
        "reply": None,
        "steps": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "tool_calls": [],  # every (tool name, arguments) the model asked for, in order
        "hit_cap": False,  # True when the step limit stopped the run
        "stop_reason": "reply",  # "reply" (the model answered), "step_limit", "budget" or "repeat"
        "cost": 0.0,  # what the task cost, at the reference price
        "budget": budget,
        "repeat_limit": repeat_limit,
        "ticket_id": None,  # the "needs human" ticket opened when a control stopped the task
        "trace": trace,
    }

    def stop_run(reason):
        """A control stopped the task: tell the customer, and open a ticket if escalation is on."""
        reply = llm.FALLBACK_MESSAGE
        if escalate:
            reply, result["ticket_id"] = tickets.hand_off(user_message, reason, trace)
        result["stop_reason"] = reason
        result["reply"] = reply
        record(tracing.end_event(reason, reply, result["ticket_id"]))
        return result

    for _ in range(max_steps):
        started = time.perf_counter()
        response = client.chat.completions.create(
            model=model, messages=messages, tools=llm.openai_tools(), temperature=0
        )
        took = time.perf_counter() - started
        if not response.choices:
            raise RuntimeError(f"The model returned no answer: {response}")
        message = response.choices[0].message

        result["steps"] += 1
        tokens_in = tokens_out = 0
        if response.usage:
            tokens_in = response.usage.prompt_tokens or 0
            tokens_out = response.usage.completion_tokens or 0
        result["input_tokens"] += tokens_in
        result["output_tokens"] += tokens_out
        result["cost"] = tracker.add(tokens_in, tokens_out)

        # Read the model's tool requests (the arguments arrive as text and may be broken).
        requests = []
        for call in message.tool_calls or []:
            args, problem = parse_arguments(call.function.arguments)
            requests.append((call, args, problem))
        asked = [(call.function.name, args if args is not None else {"_unparseable": call.function.arguments})
                 for call, args, _ in requests]
        record(tracing.model_event(
            result["steps"], tokens_in, tokens_out, took, message.content, asked, cost=result["cost"],
        ))

        if not requests:  # no tool wanted: this is the final reply
            result["reply"] = message.content
            record(tracing.end_event("reply", message.content))
            return result

        if tracker.exceeded:
            # Over budget and the model wants to do more: stop BEFORE running its tool calls,
            # so no further action (a refund, say) is taken. The cost can overshoot the budget
            # by at most this one model call, because we only learn the cost after the call.
            return stop_run("budget")

        if repeats.check(asked):
            # The same call (same tool, same arguments) has now been asked for `repeat_limit` times:
            # a loop. Stop BEFORE running it, so a repeated action (a refund, say) is not done again.
            return stop_run("repeat")

        # Keep the model's request in the history, then answer each call.
        messages.append({
            "role": "assistant",
            "content": message.content or "",
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": call.function.arguments or "{}"},
                }
                for call, _, _ in requests
            ],
        })
        for call, args, problem in requests:
            started = time.perf_counter()
            if problem:
                output = json.dumps({"ok": False, "error": "bad_arguments", "message": problem})
                args = {"_unparseable": call.function.arguments}
            else:
                output = run_tool(call.function.name, args)
            record(tracing.tool_event(
                result["steps"], call.function.name, args, output, time.perf_counter() - started
            ))
            result["tool_calls"].append((call.function.name, args))
            messages.append({"role": "tool", "tool_call_id": call.id, "content": output})

    # The step limit was reached without a final reply: stop politely instead of crashing.
    result["hit_cap"] = True
    return stop_run("step_limit")


if __name__ == "__main__":
    request = " ".join(sys.argv[1:]) or "Where is order 4521?"
    outcome = run_agent(request)
    record = tracing.make_record("loop", llm.MODEL, request, outcome)
    path = tracing.save(record)
    print(tracing.format_trace(record))
    print(f"\nTrace saved to {path.relative_to(path.parent.parent)}")
