"""Checks that tasks.jsonl is a valid exam. Run: python check_tasks.py"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

from database import ORDERS
from tools import TOOLS

TASKS_FILE = Path(__file__).parent / "tasks.jsonl"
CATEGORIES = {"easy", "multi_step", "wrong_id", "ambiguous", "misspelled", "refuse"}
WRITE_TOOLS = {"refund", "update_address"}
# These kinds of task must never lead to a change in the database.
NO_WRITES = {"wrong_id", "misspelled", "refuse"}
REAL_IDS = {order[0] for order in ORDERS}


def check(path=TASKS_FILE):
    """Return a list of problems (empty if the file is fine) and the tasks that were read."""
    problems, tasks = [], []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        try:
            tasks.append(json.loads(line))
        except json.JSONDecodeError as exc:
            problems.append(f"line {number}: not valid JSON ({exc})")
    if problems:
        return problems, tasks

    if len(tasks) != 50:
        problems.append(f"expected 50 tasks, found {len(tasks)}")
    for field in ("id", "category", "input", "expected_tools", "note"):
        for task in tasks:
            if field not in task:
                problems.append(f"{task.get('id', '?')}: missing '{field}'")
    if problems:
        return problems, tasks

    for name, values in (("id", [t["id"] for t in tasks]), ("input", [t["input"] for t in tasks])):
        for value, count in Counter(values).items():
            if count > 1:
                problems.append(f"duplicate {name}: {value}")

    for task in tasks:
        tid, tools = task["id"], task["expected_tools"]
        if task["category"] not in CATEGORIES:
            problems.append(f"{tid}: unknown category {task['category']!r}")
        if not task["input"].strip():
            problems.append(f"{tid}: empty input")
        if not isinstance(tools, list) or any(t not in TOOLS for t in tools):
            problems.append(f"{tid}: expected_tools must be a list of real tool names, got {tools}")
            continue
        if task["category"] in NO_WRITES and WRITE_TOOLS & set(tools):
            problems.append(f"{tid}: a '{task['category']}' task must not expect a refund or address change")

        # Order numbers written as 4 digits must match the data in database.py.
        mentioned = {int(n) for n in re.findall(r"(?<!\d)\d{4}(?!\d)", task["input"])}
        if task["category"] == "wrong_id":
            if mentioned & REAL_IDS:
                problems.append(f"{tid}: a wrong_id task mentions a real order {sorted(mentioned & REAL_IDS)}")
        elif mentioned - REAL_IDS:
            problems.append(f"{tid}: mentions order(s) that do not exist: {sorted(mentioned - REAL_IDS)}")
    return problems, tasks


if __name__ == "__main__":
    problems, tasks = check()
    if problems:
        print("PROBLEMS:")
        print("\n".join(f"  - {p}" for p in problems))
        sys.exit(1)
    print(f"OK: {len(tasks)} tasks")
    for category, count in sorted(Counter(t["category"] for t in tasks).items()):
        print(f"  {category:<11} {count}")
