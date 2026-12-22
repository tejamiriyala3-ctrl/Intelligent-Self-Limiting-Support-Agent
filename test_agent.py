"""Tests both agents with a FAKE model, so nothing is billed. Run: python test_agent.py"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from langchain_core.messages import AIMessage

import agent_graph
import agent_loop
import database
import llm
import tools
import tracing


def without_times(result):
    """A copy of a result with the stopwatch readings removed, so two runs can be compared."""
    events = [{k: v for k, v in event.items() if k != "seconds"} for event in result["trace"]]
    return {**result, "trace": events}


# ---------- a fake model for the plain loop ----------

def fake_reply(text=None, calls=(), usage=(10, 5)):
    """Build what the API returns. calls = [(call id, tool name, raw argument text)]."""
    tool_calls = [
        SimpleNamespace(id=i, type="function", function=SimpleNamespace(name=n, arguments=a))
        for i, n, a in calls
    ] or None
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=tool_calls))],
        usage=SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]) if usage else None,
    )


class FakeClient:
    """Hands out scripted replies (or calls a function to make them) and remembers what it was sent."""

    def __init__(self, script):
        self.script = script
        self.sent = []
        self.tools_sent = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.sent.append(copy.deepcopy(kwargs["messages"]))
        self.tools_sent.append(kwargs["tools"])
        n = len(self.sent) - 1
        return self.script(n) if callable(self.script) else self.script[n]


# ---------- a fake model for the graph ----------

def ai(text="", calls=(), usage=(10, 5)):
    return AIMessage(
        content=text,
        tool_calls=[{"name": n, "args": a, "id": i, "type": "tool_call"} for i, n, a in calls],
        usage_metadata={"input_tokens": usage[0], "output_tokens": usage[1], "total_tokens": sum(usage)},
    )


class FakeModel:
    def __init__(self, script):
        self.script = script
        self.sent = []

    def invoke(self, messages):
        self.sent.append(list(messages))
        n = len(self.sent) - 1
        return self.script(n) if callable(self.script) else self.script[n]


class AgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.init_db()

    # ----- plain loop -----

    def test_loop_looks_up_then_answers(self):
        client = FakeClient([
            fake_reply(calls=[("c1", "get_order", '{"order_id": 4521}')], usage=(100, 20)),
            fake_reply("Your order is delivered.", usage=(150, 10)),
        ])
        result = agent_loop.run_agent("Where is order 4521?", client=client, model="fake")
        self.assertEqual(result["reply"], "Your order is delivered.")
        self.assertEqual(result["steps"], 2)
        self.assertEqual((result["input_tokens"], result["output_tokens"]), (250, 30))
        self.assertEqual(result["tool_calls"], [("get_order", {"order_id": 4521})])
        self.assertFalse(result["hit_cap"])
        # The tool's answer must go back to the model, tied to the request that caused it.
        tool_message = client.sent[1][-1]
        self.assertEqual((tool_message["role"], tool_message["tool_call_id"]), ("tool", "c1"))
        self.assertIn("Emily Johnson", tool_message["content"])
        self.assertEqual(client.sent[1][-2]["tool_calls"][0]["id"], "c1")

    def test_loop_survives_broken_arguments(self):
        client = FakeClient([
            fake_reply(calls=[("c1", "get_order", '{"order_id": 45')]),  # cut off mid-way
            fake_reply(calls=[("c2", "get_order", None)]),               # no arguments at all
            fake_reply("Sorry, I could not look that up."),
        ])
        result = agent_loop.run_agent("Hi", client=client, model="fake")
        self.assertEqual(result["steps"], 3)
        self.assertIn("bad_arguments", client.sent[1][-1]["content"])
        self.assertIn("bad_arguments", client.sent[2][-1]["content"])  # get_order() needs order_id

    def test_loop_handles_missing_usage(self):
        client = FakeClient([fake_reply("Hello!", usage=None)])
        result = agent_loop.run_agent("Hi", client=client, model="fake")
        self.assertEqual((result["input_tokens"], result["output_tokens"]), (0, 0))

    def test_loop_stops_at_the_cap(self):
        client = FakeClient(lambda n: fake_reply(calls=[(f"c{n}", "get_order", '{"order_id": 9999}')]))
        result = agent_loop.run_agent("Hi", client=client, model="fake", max_steps=6)
        self.assertTrue(result["hit_cap"])
        self.assertEqual(result["steps"], 6)
        self.assertEqual(result["reply"], llm.FALLBACK_MESSAGE)  # polite, not silent
        self.assertEqual(result["stop_reason"], "step_limit")
        self.assertEqual(len(result["tool_calls"]), 6)

    # ----- graph -----

    def test_graph_looks_up_then_answers(self):
        model = FakeModel([
            ai(calls=[("c1", "get_order", {"order_id": 4521})], usage=(100, 20)),
            ai("Your order is delivered.", usage=(150, 10)),
        ])
        result = agent_graph.run_agent("Where is order 4521?", model=model)
        self.assertEqual(result["reply"], "Your order is delivered.")
        self.assertEqual(result["steps"], 2)
        self.assertEqual((result["input_tokens"], result["output_tokens"]), (250, 30))
        self.assertEqual(result["tool_calls"], [("get_order", {"order_id": 4521})])
        self.assertFalse(result["hit_cap"])
        self.assertIn("Emily Johnson", model.sent[1][-1].content)  # tool result reached the model

    def test_graph_survives_broken_arguments(self):
        broken = AIMessage(
            content="",
            invalid_tool_calls=[{"name": "get_order", "args": '{"order_id": 45', "id": "c1",
                                 "error": "bad json", "type": "invalid_tool_call"}],
        )
        model = FakeModel([broken, ai("Sorry, I could not look that up.")])
        result = agent_graph.run_agent("Hi", model=model)
        self.assertEqual(result["steps"], 2)
        self.assertEqual(result["tool_calls"][0][0], "get_order")
        self.assertIn("bad_arguments", model.sent[1][-1].content)

    def test_graph_stops_at_the_cap(self):
        model = FakeModel(lambda n: ai(calls=[(f"c{n}", "get_order", {"order_id": 9999})]))
        result = agent_graph.run_agent("Hi", model=model, max_steps=6)
        self.assertTrue(result["hit_cap"])
        self.assertEqual(result["steps"], 6)  # same count as the plain loop
        self.assertEqual(result["reply"], llm.FALLBACK_MESSAGE)
        self.assertEqual(result["stop_reason"], "step_limit")

    # ----- both versions should agree -----

    def test_both_versions_agree(self):
        loop = agent_loop.run_agent(
            "Refund 4521",
            client=FakeClient([
                fake_reply(calls=[("a", "get_order", '{"order_id": 4521}')]),
                fake_reply(calls=[("b", "refund", '{"order_id": 4521, "amount": 64.8}')]),
                fake_reply("Done."),
            ]),
            model="fake",
        )
        database.init_db()  # start the second run from fresh data, as the eval runner will
        graph = agent_graph.run_agent(
            "Refund 4521",
            model=FakeModel([
                ai(calls=[("a", "get_order", {"order_id": 4521})]),
                ai(calls=[("b", "refund", {"order_id": 4521, "amount": 64.8})]),
                ai("Done."),
            ]),
        )
        self.assertEqual(without_times(loop), without_times(graph))  # same story, bar the stopwatch
        self.assertEqual(tools.get_order(4521)["order"]["refunded"], 64.8)

    # ----- step limit -----

    def test_both_versions_stop_the_same_way_at_the_step_limit(self):
        for limit in (1, 3, 6):
            loop = agent_loop.run_agent(
                "Hi", model="fake", max_steps=limit,
                client=FakeClient(lambda n: fake_reply(calls=[(f"c{n}", "get_order", '{"order_id": 9999}')])))
            graph = agent_graph.run_agent(
                "Hi", max_steps=limit,
                model=FakeModel(lambda n: ai(calls=[(f"c{n}", "get_order", {"order_id": 9999})])))
            self.assertEqual(loop["steps"], limit, limit)
            self.assertEqual(without_times(loop), without_times(graph), limit)
            self.assertEqual(loop["trace"][-1]["reason"], "step_limit")

    def test_a_task_that_finishes_exactly_at_the_limit_is_not_cut_off(self):
        client = FakeClient([fake_reply(calls=[("a", "get_order", '{"order_id": 4521}')]), fake_reply("Done.")])
        result = agent_loop.run_agent("Hi", client=client, model="fake", max_steps=2)
        self.assertEqual((result["reply"], result["hit_cap"], result["stop_reason"]), ("Done.", False, "reply"))

    def test_a_normal_run_says_it_ended_with_a_reply(self):
        result = agent_graph.run_agent("Hi", model=FakeModel([ai("Hello!")]))
        self.assertEqual(result["stop_reason"], "reply")

    def test_the_fallback_message_is_polite_and_makes_no_false_promise(self):
        text = llm.FALLBACK_MESSAGE.lower()
        self.assertIn("sorry", text)
        self.assertNotIn("someone will", text)  # no human hand-off exists yet, so none is promised
        self.assertNotIn("nothing was changed", text)  # earlier actions stay taken

    # ----- cost budget -----
    # Every fake model call below uses 1000 tokens in and 100 out, which costs $0.00015.

    def budget_run(self, budget, max_steps=10, script=None):
        """The same stuck agent in both versions: (plain loop result, graph result)."""
        client = FakeClient(script or (lambda n: fake_reply(
            calls=[(f"c{n}", "get_order", '{"order_id": 9999}')], usage=(1000, 100))))
        model = FakeModel(lambda n: ai(calls=[(f"c{n}", "get_order", {"order_id": 9999})], usage=(1000, 100)))
        loop = agent_loop.run_agent("Hi", client=client, model="fake", max_steps=max_steps, budget=budget)
        graph = agent_graph.run_agent("Hi", model=model, max_steps=max_steps, budget=budget)
        return loop, graph

    def test_the_budget_stops_the_task_once_it_is_crossed(self):
        for result in self.budget_run(0.0004):  # 3 calls cost 0.00045, which is over 0.0004
            self.assertEqual(result["steps"], 3)
            self.assertEqual(result["stop_reason"], "budget")
            self.assertFalse(result["hit_cap"])  # the budget stopped it, not the step limit
            self.assertEqual(result["reply"], llm.FALLBACK_MESSAGE)
            self.assertAlmostEqual(result["cost"], 0.00045)
            self.assertEqual(len(result["tool_calls"]), 2)  # step 3's request was NOT carried out

    def test_a_budget_stop_leaves_the_last_tool_call_unrun_in_the_trace(self):
        for result in self.budget_run(0.0004):
            kinds = [e["type"] for e in result["trace"]]
            self.assertEqual(kinds, ["model", "tool", "model", "tool", "model", "end"])
            self.assertEqual(result["trace"][-1]["reason"], "budget")
            self.assertEqual(result["trace"][-2]["tool_requests"][0]["name"], "get_order")  # asked for, not run

    def test_exactly_at_the_budget_is_not_over_it(self):
        for result in self.budget_run(0.0003):  # step 2 totals exactly 0.0003: not over; step 3 is
            self.assertEqual(result["steps"], 3)
        for result in self.budget_run(0.00015):  # step 1 is exactly at it; step 2 crosses
            self.assertEqual(result["steps"], 2)

    def test_the_cost_can_overshoot_the_budget_by_at_most_one_call(self):
        for result in self.budget_run(0.0001):  # even the first call is over
            self.assertEqual(result["steps"], 1)
            self.assertEqual(result["tool_calls"], [])
            self.assertAlmostEqual(result["cost"], 0.00015)

    def test_both_versions_stop_the_same_way_at_every_budget(self):
        for budget in (0.0001, 0.00015, 0.0004, 0.001, 1.0, None):
            loop, graph = self.budget_run(budget, max_steps=4)
            self.assertEqual(without_times(loop), without_times(graph), budget)

    def test_the_step_limit_still_works_with_a_roomy_budget(self):
        for result in self.budget_run(1.0, max_steps=3):
            self.assertEqual((result["steps"], result["stop_reason"], result["hit_cap"]), (3, "step_limit", True))

    def test_without_a_budget_the_cost_is_counted_but_never_stops_the_run(self):
        for result in self.budget_run(None, max_steps=4):
            self.assertEqual(result["stop_reason"], "step_limit")
            self.assertIsNone(result["budget"])
            self.assertAlmostEqual(result["cost"], 4 * 0.00015)

    def test_a_final_reply_is_never_cut_off_by_the_budget(self):
        pricey = (10**7, 10**6)  # costs $1.50, far over the budget
        loop = agent_loop.run_agent("Hi", model="fake", budget=0.001,
                                    client=FakeClient([fake_reply("All done.", usage=pricey)]))
        graph = agent_graph.run_agent("Hi", budget=0.001, model=FakeModel([ai("All done.", usage=pricey)]))
        for result in (loop, graph):
            self.assertEqual((result["reply"], result["stop_reason"]), ("All done.", "reply"))
            self.assertGreater(result["cost"], 0.001)

    def test_a_refund_requested_on_the_call_that_crosses_the_budget_is_not_made(self):
        def refund_on_the_third_call(n):
            if n < 2:
                return fake_reply(calls=[(f"c{n}", "get_order", '{"order_id": 4521}')], usage=(1000, 100))
            return fake_reply(calls=[("r", "refund", '{"order_id": 4521, "amount": 64.8}')], usage=(1000, 100))

        loop = agent_loop.run_agent("Refund 4521", client=FakeClient(refund_on_the_third_call),
                                    model="fake", budget=0.0004)
        self.assertEqual(loop["stop_reason"], "budget")
        self.assertEqual(tools.get_order(4521)["order"]["refunded"], 0)  # nothing was refunded
        database.init_db()
        graph = agent_graph.run_agent("Refund 4521", budget=0.0004, model=FakeModel(lambda n: (
            ai(calls=[(f"c{n}", "get_order", {"order_id": 4521})], usage=(1000, 100)) if n < 2 else
            ai(calls=[("r", "refund", {"order_id": 4521, "amount": 64.8})], usage=(1000, 100)))))
        self.assertEqual(graph["stop_reason"], "budget")
        self.assertEqual(tools.get_order(4521)["order"]["refunded"], 0)
        self.assertNotIn("refund", [name for name, _ in graph["tool_calls"] + loop["tool_calls"]])

    def test_the_trace_shows_the_running_cost(self):
        loop, _ = self.budget_run(0.0004)
        costs = [e["cost_so_far"] for e in loop["trace"] if e["type"] == "model"]
        for got, want in zip(costs, (0.00015, 0.0003, 0.00045)):
            self.assertAlmostEqual(got, want)
        record = tracing.make_record("loop", "fake", "Hi", loop)
        story = tracing.format_trace(record)
        self.assertIn("cost so far $0.000450", story)
        self.assertIn("STOPPED by the cost budget", story)

    # ----- repeat detection -----

    def repeat_run(self, limit, max_steps=10, call_for=None):
        """A stuck agent in both versions. call_for(n) gives the (tool, args) asked for at step n."""
        call_for = call_for or (lambda n: ("search_orders", {"customer_name": "Lucas Martin"}))
        client = FakeClient(lambda n: fake_reply(
            calls=[(f"c{n}", call_for(n)[0], json.dumps(call_for(n)[1]))], usage=(1000, 100)))
        model = FakeModel(lambda n: ai(calls=[(f"c{n}", *call_for(n))], usage=(1000, 100)))
        loop = agent_loop.run_agent("Hi", client=client, model="fake", max_steps=max_steps, repeat_limit=limit)
        graph = agent_graph.run_agent("Hi", model=model, max_steps=max_steps, repeat_limit=limit)
        return loop, graph

    def test_the_third_identical_call_is_refused_and_not_run(self):
        for result in self.repeat_run(3):
            self.assertEqual(result["steps"], 3)
            self.assertEqual(result["stop_reason"], "repeat")
            self.assertFalse(result["hit_cap"])  # repeat detection stopped it, not the step limit
            self.assertEqual(result["reply"], llm.FALLBACK_MESSAGE)
            self.assertEqual(len(result["tool_calls"]), 2)  # the 3rd request was NOT carried out
            kinds = [e["type"] for e in result["trace"]]
            self.assertEqual(kinds, ["model", "tool", "model", "tool", "model", "end"])
            self.assertEqual(result["trace"][-1]["reason"], "repeat")

    def test_a_limit_of_two_stops_at_the_first_repeat(self):
        for result in self.repeat_run(2):
            self.assertEqual((result["steps"], len(result["tool_calls"])), (2, 1))
            self.assertEqual(result["stop_reason"], "repeat")

    def test_different_arguments_do_not_trip_it(self):
        names = ["Lucas Martin", "Lucas", "Martin", "L Martin"]
        for result in self.repeat_run(2, max_steps=4, call_for=lambda n: (
                "search_orders", {"customer_name": names[n]})):
            self.assertEqual(result["stop_reason"], "step_limit")  # only the step limit ended it
            self.assertEqual(result["steps"], 4)

    def test_both_versions_stop_the_same_way_at_every_limit(self):
        for limit in (2, 3, 4, 10, None):
            loop, graph = self.repeat_run(limit, max_steps=5)
            self.assertEqual(without_times(loop), without_times(graph), limit)

    def test_without_a_limit_a_loop_runs_until_the_step_limit(self):
        for result in self.repeat_run(None, max_steps=5):
            self.assertEqual((result["steps"], result["stop_reason"]), (5, "step_limit"))
            self.assertIsNone(result["repeat_limit"])

    def test_a_final_reply_is_never_cut_off_by_repeat_detection(self):
        script = [("get_order", {"order_id": 4521})] * 2
        client = FakeClient(lambda n: fake_reply(calls=[(f"c{n}", *[script[n][0], json.dumps(script[n][1])])])
                            if n < 2 else fake_reply("Here is your order."))
        loop = agent_loop.run_agent("Hi", client=client, model="fake", repeat_limit=3)
        graph = agent_graph.run_agent("Hi", repeat_limit=3, model=FakeModel(lambda n: (
            ai(calls=[(f"c{n}", "get_order", {"order_id": 4521})]) if n < 2 else ai("Here is your order."))))
        for result in (loop, graph):
            self.assertEqual((result["reply"], result["stop_reason"]), ("Here is your order.", "reply"))

    def test_a_repeated_refund_is_not_made_a_second_time(self):
        refund = ("refund", {"order_id": 4521, "amount": 64.8})
        loop, graph = self.repeat_run(2, call_for=lambda n: refund)  # the model keeps asking for the refund
        for result in (loop, graph):
            self.assertEqual(result["stop_reason"], "repeat")
            self.assertEqual([name for name, _ in result["tool_calls"]], ["refund"])  # asked for 2x, done once
            ran = [e for e in result["trace"] if e["type"] == "tool"]
            self.assertEqual(len(ran), 1)  # the second refund request never reached the tool

    def test_the_budget_wins_when_both_would_stop_the_run(self):
        loop = agent_loop.run_agent("Hi", model="fake", budget=0.0001, repeat_limit=2, client=FakeClient(
            lambda n: fake_reply(calls=[(f"c{n}", "get_order", '{"order_id": 9999}')], usage=(1000, 100))))
        self.assertEqual((loop["steps"], loop["stop_reason"]), (1, "budget"))

    def test_the_trace_says_the_repeat_detector_stopped_it(self):
        loop, _ = self.repeat_run(3)
        story = tracing.format_trace(tracing.make_record("loop", "fake", "Hi", loop))
        self.assertIn("STOPPED by the repeat detector", story)
        self.assertNotIn("step limit", story)

    # ----- escalation to a human -----

    def stuck_with_escalation(self, version, **limits):
        call = ("get_order", {"order_id": 9999})
        if version == "loop":
            return agent_loop.run_agent("Where is 9999?", model="fake", escalate=True, **limits,
                                        client=FakeClient(lambda n: fake_reply(
                                            calls=[(f"c{n}", call[0], json.dumps(call[1]))], usage=(1000, 100))))
        return agent_graph.run_agent("Where is 9999?", escalate=True, **limits,
                                     model=FakeModel(lambda n: ai(calls=[(f"c{n}", *call)], usage=(1000, 100))))

    def test_every_stop_reason_opens_one_ticket_in_both_versions(self):
        import tickets
        for reason, limits in (("step_limit", {"max_steps": 3}), ("budget", {"budget": 0.0004}),
                               ("repeat", {"repeat_limit": 3})):
            for version in ("loop", "graph"):
                database.init_db()
                conn = database.connect()
                conn.execute("DROP TABLE IF EXISTS tickets")
                conn.close()
                result = self.stuck_with_escalation(version, **limits)
                self.assertEqual(result["stop_reason"], reason, (reason, version))
                self.assertEqual(result["ticket_id"], 1)
                self.assertEqual(len(tickets.list_tickets()), 1)  # exactly one
                ticket = tickets.get_ticket(1)
                self.assertEqual((ticket["stop_reason"], ticket["customer_message"], ticket["status"]),
                                 (reason, "Where is 9999?", "open"))
                self.assertEqual(ticket["trace"], result["trace"][:-1])  # everything up to the stop
                self.assertIn("ticket #1", result["reply"])
                self.assertIn("someone will follow up", result["reply"])
                self.assertEqual(result["trace"][-1]["ticket_id"], 1)

    def test_both_versions_make_the_same_ticket_and_reply(self):
        for limits in ({"max_steps": 3}, {"budget": 0.0004}, {"repeat_limit": 3}):
            outcomes = []
            for version in ("loop", "graph"):
                database.init_db()
                conn = database.connect()
                conn.execute("DROP TABLE IF EXISTS tickets")
                conn.close()
                outcomes.append(without_times(self.stuck_with_escalation(version, **limits)))
            self.assertEqual(outcomes[0], outcomes[1], limits)

    def test_a_normal_reply_opens_no_ticket(self):
        import tickets
        loop = agent_loop.run_agent("Hi", model="fake", escalate=True, client=FakeClient([fake_reply("Hello!")]))
        graph = agent_graph.run_agent("Hi", escalate=True, model=FakeModel([ai("Hello!")]))
        for result in (loop, graph):
            self.assertEqual((result["reply"], result["ticket_id"], result["stop_reason"]), ("Hello!", None, "reply"))
        self.assertEqual(tickets.list_tickets(), [])

    def test_escalation_is_off_by_default(self):
        import tickets
        for version in ("loop", "graph"):
            call = ("get_order", {"order_id": 9999})
            result = (agent_loop.run_agent("Hi", model="fake", max_steps=2, client=FakeClient(
                lambda n: fake_reply(calls=[(f"c{n}", call[0], json.dumps(call[1]))])))
                if version == "loop" else agent_graph.run_agent(
                    "Hi", max_steps=2, model=FakeModel(lambda n: ai(calls=[(f"c{n}", *call)]))))
            self.assertEqual((result["reply"], result["ticket_id"]), (llm.FALLBACK_MESSAGE, None))
        self.assertEqual(tickets.list_tickets(), [])

    def test_if_the_ticket_cannot_be_saved_the_customer_gets_the_plain_message(self):
        with mock.patch("tickets.create_ticket", return_value=None):
            loop = self.stuck_with_escalation("loop", repeat_limit=3)
            graph = self.stuck_with_escalation("graph", repeat_limit=3)
        for result in (loop, graph):
            self.assertEqual((result["reply"], result["ticket_id"]), (llm.FALLBACK_MESSAGE, None))
            self.assertEqual(result["stop_reason"], "repeat")

    def test_the_escalation_message_names_the_ticket(self):
        text = llm.escalation_message(7)
        self.assertIn("sorry", text.lower())
        self.assertIn("#7", text)
        self.assertNotIn("nothing was changed", text)  # earlier actions stay taken

    def test_the_trace_story_mentions_the_ticket(self):
        result = self.stuck_with_escalation("loop", repeat_limit=3)
        story = tracing.format_trace(tracing.make_record("loop", "fake", "Hi", result))
        self.assertIn("handed to a human: ticket #1", story)

    # ----- search mode -----

    def test_agent_sends_the_description_for_the_current_search_mode(self):
        def search_description(mode):
            with mock.patch.dict(os.environ, {"SEARCH_MODE": mode}):
                client = FakeClient([fake_reply("Hi")])
                agent_loop.run_agent("Hi", client=client, model="fake")
            tool = next(t for t in client.tools_sent[0] if t["function"]["name"] == "search_orders")
            return tool["function"]["description"]

        self.assertIn("do not repeat", search_description("helpful"))
        self.assertNotIn("repeat", search_description("unhelpful"))

    def test_trace_says_which_search_mode_it_was_recorded_under(self):
        with mock.patch.dict(os.environ, {"SEARCH_MODE": "unhelpful"}):
            outcome = agent_loop.run_agent("Hi", client=FakeClient([fake_reply("Hi")]), model="fake")
            record = tracing.make_record("loop", "fake", "Hi", outcome)
        self.assertEqual(record["meta"]["search_mode"], "unhelpful")

    # ----- tracing -----

    def test_loop_trace_records_every_step(self):
        client = FakeClient([
            fake_reply(calls=[("c1", "get_order", '{"order_id": 4521}')], usage=(100, 20)),
            fake_reply("Your order is delivered.", usage=(150, 10)),
        ])
        events = agent_loop.run_agent("Where is order 4521?", client=client, model="fake")["trace"]
        self.assertEqual([e["type"] for e in events], ["model", "tool", "model", "end"])
        self.assertEqual((events[0]["input_tokens"], events[0]["output_tokens"]), (100, 20))
        self.assertEqual(events[0]["tool_requests"], [{"name": "get_order", "arguments": {"order_id": 4521}}])
        self.assertEqual((events[1]["name"], events[1]["arguments"]), ("get_order", {"order_id": 4521}))
        self.assertIn("Emily Johnson", events[1]["output"])
        self.assertEqual((events[3]["reason"], events[3]["reply"]), ("reply", "Your order is delivered."))

    def test_graph_trace_records_every_step(self):
        model = FakeModel([
            ai(calls=[("c1", "get_order", {"order_id": 4521})], usage=(100, 20)),
            ai("Your order is delivered.", usage=(150, 10)),
        ])
        events = agent_graph.run_agent("Where is order 4521?", model=model)["trace"]
        self.assertEqual([e["type"] for e in events], ["model", "tool", "model", "end"])
        self.assertEqual([e["step"] for e in events[:3]], [1, 1, 2])
        self.assertIn("Emily Johnson", events[1]["output"])

    def test_trace_shows_a_cut_off_run(self):
        client = FakeClient(lambda n: fake_reply(calls=[(f"c{n}", "get_order", '{"order_id": 9999}')]))
        events = agent_loop.run_agent("Hi", client=client, model="fake", max_steps=3)["trace"]
        self.assertEqual(events[-1], {"type": "end", "reason": "step_limit", "reply": llm.FALLBACK_MESSAGE})
        self.assertEqual(sum(e["type"] == "tool" for e in events), 3)

    def test_save_and_print_a_trace(self):
        client = FakeClient([
            fake_reply(calls=[("c1", "get_order", '{"order_id": 9999}')]),
            fake_reply("I could not find that order."),
        ])
        outcome = agent_loop.run_agent("Where is order 9999?", client=client, model="fake")
        record = tracing.make_record("loop", "fake", "Where is order 9999?", outcome, task_id="t99")
        with tempfile.TemporaryDirectory() as folder:
            path = tracing.save(record, folder)
            self.assertTrue(path.name.endswith("_t99.json"))
            saved = json.loads(path.read_text())
        self.assertEqual(saved["meta"]["task_id"], "t99")
        self.assertNotIn("trace", saved["result"])  # events are stored once, under "events"
        story = tracing.format_trace(saved)
        for expected in ("Where is order 9999?", "asked for: get_order", "order_not_found", "finished normally"):
            self.assertIn(expected, story)


if __name__ == "__main__":
    unittest.main(verbosity=2)
