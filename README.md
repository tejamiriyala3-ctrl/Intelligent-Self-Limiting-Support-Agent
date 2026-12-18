# Support Agent with Loop Detection, Token Budgets and Human Escalation

A tool-using customer support agent that looks up and changes orders in a mock database,
being built together with the runtime controls production agents need: a step limit,
a per-task cost budget, repeated-call detection and hand-off to a human. Every control is
measured before and after on a fixed 50-task evaluation set.

**Status: work in progress.** Phases 1 and 2 are done (backend, agents, tracing, test set,
eval runner). Phase 3 (making the agent fail on purpose) has started. The controls, the API
and the results table are still to come, so there are no results to report yet.

## What is here

| File | What it does |
|---|---|
| `database.py` | Creates the mock shop: 20 fixed orders, including near-identical customer names |
| `tools.py`, `tool_schemas.py` | The four tools (`get_order`, `search_orders`, `refund`, `update_address`) and the descriptions the model reads |
| `config.py` | The `SEARCH_MODE` switch (see below) |
| `llm.py` | Model settings. Uses OpenRouter through the OpenAI-compatible API |
| `agent_loop.py` | The agent as a plain Python loop |
| `agent_graph.py` | The same agent built with LangGraph |
| `tracing.py` | Records every model call and tool call of a run and prints it as readable text |
| `tasks.jsonl`, `check_tasks.py` | The 50-task evaluation set and a script that validates it |
| `eval_runner.py` | Runs the tasks and scores success, steps, tokens and cost |
| `test_*.py` | Tests. They use a fake model, so they cost nothing |

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
echo "OPENROUTER_API_KEY=your-key-here" > .env     # .env is git-ignored
.venv/bin/python database.py                         # create or reset the mock database
```

## Run the tests (no API key needed)

```bash
.venv/bin/python test_tools.py
.venv/bin/python test_agent.py
.venv/bin/python test_eval_runner.py
.venv/bin/python check_tasks.py
```

## Try the agent

```bash
.venv/bin/python agent_loop.py "Where is order 4521?"
.venv/bin/python eval_runner.py --agent loop --ids t01,t13 --search unhelpful
```

Model calls go to OpenRouter and use your key. Free models there are rate-limited, so the
runner waits and retries, and `--resume` finishes a run that was interrupted.

## The search switch

Real search tools often fail silently. `SEARCH_MODE=unhelpful` makes `search_orders` return
only a bare result (a misspelled name gives `count: 0` and nothing else) and removes the
advice from its description, so looping failures can happen for real. The default, `helpful`,
explains empty or mixed results to the agent.

## License

MIT. See `LICENSE`.
