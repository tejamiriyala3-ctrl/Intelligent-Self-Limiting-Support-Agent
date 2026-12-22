"""Tests the "needs human" tickets. Run: python test_tickets.py"""

import tempfile
import unittest
from pathlib import Path

import database
import llm
import tickets


class TicketTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, database, "DB_PATH", database.DB_PATH)
        database.DB_PATH = Path(folder.name) / "test.db"
        database.init_db()

    def test_a_ticket_keeps_the_request_the_reason_and_the_trace(self):
        trace = [{"type": "model", "step": 1}, {"type": "tool", "name": "get_order", "output": "é {}"}]
        ticket_id = tickets.create_ticket("Where is order 4521?", "repeat", trace)
        ticket = tickets.get_ticket(ticket_id)
        self.assertEqual(ticket["customer_message"], "Where is order 4521?")
        self.assertEqual((ticket["stop_reason"], ticket["status"]), ("repeat", "open"))
        self.assertEqual(ticket["trace"], trace)
        self.assertTrue(ticket["created_at"])

    def test_ids_count_up_and_the_list_filters_by_status(self):
        first = tickets.create_ticket("a", "budget", [])
        second = tickets.create_ticket("b", "step_limit", [])
        self.assertEqual((first, second), (1, 2))
        self.assertEqual([t["id"] for t in tickets.list_tickets()], [1, 2])
        conn = database.connect()
        conn.execute("UPDATE tickets SET status = 'resolved' WHERE id = 1")
        conn.close()
        self.assertEqual([t["id"] for t in tickets.list_tickets("open")], [2])
        self.assertNotIn("trace", tickets.list_tickets()[0])

    def test_an_unknown_ticket_is_none_and_an_unknown_stop_reason_is_refused(self):
        self.assertIsNone(tickets.get_ticket(99))
        self.assertIsNone(tickets.create_ticket("a", "because", []))  # the table rejects it

    def test_resetting_the_shop_data_does_not_delete_tickets(self):
        tickets.create_ticket("a", "budget", [])
        database.init_db()  # what the eval runner does before every task
        self.assertEqual(len(tickets.list_tickets()), 1)

    def test_hand_off_promises_a_follow_up_only_when_the_ticket_was_saved(self):
        reply, ticket_id = tickets.hand_off("Hi", "repeat", [])
        self.assertEqual(ticket_id, 1)
        self.assertIn("ticket #1", reply)
        self.assertIn("someone will follow up", reply)
        database.DB_PATH = Path("/nonexistent-folder/none.db")  # saving is now impossible
        reply, ticket_id = tickets.hand_off("Hi", "repeat", [])
        self.assertIsNone(ticket_id)
        self.assertEqual(reply, llm.FALLBACK_MESSAGE)  # no promise, no ticket number
        self.assertNotIn("someone will", reply)

    def test_a_trace_that_is_not_plain_json_still_saves(self):
        self.assertIsNotNone(tickets.create_ticket("a", "budget", [{"odd": {1, 2}}]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
