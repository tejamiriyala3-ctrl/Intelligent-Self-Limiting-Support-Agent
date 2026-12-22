"""The same support agent, built as a LangGraph graph. Run: python agent_graph.py "Where is order 4521?" """

import json
import sys
import time

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, MessagesState, StateGraph

import llm
import tracing
from budget import CostTracker
import tickets
from repeats import RepeatTracker
from tools import run_tool


def make_model(key=None):
    """The real model, told about our tools."""
    from langchain_openai import ChatOpenAI

    chat = ChatOpenAI(model=llm.MODEL, base_url=llm.BASE_URL, api_key=key or llm.api_key(), temperature=0)
    return chat.bind_tools(llm.openai_tools())


def build_graph(model, trace, tracker, repeats=None, stop=None):
    """Two boxes, 'model' and 'tools', with arrows between them.

    `model` needs .invoke(messages). Both boxes add what they do to the `trace` list, and the
    model box adds each call's cost to `tracker`. `repeats` is a RepeatTracker. When a control
    stops the run before the tools, its name ("budget" or "repeat") is written into `stop["reason"]`.
    """

    def call_model(state: MessagesState):
        started = time.perf_counter()
        reply = model.invoke([SystemMessage(llm.SYSTEM_PROMPT)] + state["messages"])
        took = time.perf_counter() - started
        usage = reply.usage_metadata or {}
        requests = [(call["name"], call["args"]) for call in reply.tool_calls]
        requests += [(bad["name"], {"_unparseable": bad["args"]}) for bad in reply.invalid_tool_calls]
        step = sum(1 for event in trace if event["type"] == "model") + 1
        tokens_in, tokens_out = usage.get("input_tokens") or 0, usage.get("output_tokens") or 0
        cost = tracker.add(tokens_in, tokens_out)
        trace.append(tracing.model_event(step, tokens_in, tokens_out, took, reply.content, requests, cost=cost))
        return {"messages": [reply]}

    def call_tools(state: MessagesState):
        last = state["messages"][-1]
        step = sum(1 for event in trace if event["type"] == "model")
        answers = []
        for call in last.tool_calls:
            started = time.perf_counter()
            output = run_tool(call["name"], call["args"])
            trace.append(tracing.tool_event(
                step, call["name"], call["args"], output, time.perf_counter() - started
            ))
            answers.append(ToolMessage(content=output, tool_call_id=call["id"]))
        for bad in last.invalid_tool_calls:  # the model sent arguments that were not valid JSON
            output = json.dumps({
                "ok": False,
                "error": "bad_arguments",
                "message": "Arguments were not valid JSON. Send them again as a JSON object.",
            })
            trace.append(tracing.tool_event(step, bad["name"], {"_unparseable": bad["args"]}, output, 0.0))
            answers.append(ToolMessage(content=output, tool_call_id=bad.get("id") or "unknown"))
        return {"messages": answers}

    def next_box(state: MessagesState):
        last = state["messages"][-1]
        if not (last.tool_calls or last.invalid_tool_calls):
            return END  # a final reply: done, even if it crossed the budget
        # Over budget, or the same call asked for again and again, and the model wants to do
        # more: stop BEFORE running its tool calls.
        if tracker.exceeded:
            if stop is not None:
                stop["reason"] = "budget"
            return END
        asked = [(call["name"], call["args"]) for call in last.tool_calls]
        asked += [(bad["name"], {"_unparseable": bad["args"]}) for bad in last.invalid_tool_calls]
        if repeats is not None and repeats.check(asked):
            if stop is not None:
                stop["reason"] = "repeat"
            return END
        return "tools"

    graph = StateGraph(MessagesState)
    graph.add_node("model", call_model)
    graph.add_node("tools", call_tools)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", next_box, ["tools", END])
    graph.add_edge("tools", "model")
    return graph.compile()


def run_agent(user_message, model=None, max_steps=llm.HARD_CAP, budget=None, repeat_limit=None, escalate=False):
    """Same inputs and the same result shape as agent_loop.run_agent."""
    trace = []
    tracker = CostTracker(budget)
    stop = {}  # filled in by the graph when the budget or repeat detection ends the run
    graph = build_graph(model or make_model(), trace, tracker, RepeatTracker(repeat_limit), stop)

    # LangGraph counts every box that runs (model AND tools), so we double our step count.
    config = {"recursion_limit": 2 * max_steps}
    state = {"messages": [HumanMessage(user_message)]}
    hit_cap = False
    try:
        for state in graph.stream(state, config, stream_mode="values"):
            pass  # keep the latest state, so a cut-off run still has its history
    except GraphRecursionError:
        hit_cap = True

    last = state["messages"][-1]
    stopped_by = stop.get("reason")  # "budget", "repeat" or None
    result = {
        "reply": None,
        "steps": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "tool_calls": [],
        "hit_cap": hit_cap,
        "stop_reason": "step_limit" if hit_cap else stopped_by or "reply",
        "cost": tracker.total,
        "budget": budget,
        "repeat_limit": repeat_limit,
        "ticket_id": None,
        "trace": trace,
    }
    for message in state["messages"]:
        if not isinstance(message, AIMessage):
            continue
        result["steps"] += 1
        usage = message.usage_metadata or {}
        result["input_tokens"] += usage.get("input_tokens") or 0
        result["output_tokens"] += usage.get("output_tokens") or 0
        if stopped_by and message is last:
            continue  # a control stopped the run before these requests were carried out
        result["tool_calls"] += [(call["name"], call["args"]) for call in message.tool_calls]
        result["tool_calls"] += [
            (bad["name"], {"_unparseable": bad["args"]}) for bad in message.invalid_tool_calls
        ]
    if hit_cap or stopped_by:  # we stopped the run: reply politely instead of crashing
        result["reply"] = llm.FALLBACK_MESSAGE
        if escalate:  # ...and leave a ticket so a person can pick the task up
            result["reply"], result["ticket_id"] = tickets.hand_off(
                user_message, result["stop_reason"], trace)
    elif isinstance(last, AIMessage):
        result["reply"] = last.content
    trace.append(tracing.end_event(result["stop_reason"], result["reply"], result["ticket_id"]))
    return result


if __name__ == "__main__":
    request = " ".join(sys.argv[1:]) or "Where is order 4521?"
    outcome = run_agent(request)
    record = tracing.make_record("graph", llm.MODEL, request, outcome)
    path = tracing.save(record)
    print(tracing.format_trace(record))
    print(f"\nTrace saved to {path.relative_to(path.parent.parent)}")
