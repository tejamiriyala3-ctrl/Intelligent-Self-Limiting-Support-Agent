# Support Agent with Loop Detection, Token Budgets and Human Escalation

A tool-using customer support agent that looks up and changes orders in a mock database,
being built together with the runtime controls production agents need: a step limit,
a per-task cost budget, repeated-call detection and hand-off to a human. Every control is
measured before and after on a fixed 50-task evaluation set.

**Status: work in progress.** Phases 1 to 3 are done: backend, agents, tracing, test set, eval
runner, a way to make the agent fail on purpose, and a recorded baseline (see
[`docs/baseline.md`](docs/baseline.md)). Phase 4 (the runtime controls) has started: the step
limit, the per-task cost budget, repeat detection and hand-off to a human are in. Each control
stops a task and sends the customer a polite message; the budget and repeat detection stop before
running the model's next tool calls, so no further action is taken (a refund is never repeated).
With escalation switched on, a stop also opens a "needs human" ticket (the customer's request, the
stop reason and the full trace) and the customer is told a person will follow up. It is off by
default, so the recorded baseline stays reproducible. The API and the final before/after results
table are still to come.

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
| `budget.py` | The reference price, and a per-task cost tracker with a budget |
| `repeats.py` | Counts identical (tool, arguments) calls in a task and flags a loop at a chosen limit |
| `tickets.py` | The "needs human" tickets table, saved when a control stops a task (`escalate=True`) |
| `eval_runner.py` | Runs the tasks and scores success, steps, tokens and cost (`--budget` sets a cost budget, `--repeat-limit` turns on repeat detection, `--escalate` opens tickets) |
| `keypool.py` | Spreads free-tier daily quota over several API keys and stops cleanly when it runs out |
| `find_loops.py` | Lists the stuck tasks of a run and saves the clearest traces |
| `compare.py` | Compares a no-controls run with a controls-on run (only if they are a fair pair) and writes `docs/results.md` |
| `docs/results.md`, `docs/results_tuned.md` | Before-vs-after results: a first guess (step limit 10, repeat 3, budget 3x), then the tuned setting (step limit 5, repeat 4, budget off) |
| `tune.py` | Tries many control settings by replaying the recorded baseline (free), and picks one with a rule fixed in advance |
| `make_baseline.py` | Records the "before" numbers from a finished run, and refuses incomplete or mixed-setup runs |
| `demo_live.py` | Runs a few tasks and narrates every step, so you can watch how a task is scored |
| `docs/before/` | A captured trace of the agent repeating a failing call (see below) |
| `docs/baseline.md`, `docs/baseline.json` | The recorded baseline: the agent before any controls |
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
.venv/bin/python test_keypool.py
.venv/bin/python test_find_loops.py
.venv/bin/python test_demo_live.py
.venv/bin/python test_make_baseline.py
.venv/bin/python test_budget.py
.venv/bin/python test_repeats.py
.venv/bin/python test_tickets.py
.venv/bin/python test_compare.py
.venv/bin/python test_tune.py
.venv/bin/python check_tasks.py
```

## Watch it work

```bash
.venv/bin/python demo_live.py --fake        # no API: a scripted model, including a SIMULATED loop
.venv/bin/python demo_live.py               # real model, two tasks, every step printed live
.venv/bin/python eval_runner.py --agent loop --ids t01,t13 --search unhelpful
.venv/bin/python find_loops.py <run name> --save 1
```

Model calls go to OpenRouter and use your key. Free models there are rate-limited (a daily
request cap per key, and busy providers), so the runner waits and retries, `--resume` finishes
an interrupted run, and it can move through several keys named `OPENROUTER_API_KEY_<anything>`
in `.env`. Check your provider's terms before pooling keys.

## The search switch

`SEARCH_MODE` changes how `search_orders` behaves, so failures can be made to happen for real:

| Mode | What `search_orders` does |
|---|---|
| `helpful` (default) | Explains empty or mixed results and advises the agent |
| `unhelpful` | Returns only the bare result (a misspelled name gives `count: 0`), with no advice in its description either |
| `outage` | Every search fails with "temporarily unavailable, please retry", like a real service outage. The other tools keep working |

## Early findings (work in progress, small samples, no controls yet)

- **Strong model, empty searches.** On all 50 tasks with the `unhelpful` search and no
  guards, the agent (Nemotron 550B, free tier) scored 90% (45/50), averaged 2.5 steps, and
  never got stuck: the most any call was repeated was twice. When a search found nothing it
  tried a shorter name or asked the customer. Four of the five misses come from the scoring
  rule being strict about the order of look-ups; one is the agent asking for confirmation
  before refunding.
- **Empty results did not make any model loop.** A 1.7B model on the misspelled-name tasks
  also coped, so an empty search alone is not a good way to create loops with current models.
- **A search outage does.** The strong model retried once and then told the customer
  (0 of 3 stuck). A 1.7B model (`liquid/lfm-3-1.7b:free`) repeated the identical search three
  to seven times before giving up. One captured trace is in `docs/before/t27.txt`.
- **The baseline.** On all 50 tasks with that 1.7B model, the `outage` search and no controls,
  **13 of 50 tasks (26%) got stuck**, averaging **3.18 steps** and **$0.000451 per task**
  (tokens at a fixed reference price, since the model is free). All 13 stuck tasks are among
  the 17 that need a name search. None reached the 25-step safety cap, and no task used more
  than 8 steps, so a step limit of 10 or 15 would not have changed anything here. Details,
  by-category numbers and how to reproduce it are in [`docs/baseline.md`](docs/baseline.md).
- **Caveat.** These "before" numbers come from a deliberately weak model under a simulated
  outage, chosen because it repeats calls. They show the failure the controls are meant to
  catch. They are not a claim about the stronger model.

## License

MIT. See `LICENSE`.
