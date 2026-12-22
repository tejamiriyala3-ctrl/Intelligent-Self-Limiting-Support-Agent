"""'Needs human' tickets: what the agent leaves behind when a control stops a task.

A ticket holds what the customer asked, why the agent stopped, and the full trace of what it did,
so a person can pick the task up where the agent left off. Tickets live in the same SQLite file as
the orders, in their own table. database.init_db() does not touch that table, so resetting the
shop data between eval tasks never deletes a ticket.
"""

import json
import sqlite3

import database
import llm

STOP_REASONS = ("step_limit", "budget", "repeat")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    customer_message TEXT NOT NULL,
    stop_reason      TEXT NOT NULL CHECK (stop_reason IN ('step_limit', 'budget', 'repeat')),
    status           TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    trace            TEXT NOT NULL
)
"""


def create_ticket(customer_message, stop_reason, trace):
    """Save a ticket and return its id, or None if it could not be saved (never raises)."""
    try:
        conn = database.connect()
        try:
            conn.execute(SCHEMA)
            cursor = conn.execute(
                "INSERT INTO tickets (customer_message, stop_reason, trace) VALUES (?, ?, ?)",
                (customer_message, stop_reason, json.dumps(trace, default=str)),
            )
            return cursor.lastrowid
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return None


def hand_off(customer_message, stop_reason, trace):
    """Open a ticket and work out what to tell the customer. Returns (reply, ticket id or None).

    The customer is promised a follow-up only if the ticket really was saved.
    """
    ticket_id = create_ticket(customer_message, stop_reason, trace)
    if ticket_id is None:
        return llm.FALLBACK_MESSAGE, None
    return llm.escalation_message(ticket_id), ticket_id


def get_ticket(ticket_id):
    """One ticket as a dict (its trace turned back into a list), or None if there is none."""
    conn = database.connect()
    try:
        conn.execute(SCHEMA)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    finally:
        conn.close()
    return None if row is None else {**dict(row), "trace": json.loads(row["trace"])}


def list_tickets(status=None):
    """Tickets without their traces, oldest first. status='open' or 'resolved' filters them."""
    conn = database.connect()
    try:
        conn.execute(SCHEMA)
        sql = "SELECT id, created_at, customer_message, stop_reason, status FROM tickets"
        rows = conn.execute(sql + (" WHERE status = ?" if status else "") + " ORDER BY id",
                            (status,) if status else ()).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]
