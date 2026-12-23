# Support Agent with Runtime Controls: Loop Detection, Step Limits, Cost Budgets and Human Escalation

A customer-support agent that looks up and changes orders in a mock shop, wrapped in the controls a
production agent needs when a tool fails: a **step limit**, a **per-task cost budget**, **repeated-call
detection** and **hand-off to a human** (a "needs human" ticket). Every control was measured before and
after on a fixed 50-task test set, with a failure injected on purpose.

![The demo: a loop is caught and a ticket is opened](docs/demo/demo.gif)

*A real recording of the page running in Docker on a Mac ([mp4](docs/demo/demo.mp4), [script](DEMO.md)).*

## Live demo

**https://support-agent-bgne.onrender.com**

> **First load can take about a minute.** The demo runs on Render's free plan, which puts a service to sleep after 15 idle minutes and wakes it on the next visit. Please wait for the page.
>
> **No password needed:** replay any of the 50 recorded runs with the controls on or off (watch a loop being caught), the evaluation table, and the API docs (Swagger UI) at [`/docs`](https://support-agent-bgne.onrender.com/docs).
>
> **Password needed:** live chat with **your own questions**, and the ticket queue. The password protects the free model quota, and it is available on request (open an issue on this repository). Or [run it yourself](#run-it) with Docker and your own free key.
>
> **No time to wait?** The animation above and the screenshots in [`docs/screenshots/`](docs/screenshots/) were captured from the real page. A 27-second recording of the deployed page is in [`docs/demo/demo-render-replay.mp4`](docs/demo/demo-render-replay.mp4).

| A loop with the controls off | The same run, caught at step 4 | A real ticket opened for a person |
|---|---|---|
| [![controls off](docs/screenshots/01-loop-controls-off.png)](docs/screenshots/01-loop-controls-off.png) | [![caught](docs/screenshots/02-loop-caught-controls-on.png)](docs/screenshots/02-loop-caught-controls-on.png) | [![ticket](docs/screenshots/03-live-chat-ticket-opened.png)](docs/screenshots/03-live-chat-ticket-opened.png) |

## What the demo shop contains

To test with your own questions, it helps to know what the agent can look up. The shop is a made-up one in SQLite:
**20 orders (numbers 4510 to 4529)**, **7 delivered, 6 pending, 5 shipped and 2 cancelled**. The agent has four tools:
look up an order by number, search orders by customer name, issue a refund, and update a delivery address.
The data is reset before every chat, so refunds and address changes never carry over to the next visitor: try anything.

| Order | Customer | Amount | Status | Ships to |
|---|---|---|---|---|
| 4510 | John Smith | $59.99 | delivered | Austin, TX |
| 4511 | Jon Smith | $120.00 | pending | Denver, CO |
| 4512 | John Smyth | $35.50 | shipped | Portland, OR |
| 4513 | John Smith | $240.00 | pending | Austin, TX |
| 4514 | Maria Garcia | $89.95 | delivered | Miami, FL |
| 4515 | Maria Garcia-Lopez | $15.75 | pending | Tampa, FL |
| 4516 | Sara Chen | $199.00 | shipped | Seattle, WA |
| 4517 | Sarah Chen | $42.25 | delivered | Boston, MA |
| 4518 | David Okafor | $310.40 | pending | Chicago, IL |
| 4519 | Priya Patel | $75.00 | cancelled | San Jose, CA |
| 4520 | Ahmed Hassan | $150.00 | delivered | Columbus, OH |
| 4521 | Emily Johnson | $64.80 | delivered | Nashville, TN |
| 4522 | Lucas Martin | $27.99 | shipped | Phoenix, AZ |
| 4523 | Sofia Rossi | $510.00 | pending | Atlanta, GA |
| 4524 | Kenji Tanaka | $98.60 | delivered | Honolulu, HI |
| 4525 | Olivia Brown | $12.50 | cancelled | Omaha, NE |
| 4526 | Daniel Kim | $133.33 | shipped | Raleigh, NC |
| 4527 | Fatima Ali | $220.10 | pending | Detroit, MI |
| 4528 | Maria Garcia | $47.00 | shipped | Miami, FL |
| 4529 | Noah Williams | $86.40 | delivered | Reno, NV |

**Look-alike names, on purpose.** *John Smith* (4510, 4513), *Jon Smith* (4511) and *John Smyth* (4512); *Maria Garcia* (4514, 4528) and
*Maria Garcia-Lopez* (4515); *Sara Chen* (4516) and *Sarah Chen* (4517). They test whether the agent asks "which one?" before acting.

**The rules the shop enforces** (the agent cannot get around these):
- A **refund** is refused on a **cancelled** order, and for more than what is left to refund. Partial refunds are fine.
- An **address change** is allowed only on a **pending** order, and needs a full address (street, city and postcode).
- **Searching by name** matches part of a name and ignores capital letters. A name that is not in the table, or is spelled differently, finds nothing.

**Things to try**, with what the shop does (checked by running the tools; a small model may word its reply differently):

| Ask the agent | What the shop does |
|---|---|
| Where is order 4514? | Maria Garcia, $89.95, delivered, 301 Cedar Lane, Miami |
| Refund order 4519. | Refused: the order is cancelled |
| Refund $100 on order 4521. | Refused: only $64.80 is left to refund |
| Refund order 4521. | Works (full $64.80); asking again is refused, nothing is left |
| Change the address on order 4512 to 7 Forest Road, Portland, OR 97206. | Refused: it is already shipped |
| Change the address on order 4511 to 5 Main St, Reno, NV 89501. | Works: the order is pending |
| I'm Smith, where is my order? | Three orders match, from two customers, so a careful agent asks which one |
| Find the orders for Jon Smyth. | Nothing found: the shop has "John Smyth" and "Jon Smith", not "Jon Smyth" |
| Refund order 9999. | Refused: there is no such order |
| Set the search tool to **Down (outage)**, then ask for any customer by name | Every search fails. A weak model keeps retrying until repeat detection stops it and opens a ticket |

## The result, in one paragraph

With the order-search tool down, a weak 1.7B model repeated the same failing search in **26% of tasks (13 of 50)**
and nothing stopped it. With the tuned controls, **stuck tasks left with no ticket fell from 26% to 12%**,
**cost per task fell 16%**, and the longest run fell from 8 steps to 4. The price: **success fell from 80% to
74%**, because a task a control stops counts as a failure even when the agent would have recovered by itself.
A stricter setting caught every loop (0% left unhandled, 25% cheaper) but cost 22 points of success (58%).
There is no free setting, and the table below shows the trade.

> **A note on the "stuck rate."** The stuck rate itself stays at 26%, because a loop the controls catch is
> still a loop. What the controls change is how many stuck tasks end with nothing for the customer, and how
> much is spent on them. This README reports that, not a stuck rate that "fell".

| Measured on the same 50 tasks | No controls | Tuned (step limit 5, repeat 4) | First guess (step limit 10, repeat 3, budget 3x) |
|---|---|---|---|
| Stuck tasks (the agent looped) | 13 (26%) | 13 (26%) | 16 (32%) |
| **Stuck and left unhandled (no ticket)** | **13 (26%)** | **6 (12%)** | **0 (0%)** |
| Tickets opened for a human | 0 | 7 | 16 |
| Average steps per task | 3.18 | 2.84 | 2.60 |
| **Average cost per task** | $0.000451 | $0.000377 (-16%) | $0.000338 (-25%) |
| Longest run (steps) | 8 | 4 | 4 |
| **Success rate** | 80% | 74% | 58% |

Full tables: [`docs/results_tuned.md`](docs/results_tuned.md), [`docs/results.md`](docs/results.md),
[`docs/baseline.md`](docs/baseline.md), [`docs/tuning.md`](docs/tuning.md).

## How I evaluated it

*(A summary. The method, in the order it happened.)*

1. **A fixed test.** 50 tasks across six categories (easy, multi-step, wrong order id, ambiguous name,
   misspelled name, refuse), a mock shop of 20 fixed orders reset before every task, and a judge that checks
   the right tools were called in order and the right changes (refunds, address updates) were made.
2. **A failure that really loops.** Empty search results did not make any model loop: the strong model coped
   by trying a shorter name or asking the customer. So I added an `outage` mode (every search fails with
   "temporarily unavailable, please retry"). The strong model retried once and told the customer. A weak 1.7B
   model (`liquid/lfm-3-1.7b:free`) repeated the identical search 3 to 7 times. I chose it because it fails
   realistically, and say so. Loops were not faked.
3. **A baseline before any control.** All 50 tasks, no controls: 26% stuck (hit the step cap, or made the same
   call 3 or more times), 3.18 steps, $0.000451 per task (tokens at a fixed reference price, since the model
   is free), 80% success. A recorder refuses to save a baseline from an incomplete, errored or mixed-setup run.
4. **Four controls, each tested offline.** A scripted fake model checks every stop path in both agent
   versions (a plain loop and a LangGraph graph): the control stops before running the model's next tool
   calls, so a refund is never repeated, and a final reply is never cut off.
5. **A first guess, measured.** Step limit 10, repeat limit 3, budget 3x the average, escalation on: 0%
   unhandled but only 58% success. So the first guess was too tight.
6. **Tuning with data, not by hand.** Re-running every setting live would take about 450 tasks against a
   free quota of about 200 requests a day. Instead the recorded baseline was **replayed through the real agent
   code** under each setting (free, and a no-controls replay reproduced all 50 recorded runs exactly). The rule
   for choosing was written down before looking at any numbers, and applied to the odd-numbered tasks only.
   The result was then checked on the even-numbered tasks. It chose step limit 5, repeat limit 4, budget off.
7. **A live confirmation.** One real run of the chosen setting on all 50 tasks gave the "tuned" column above.
   The replay predicted about 15% saved; the live run saved 16%.

**What I learned from it**
- The cost budget never helped at the project's suggested 3x or 5x, because the loops are short (the longest
  baseline run was 8 steps). Only repeat detection did the work.
- The held-out check was less flattering than the selection: the chosen setting lost 0 of 20 passing tasks on the
  odd tasks but 3 of 20 on the even ones. That is the overfitting the split was meant to show.
- Every setting that saves real money also cuts off some tasks that would have recovered on their own.

**Limits**
- One weak model and one failure type. The model is not fully repeatable: a few tasks changed between runs with
  no control involved.
- The settings were tuned on the same 50 tasks they are reported on, so they may look better here than on new ones.
- The success rate mostly measures "did the agent finish without being stopped". It cannot see that a ticket may
  be a better outcome for the customer than the agent's own reply.

## The four controls

| Control | What it does | Tuned setting |
|---|---|---|
| Step limit | Stops after N model calls with a polite fallback message, never a crash | 5 |
| Cost budget | Counts tokens on every call, converts to cost, stops before running more tools once the task crosses its budget | off (no setting paid for itself) |
| Repeat detection | Stops when the same tool call (same arguments) is asked for N times, **before** that call runs | 4 |
| Escalation | Opens a "needs human" ticket (customer's message, stop reason, full trace) and tells the customer a person will follow up, but only if the ticket was actually saved | on |

## The web service and API

One FastAPI app serves the page and the API (plain-loop agent, tuned controls, escalation on).

| Endpoint | What it does |
|---|---|
| `POST /v1/chat` | `{"message": "...", "search": "helpful" or "outage", "controls": true}` returns the reply, `stop_reason`, steps, cost, `ticket_id` and the full trace. Uses model quota. |
| `GET /v1/tickets` | The human queue. `GET /v1/tickets/{id}` adds the full trace. |
| `POST /v1/replay` | Replays a recorded run through the real agent, controls on or off. Uses **no model**, so it is open to everyone. |
| `GET /v1/replay/tasks`, `GET /v1/results`, `GET /health` | The recorded runs, the evaluation numbers, and the service status |

```bash
curl -s -X POST localhost:8000/v1/chat -H 'content-type: application/json' \
     -H 'X-App-Password: <your password>' \
     -d '{"message":"Find the orders for Lucas Martin.","search":"outage","controls":true}'
```

`APP_PASSWORD` (optional) protects chat and tickets. Chat is rate limited per visitor and capped per day for
everyone together, so a public page cannot use up a free key in a minute. The ticket queue is a demo:
**nobody staffs it**.

## Run it

```bash
# Docker (one command), then open http://127.0.0.1:8000
docker compose up --build

# or locally
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
echo "OPENROUTER_API_KEY=your-key-here" > .env        # .env is git-ignored
.venv/bin/uvicorn api:app --port 8000
```

Without a key the page still starts: live chat is off, the recorded replay works. Deploying to Render
(free plan) is described, with its limits, in [DEPLOY.md](DEPLOY.md).

## Run the tests (no API key needed, nothing is billed)

```bash
for t in test_tools test_agent test_eval_runner test_keypool test_find_loops test_demo_live \
         test_make_baseline test_budget test_repeats test_tickets test_compare test_tune test_api; do
  .venv/bin/python $t.py
done
.venv/bin/python check_tasks.py
```

## What is here

| File | What it does |
|---|---|
| `database.py`, `tools.py`, `tool_schemas.py` | The mock shop (20 fixed orders, look-alike names) and the four tools: `get_order`, `search_orders`, `refund`, `update_address` |
| `config.py` | The `SEARCH_MODE` switch, and a per-request override for the web service |
| `llm.py` | Model settings (OpenRouter, OpenAI-compatible API) and the fallback and escalation messages |
| `agent_loop.py`, `agent_graph.py` | The agent as a plain loop, and the same agent as a LangGraph graph |
| `budget.py`, `repeats.py`, `tickets.py` | The cost tracker, the repeat tracker and the tickets table |
| `tracing.py` | Records every model and tool call and prints it as readable text |
| `tasks.jsonl`, `check_tasks.py` | The 50-task evaluation set and its validator |
| `eval_runner.py`, `keypool.py` | Runs and scores the tasks (retries, resume, several free keys) |
| `find_loops.py`, `make_baseline.py`, `compare.py`, `tune.py` | Find loops, record the baseline, compare before and after, tune the settings by replay |
| `api.py`, `static/index.html`, `demo_data/` | The web service, its page, and the recorded runs it replays |
| `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `render.yaml` | The image (built from an allowlist, so no secrets), Compose, and the Render Blueprint |
| `demo_live.py` | Narrates a few tasks step by step in the terminal (`--fake` needs no API) |
| `docs/` | Baseline, results, tuning tables, a captured loop trace, screenshots and the demo recording |
| `DEPLOY.md`, `DEMO.md` | Deploying to Render, and the demo script |

## The search switch

`SEARCH_MODE` changes how `search_orders` behaves, so failures can be made to happen for real:

| Mode | What `search_orders` does |
|---|---|
| `helpful` (default) | Explains empty or mixed results and advises the agent |
| `unhelpful` | Returns only the bare result (a misspelled name gives `count: 0`) |
| `outage` | Every search fails with "temporarily unavailable, please retry". The other tools keep working |

A captured trace of the weak model repeating a failing search six times is in
[`docs/before/t27.txt`](docs/before/t27.txt).

Model calls go to OpenRouter and use your key. Free models there are rate-limited, so the eval runner waits
and retries, `--resume` finishes an interrupted run, and it can move through several keys named
`OPENROUTER_API_KEY_<anything>` in `.env`. Check your provider's terms before pooling keys.

## License

MIT. See `LICENSE`.
