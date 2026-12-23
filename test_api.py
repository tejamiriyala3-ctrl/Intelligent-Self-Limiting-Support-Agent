"""Tests the web API with a FAKE model, so nothing is billed. Run: python test_api.py"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import api
import config
import database
from test_agent import FakeClient, fake_reply


def looping_client():
    """A model that asks for the same failing search every time."""
    return FakeClient(lambda n: fake_reply(calls=[(f"c{n}", "search_orders", '{"customer": "Lucas Martin"}')]))


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        patcher = mock.patch.dict(os.environ, {"DB_PATH": str(Path(folder.name) / "api.db")})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("APP_PASSWORD", "RATE_LIMIT_PER_MINUTE", "DAILY_CHAT_LIMIT"):
            os.environ.pop(name, None)
        api._hits.clear()
        api._daily.update(day=None, count=0)
        self.client_obj = looping_client()
        api.app.dependency_overrides[api.get_client] = lambda: self.client_obj
        self.addCleanup(api.app.dependency_overrides.clear)
        self.http = TestClient(api.app)
        self.http.__enter__()  # runs start-up: creates the database
        self.addCleanup(self.http.__exit__, None, None, None)

    def chat(self, message="Find the orders for Lucas Martin.", **extra):
        return self.http.post("/v1/chat", json={"message": message, **extra})


class ChatTests(ApiTestCase):
    def test_a_normal_answer_has_no_ticket(self):
        self.client_obj = FakeClient([fake_reply("Order 4521 was delivered.")])
        body = self.chat("Where is order 4521?").json()
        self.assertEqual((body["reply"], body["stop_reason"], body["ticket_id"]), ("Order 4521 was delivered.", "reply", None))
        self.assertEqual(self.http.get("/v1/tickets").json(), {"count": 0, "tickets": []})

    def test_a_loop_is_stopped_and_becomes_a_ticket_with_the_tuned_controls(self):
        response = self.chat(search="outage")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body["stop_reason"], body["steps"], body["ticket_id"]), ("repeat", 4, 1))
        self.assertEqual(len(body["tool_calls"]), 3)  # the 4th identical call was refused, not run
        self.assertIn("ticket #1", body["reply"])
        self.assertEqual(body["controls"], {"on": True, "max_steps": 5, "repeat_limit": 4, "budget": None})
        listed = self.http.get("/v1/tickets").json()
        self.assertEqual(listed["count"], 1)
        self.assertEqual((listed["tickets"][0]["stop_reason"], listed["tickets"][0]["status"]), ("repeat", "open"))
        self.assertNotIn("trace", listed["tickets"][0])
        one = self.http.get("/v1/tickets/1").json()
        self.assertEqual(one["customer_message"], "Find the orders for Lucas Martin.")
        self.assertGreater(len(one["trace"]), 3)

    def test_with_the_controls_off_the_loop_runs_to_the_demo_cap_and_opens_no_ticket(self):
        body = self.chat(search="outage", controls=False).json()
        self.assertEqual((body["stop_reason"], body["steps"], body["ticket_id"]), ("step_limit", 12, None))
        self.assertFalse(body["controls"]["on"])
        self.assertEqual(self.http.get("/v1/tickets").json()["count"], 0)

    def test_the_outage_switch_is_per_request_and_leaves_the_environment_alone(self):
        before = os.environ.get("SEARCH_MODE")
        def outputs(search):
            self.client_obj = FakeClient([fake_reply(calls=[("a", "search_orders", '{"customer": "Lucas Martin"}')]),
                                          fake_reply("Done.")])
            trace = self.chat(search=search).json()["trace"]
            return [e["output"] for e in trace if e["type"] == "tool"]
        self.assertIn("service_unavailable", outputs("outage")[0])
        self.assertNotIn("service_unavailable", outputs("helpful")[0])
        self.assertEqual(os.environ.get("SEARCH_MODE"), before)
        self.assertEqual(config.search_mode(), "helpful")

    def test_every_chat_starts_from_fresh_shop_data(self):
        refund = lambda: FakeClient([fake_reply(calls=[("r", "refund", '{"order_id": 4521, "amount": 64.8}')]),
                                     fake_reply("Refunded.")])
        outputs = []
        for _ in range(2):
            self.client_obj = refund()
            trace = self.chat("Refund order 4521").json()["trace"]
            outputs.append([e["output"] for e in trace if e["type"] == "tool"][0])
        self.assertEqual(outputs[0], outputs[1])  # the second visitor is not told "already refunded"
        self.assertIn('"ok": true', outputs[0])

    def test_bad_input_is_refused(self):
        for body in ({}, {"message": ""}, {"message": "   "}, {"message": "x" * 501},
                     {"message": "hi", "search": "nonsense"}):
            self.assertEqual(self.http.post("/v1/chat", json=body).status_code, 422, body)

    def test_a_busy_model_is_a_clear_503_not_a_stack_trace(self):
        class Busy(Exception):
            status_code = 429
        def boom(**kwargs):
            raise Busy("rate limited")
        self.client_obj.chat.completions.create = boom
        with self.assertLogs("support-agent-api", "WARNING") as logs:  # the real reason is logged for the owner
            response = self.chat()
        self.assertEqual(response.status_code, 503)
        detail = response.json()["detail"]
        self.assertEqual((detail["error"], detail["upstream_status"], detail["upstream_error"]), ("model_busy", 429, "Busy"))
        self.assertIn("status 429", logs.output[0])
        self.assertIn("Busy", logs.output[0])

    def test_an_unexpected_failure_hides_its_details(self):
        def boom(**kwargs):
            raise ValueError("secret internal detail")
        self.client_obj.chat.completions.create = boom
        with self.assertLogs("support-agent-api", "ERROR"):  # the server logs it, the visitor does not see it
            response = self.chat()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret", response.text)

    def test_without_a_key_live_chat_is_503_but_replay_still_works(self):
        api.app.dependency_overrides.clear()
        with mock.patch.dict(os.environ, clear=False):
            for name in [n for n in os.environ if n.startswith("OPENROUTER_API_KEY")]:
                os.environ.pop(name)
            with mock.patch("llm.api_key", side_effect=RuntimeError("none")):
                self.assertEqual(self.chat().json()["detail"]["error"], "model_not_configured")
                self.assertFalse(self.http.get("/health").json()["live_chat_available"])
                self.assertEqual(self.http.post("/v1/replay", json={"task_id": "t44"}).status_code, 200)


class ProtectionTests(ApiTestCase):
    def test_the_password_guards_chat_and_tickets_only(self):
        os.environ["APP_PASSWORD"] = "open sesame"
        self.assertEqual(self.chat().status_code, 401)
        self.assertEqual(self.http.get("/v1/tickets").status_code, 401)
        self.assertEqual(self.http.get("/v1/tickets/1").status_code, 401)
        wrong = {"X-App-Password": "nope"}
        self.assertEqual(self.http.post("/v1/chat", json={"message": "hi"}, headers=wrong).status_code, 401)
        right = {"X-App-Password": "open sesame"}
        self.assertEqual(self.http.post("/v1/chat", json={"message": "hi"}, headers=right).status_code, 200)
        self.assertEqual(self.http.get("/v1/tickets", headers=right).status_code, 200)
        for open_path in ("/health", "/v1/results", "/v1/replay/tasks", "/"):
            self.assertEqual(self.http.get(open_path).status_code, 200, open_path)
        self.assertEqual(self.http.post("/v1/replay", json={"task_id": "t44"}).status_code, 200)
        self.assertTrue(self.http.get("/health").json()["password_protected"])

    def test_no_password_set_means_open(self):
        self.assertEqual(self.http.get("/v1/tickets").status_code, 200)

    def test_a_visitor_is_limited_per_minute(self):
        os.environ["RATE_LIMIT_PER_MINUTE"] = "3"
        self.client_obj = FakeClient(lambda n: fake_reply("Hello."))
        codes = [self.chat().status_code for _ in range(5)]
        self.assertEqual(codes, [200, 200, 200, 429, 429])
        other = self.http.post("/v1/chat", json={"message": "hi"}, headers={"X-Forwarded-For": "9.9.9.9"})
        self.assertEqual(other.status_code, 200)  # a different visitor is unaffected

    def test_the_daily_chat_limit_is_shared_and_leaves_replay_alone(self):
        os.environ["DAILY_CHAT_LIMIT"] = "2"
        self.client_obj = FakeClient(lambda n: fake_reply("Hello."))
        self.assertEqual([self.chat().status_code for _ in range(3)], [200, 200, 429])
        self.assertEqual(self.chat().json()["detail"]["error"], "daily_limit")
        self.assertEqual(self.http.post("/v1/replay", json={"task_id": "t44"}).status_code, 200)


class ReplayTests(ApiTestCase):
    def test_the_tasks_list_marks_the_stuck_ones(self):
        tasks = self.http.get("/v1/replay/tasks").json()["tasks"]
        self.assertEqual(len(tasks), 50)
        self.assertEqual(sum(t["stuck"] for t in tasks), 13)

    def test_replaying_a_loop_with_the_controls_on_stops_it_early(self):
        body = self.http.post("/v1/replay", json={"task_id": "t44", "controls": True}).json()
        self.assertEqual((body["stop_reason"], body["steps"]), ("repeat", 4))
        self.assertTrue(body["would_open_ticket"])
        self.assertIn("someone will follow up", body["escalation_preview"])
        self.assertEqual(body["recorded"], {"passed": True, "stuck": True, "steps": 7})
        self.assertIsNone(body["ticket_id"])  # a replay never fills the real queue
        self.assertEqual(self.http.get("/v1/tickets").json()["count"], 0)

    def test_replaying_with_the_controls_off_gives_back_the_recorded_run(self):
        body = self.http.post("/v1/replay", json={"task_id": "t44", "controls": False}).json()
        self.assertEqual((body["stop_reason"], body["steps"]), ("reply", 7))
        self.assertFalse(body["would_open_ticket"])
        self.assertNotIn("escalation_preview", body)
        self.assertIn("order-search", body["reply"].replace("\u2011", "-"))

    def test_a_replay_never_calls_the_model(self):
        self.client_obj = mock.Mock(side_effect=AssertionError("the model must not be called"))
        self.assertEqual(self.http.post("/v1/replay", json={"task_id": "t36"}).status_code, 200)

    def test_an_unknown_recorded_run_is_404(self):
        self.assertEqual(self.http.post("/v1/replay", json={"task_id": "t99"}).status_code, 404)
        self.assertEqual(self.http.get("/v1/tickets/999").status_code, 404)


class PageTests(ApiTestCase):
    def test_health_results_and_the_page(self):
        health = self.http.get("/health").json()
        self.assertEqual((health["status"], health["controls"]["repeat_limit"]), ("ok", 4))
        results = self.http.get("/v1/results").json()
        self.assertEqual(results["tuned"]["after"]["tickets"], 7)
        self.assertEqual(results["first_guess"]["after"]["tickets"], 16)
        page = self.http.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("demo", page.text.lower())


class ConfigTests(unittest.TestCase):
    def test_the_request_mode_wins_over_the_environment_and_is_undone(self):
        with mock.patch.dict(os.environ, {"SEARCH_MODE": "unhelpful"}):
            with config.use_search_mode("outage"):
                self.assertEqual(config.search_mode(), "outage")
            self.assertEqual(config.search_mode(), "unhelpful")
        with self.assertRaises(ValueError):
            with config.use_search_mode("bogus"):
                pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
