"""Turns tokens into cost, and keeps a running total for one task.

The model is free, so "cost" means tokens x a fixed reference price (Haiku 5.5's list price).
The exact price matters little: what we compare is one run against another.
"""

PRICE_IN_PER_M = 0.10   # dollars per million input tokens
PRICE_OUT_PER_M = 0.50  # dollars per million output tokens


def cost_of(input_tokens, output_tokens):
    return (input_tokens * PRICE_IN_PER_M + output_tokens * PRICE_OUT_PER_M) / 1_000_000


class CostTracker:
    """Adds up what one task has cost so far, and says whether it crossed its budget.

    budget=None means no budget: the total is still counted but never "exceeded".
    A task has crossed its budget only when the total is strictly MORE than the budget.
    """

    def __init__(self, budget=None):
        if budget is not None and budget <= 0:
            raise ValueError(f"budget must be more than 0 dollars, not {budget!r}")
        self.budget = budget
        self.total = 0.0

    def add(self, input_tokens, output_tokens):
        """Count one model call. Returns the new running total."""
        self.total += cost_of(input_tokens, output_tokens)
        return self.total

    @property
    def exceeded(self):
        return self.budget is not None and self.total > self.budget
