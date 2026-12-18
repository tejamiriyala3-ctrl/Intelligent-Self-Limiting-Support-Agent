"""The four tools the agent can call.

Every tool returns a dictionary that can be turned into JSON:
    success: {"ok": True, ...}
    failure: {"ok": False, "error": "<short_code>", "message": "<what to do next>"}

Tools never raise exceptions. The model needs to read what went wrong.
"""

import functools
import inspect
import json
import math
from contextlib import closing

import config
import database


def error(code, message):
    return {"ok": False, "error": code, "message": message}


def never_raise(func):
    """Turn any unexpected crash into a structured error."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            return error("internal_error", f"{type(exc).__name__}: {exc}")

    return wrapper


# ---------- input checks ----------

def parse_order_id(value):
    """Accept 4521 or "4521". Return None for anything else."""
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value.strip())
    # True and False count as integers in Python, so rule them out.
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value < 1_000_000_000 else None


BAD_ID = "order_id must be a whole number such as 4521."


def not_found(order_id):
    return error(
        "order_not_found",
        f"No order with ID {order_id}. Check the number with the customer, "
        "or use search_orders with their name.",
    )


def find_order(conn, order_id):
    return conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()


def refunded_total(conn, order_id):
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE order_id = ?", (order_id,)
    ).fetchone()
    return round(row[0], 2)


# ---------- the four tools ----------

@never_raise
def get_order(order_id):
    oid = parse_order_id(order_id)
    if oid is None:
        return error("invalid_order_id", BAD_ID)

    with closing(database.connect()) as conn:
        order = find_order(conn, oid)
        if order is None:
            return not_found(oid)
        return {"ok": True, "order": {**dict(order), "refunded": refunded_total(conn, oid)}}


@never_raise
def search_orders(customer):
    if not isinstance(customer, str) or len(customer.strip()) < 2:
        return error("invalid_customer", "Give at least 2 characters of the customer's name.")

    if config.search_mode() == "outage":  # the search service is down, whatever is asked
        return error(
            "service_unavailable",
            "The order search service is temporarily unavailable. Please retry.",
        )

    name = " ".join(customer.split())  # tidy up extra spaces
    # % and _ are wildcards in LIKE, so treat them as ordinary characters.
    safe = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    with closing(database.connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE customer LIKE ? ESCAPE '\\' ORDER BY id",
            (f"%{safe}%",),
        ).fetchall()

    result = {"ok": True, "count": len(rows), "orders": [dict(row) for row in rows]}
    if config.search_mode() == "unhelpful":
        return result  # just the bare result, with no explanation, like many real search tools
    if not rows:
        result["message"] = (
            f"No orders match '{name}'. Ask the customer to check the spelling "
            "or give their order number."
        )
    elif len({row["customer"] for row in rows}) > 1:
        result["message"] = (
            "More than one customer matches. Ask which one is meant before changing anything."
        )
    return result


@never_raise
def refund(order_id, amount):
    oid = parse_order_id(order_id)
    if oid is None:
        return error("invalid_order_id", BAD_ID)
    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
        or round(amount, 2) <= 0
    ):
        return error("invalid_amount", "amount must be a number greater than 0, such as 19.99.")
    amount = round(amount, 2)

    with closing(database.connect()) as conn:
        # Lock the database so two refunds cannot both pass the check below.
        # Closing without COMMIT undoes anything unfinished.
        conn.execute("BEGIN IMMEDIATE")
        order = find_order(conn, oid)
        if order is None:
            return not_found(oid)
        if order["status"] == "cancelled":
            return error("order_cancelled", f"Order {oid} is cancelled and cannot be refunded.")

        remaining = round(order["amount"] - refunded_total(conn, oid), 2)
        if amount > remaining:
            return error(
                "amount_too_high",
                f"Order {oid} has {remaining:.2f} left to refund; {amount:.2f} is too much.",
            )

        conn.execute("INSERT INTO refunds (order_id, amount) VALUES (?, ?)", (oid, amount))
        conn.execute("COMMIT")

    return {
        "ok": True,
        "order_id": oid,
        "refunded_now": amount,
        "left_to_refund": round(remaining - amount, 2),
    }


@never_raise
def update_address(order_id, address):
    oid = parse_order_id(order_id)
    if oid is None:
        return error("invalid_order_id", BAD_ID)
    if not isinstance(address, str) or len(address.strip()) < 10:
        return error("invalid_address", "Give the full new address: street, city and postcode.")
    address = address.strip()

    with closing(database.connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = find_order(conn, oid)
        if order is None:
            return not_found(oid)
        if order["status"] != "pending":
            return error(
                "address_locked",
                f"Order {oid} is {order['status']}, so its address cannot be changed. "
                "Only pending orders can be updated.",
            )
        conn.execute("UPDATE orders SET address = ? WHERE id = ?", (address, oid))
        conn.execute("COMMIT")

    return {"ok": True, "order_id": oid, "address": address}


# ---------- calling a tool by name (the agent will use this) ----------

TOOLS = {
    "get_order": get_order,
    "search_orders": search_orders,
    "refund": refund,
    "update_address": update_address,
}


def run_tool(name, arguments):
    """Run the tool the model asked for and return its result as a JSON string."""
    func = TOOLS.get(name)
    if func is None:
        result = error("unknown_tool", f"No tool called {name!r}. Available: {', '.join(TOOLS)}.")
    else:
        try:
            inspect.signature(func).bind(**arguments)  # right argument names?
        except TypeError as exc:
            result = error("bad_arguments", f"{name}: {exc}")
        else:
            result = func(**arguments)
    return json.dumps(result)
