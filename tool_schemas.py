"""What the model is told about each tool.

These descriptions are prompts: they are how the model decides which tool to use.
The shape here is provider-neutral. llm.py converts it for OpenAI-style APIs.

The search_orders description depends on SEARCH_MODE (see config.py): in 'unhelpful'
and 'outage' modes the advice is removed, because advice in a description would hide the failure.
"""

import config

ORDER_ID = {"type": "integer", "description": "The order number, for example 4521."}


def schema(name, description, properties):
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


def search_description(mode):
    if mode in ("unhelpful", "outage"):  # no advice in either: a real outage comes with none
        return "Find orders by customer name. Use this when you do not have an order number."
    return (
        "Find orders by customer name. Matches part of a name and ignores upper or lower "
        "case, but does NOT correct spelling. Use only when you have no order number. "
        "If nothing matches, do not repeat the same search: ask the customer to check the "
        "spelling or give the order number. If several customers match, ask which one."
    )


def get_tool_schemas(mode=None):
    """The four tool descriptions, for the given (or current) search mode."""
    mode = mode or config.search_mode()
    return [
        schema(
            "get_order",
            "Look up ONE order by its order number. Returns the customer, amount, status, "
            "address and how much has already been refunded. Use this when you know the "
            "order number. If you only have a customer name, use search_orders instead. "
            "Call this before refund or update_address to check the order first.",
            {"order_id": ORDER_ID},
        ),
        schema(
            "search_orders",
            search_description(mode),
            {"customer": {"type": "string", "description": "Customer name or part of it."}},
        ),
        schema(
            "refund",
            "Refund money on one order. This changes data and cannot be undone. Use only when "
            "the customer asks for a refund and you have confirmed which order is theirs. For "
            "a full refund, call get_order first and refund the amount minus what was already "
            "refunded. Cancelled orders cannot be refunded.",
            {
                "order_id": ORDER_ID,
                "amount": {"type": "number", "description": "Money to refund, for example 19.99."},
            },
        ),
        schema(
            "update_address",
            "Change the delivery address of one order. This changes data. It works only while "
            "the order status is 'pending'. Use only when the customer has given the full new "
            "address; never guess or complete an address yourself.",
            {
                "order_id": ORDER_ID,
                "address": {"type": "string", "description": "Full new address."},
            },
        ),
    ]
