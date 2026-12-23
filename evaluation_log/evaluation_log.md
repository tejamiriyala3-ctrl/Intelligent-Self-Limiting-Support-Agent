# Evaluation Log — Customer Support Agent (Project 3)

A running record of **how the agent was evaluated**, step by step: what was tested, under what conditions, what was found, and what is recorded versus calculated. It starts at Phase 3, Step 2 and gets a new section each time an evaluation step is completed.

Labels used below:
- **Recorded** = a value read straight from a saved result file (`results/…`, `docs/baseline.json`).
- **Calculated** = worked out afterwards from recorded data (an estimate, not a measurement).
- **Offline test** = run with a scripted fake model; nothing was billed and it says nothing about how a real model behaves.

---

## Table of Contents

- [How I evaluated the agent (interview answers)](#how-i-evaluated-the-agent-interview-answers)
- [Phase 3, Step 2: Capture the Loops](#phase-3-step-2-capture-the-loops)
- [Phase 3, Step 3: Record the Baseline](#phase-3-step-3-record-the-baseline)
- [Phase 4, Step 1: Add a Step Limit](#phase-4-step-1-add-a-step-limit)
- [Phase 4, Step 2: Add a Cost Budget](#phase-4-step-2-add-a-cost-budget)
- [Phase 4, Step 3: Detect Repeats](#phase-4-step-3-detect-repeats)
- [Phase 4, Step 4: Escalate to a Human](#phase-4-step-4-escalate-to-a-human)
- [Phase 5, Step 1: Measure Before vs After](#phase-5-step-1-measure-before-vs-after)
- [Phase 5, Step 2: Tune the Thresholds](#phase-5-step-2-tune-the-thresholds)
- [Phase 5, Step 3 and Phase 6: API, Front End, Docker, Demo](#phase-5-step-3-and-phase-6-api-front-end-docker-demo)
- [Related project: how the Hybrid RAG "I don't know" refusal was measured](#related-project-how-the-hybrid-rag-i-dont-know-refusal-was-measured)

---

## How I evaluated the agent (interview answers)

### Where the evaluation machinery came from
- The evaluation machinery was built in **Phase 2**: the 50-task test set and its checker (Step 2) and the eval runner with its judge (Step 4).
- **Phase 3** used that machinery: Step 1 made search fail, Step 2 captured real loops, Step 3 recorded the baseline.
- **Phase 4** added the four controls, tested offline.
- **Phase 5, Step 1** re-runs the 50 tasks with the controls on and compares with the baseline.

### The method in one line
Fixed test set, fixed conditions, change one thing, compare before and after.
- 50 tasks across 6 categories: easy, multi_step, wrong_id, ambiguous, misspelled, refuse.
- The database is reset before every task, so each run starts from the same data.
- Same model, same failure mode and same step cap in both the before and after runs. Only the controls differ.
- The baseline recorder refuses incomplete, errored or mixed-setup runs, so an unfair comparison cannot be recorded by accident.

### How failure was made to happen honestly
- A strong model coped with an unhelpful search tool (it tried a shorter name or asked the customer), so loops were **not faked**.
- I added an `outage` mode, where every `search_orders` call returns `service_unavailable … Please retry.` and the other tools keep working.
- I used a weak 1.7B model (`liquid/lfm-3-1.7b:free`) that repeats itself under that failure. I chose it for that reason and say so openly.

### The metrics
- **Stuck rate:** the task hit the step cap, **or** made the same call (same tool, same arguments) 3 or more times.
- **Average steps per task.**
- **Average cost per task:** tokens times a fixed reference price ($0.10 per million input tokens, $0.50 per million output tokens), because the models were free.
- **Success rate:** a judge checks the expected tools were called in order, and that the changes made (refunds, address updates) match what was expected.

### The baseline numbers (recorded)
50 of 50 tasks completed, 0 errors. **26% stuck (13 tasks), 3.18 average steps, $0.000451 average cost per task, $0.0226 total, 80% success.** All 13 stuck tasks needed the broken search tool. Stuck tasks cost about twice as much as normal ones.

### The four controls
Step limit, cost budget, repeat detection, human escalation (a "needs human" ticket).

### The settings I chose (Phase 5, Step 2; chosen by replay, confirmed by one live run)
Step limit 5, repeat limit 4, cost budget off. Chosen by a rule written before looking at the numbers, on the odd-numbered tasks, then checked on the even-numbered tasks. Live result on all 50 tasks: cost -16%, stuck-and-unhandled tasks 26% to 12%, success 80% to 74%. Details in the Phase 5, Step 2 section.

### Caveats to say out loud
- It is one weak model and one failure type.
- Tuning thresholds on the same 50 tasks flatters the results (overfitting).
- A task caught by a control still counts as stuck, because the agent really did get stuck. The honest headline is "stuck and left unhandled", not a bare stuck rate.
- Success rate is not a clean measure of loops: several failures are wrong tool order, not looping.

### What I can and cannot claim
- **Can claim now:** the baseline, and that the four controls work (offline-tested).
- **Cannot claim yet:** a measured reduction. That needs Phase 5, Step 1 to be run.

---

## Phase 3, Step 2: Capture the Loops

**Project step:** "Run your 50 tasks and save a few traces where the agent loops."

### What we evaluated
Whether the agent ever loops on the 50 tasks, and what a real loop looks like.

### Background
Phase 3, Step 1 added the unhelpful search mode (`SEARCH_MODE=unhelpful`: search returns a bare "no results").

### Setup and findings
1. **Strong model, unhelpful search, all 50 tasks, no controls** (`nvidia/nemotron-3-ultra-550b-a55b:free`). Recorded: **90% success, 0% stuck, 2.54 average steps, $0.000390 average cost.** The model coped with empty searches, so there was no loop to capture.
2. **A weak 1.7B model, unhelpful search.** It also coped on the misspelled tasks. Still no real loops.
3. **New failure type: `outage` mode.** Every search returns `service_unavailable … Please retry.`
   - The strong model retried once and then told the customer (0 of 3 tasks stuck).
   - The weak 1.7B model **repeated the identical search 3 to 7 times.**
4. **Captured evidence:** task t27, where the weak model called `search_orders("Lucas Martin")` 6 times. Saved as `docs/before/t27.json` and `t27.txt`.

### Tools and tooling built for this step
- `find_loops.py` lists stuck tasks worst-first and saves their traces.
- `keypool.py` spreads the free-tier daily quota (50 requests per key per day) over several API keys.
- `demo_live.py` narrates a run step by step.
- The eval runner got retries (for provider "busy" errors), `--resume` and `--max-steps`.

### Honest notes
- A partial weak-model run on the search-dependent tasks was not used as the baseline. The official baseline is the full 50-task run in Step 3.
- Free-tier provider errors (429 "Provider returned error") were provider congestion, not the daily cap. The runner now retries them, and counts them as errors, not agent failures.
- Loops were not faked. The failure was changed, and a model that really repeats itself was chosen.

---

## Phase 3, Step 3: Record the Baseline

**Project step:** "Measure stuck rate, average steps per task, and average cost per task."

### What we evaluated
The agent **before any safety controls**: the "before" picture.

### Setup (recorded in `docs/baseline.json`, run `baseline_weak_outage`, code version `4185eea`, dated 2026-12-20)
- Model: `liquid/lfm-3-1.7b:free`
- Failure mode: `outage`
- Step cap: 25 (a safety net only)
- Controls: none
- Tasks: all 50 of `tasks.jsonl`

### Results (recorded)
| Measure | Value |
|---|---|
| Tasks completed | 50 of 50, 0 errors |
| Stuck | 13 tasks (26%) |
| Hit the step cap | 0 |
| Average steps | 3.18 |
| Average cost | $0.000451186 |
| Total cost | $0.0225593 |
| Success rate | 80% (40 of 50; the count of 40 is calculated from the rows) |
| Most repeats of one identical call | 7 |

Per category, stuck rate: misspelled 80%, ambiguous 67%, multi_step 25%, easy 13%, wrong_id 0%, refuse 0%.

The 13 stuck tasks: t10, t11, t19, t23, t27, t36, t38, t40, t41, t42, t43, t44, t46. All are among the 17 tasks that need `search_orders`.

### Calculated from the recorded rows
- Stuck tasks cost about $0.000746 on average versus about $0.000347 for normal tasks.
- The costliest task was t46 at $0.001295, about 2.9 times the average.

### Why this baseline can be trusted
`make_baseline.py` refuses to record a run that is incomplete, has errors, or mixes models, modes or step caps. This run passed all three checks.

### Honest notes
- The 80% success rate is not a clean "loop" measure: failures such as t17, t20, t24, t26 (wrong tool order or a missing step) and t30 (skipped a lookup) are weak-model mistakes, not loops.
- The baseline rows were written before the repeat-limit, budget and escalation options existed, so those fields are missing and must be read as "off".

---

## Phase 4, Step 1: Add a Step Limit

**Project step:** "Cap the agent at, say, 10 iterations … stop with a polite fallback message, not a crash."

### What we evaluated
That a stuck task is stopped at a set number of steps, with a polite reply, in **both** agents (plain loop and LangGraph).

### How it was evaluated
**Offline tests** with a scripted fake model. No real model was run for this step.
- The run stops at exactly the limit and sets `stop_reason="step_limit"`.
- The customer gets the fallback message, which makes no promise and does not claim that nothing changed.
- A task that finishes exactly at the limit is **not** cut off.
- Both versions give identical results at several limits (the graph's recursion limit is twice the step limit, because each round runs two nodes).
- The trace marks the run as stopped by the step limit.

### Calculated from the baseline traces (not a new run)
Limits of 10 or 15 would have changed nothing, because the longest baseline task used 8 steps. A limit of 5 would have touched 6 tasks.

### Honest notes
A step limit alone is a blunt tool: it only reacts once a task is already long.

---

## Phase 4, Step 2: Add a Cost Budget

**Project step:** "Count input and output tokens on every LLM call and convert them to cost. Stop when one task crosses its budget."

### What we evaluated
That a task is stopped once its running cost goes over a budget, **before** the model's next tool calls are run.

### How it was evaluated
**Offline tests** with a fake model, plus two live demos.
- Offline: the budget stops the task once crossed (strictly more than the budget); exactly at the budget is not over; cost can overshoot by at most one model call; both versions behave the same at every budget; a final reply is never cut off; a refund requested on the call that crosses the budget is **not** made.
- Live demos (weak model, task t36, budgets $0.000677 and $0.0004): **the budget did not stop the run**, because the model answered by itself first. This was reported honestly. The unit tests and the fake demo are what prove the stop works.

### How the baseline is used to choose the budget (and why)
- **Why the baseline, not a guess:** the project document says to pick the budget "from your baseline runs (e.g. 3× the average task cost)". A budget picked without data is arbitrary. The baseline tells us what a normal task costs and what a stuck one costs, so the budget can sit between them.
- **What the baseline shows (recorded numbers, one calculated split):**
  - Average cost over all 50 tasks: $0.000451 (recorded).
  - Stuck tasks average about $0.000746; normal tasks average about $0.000347 (calculated from the rows).
  - The costliest *normal* task is t18 at $0.000631 (recorded). Any budget below that would stop a good task by mistake.
  - The costliest task overall is t46 (stuck) at $0.001295, about 2.9 times the overall average (recorded and calculated).
- **The trade-off:** too tight a budget stops good tasks (they get escalated for nothing); too loose a budget lets loops burn money. The choice is a line somewhere between the costliest good task and the stuck tasks.
- **Why the project document's 3 times the average does nothing here:** 3 times $0.000451 is about $0.001353, which is above even the costliest task ($0.001295). It would have stopped none of the 13 stuck tasks. Our stuck tasks are short (at most 8 steps), so they never get expensive enough to reach it.
- **What Phase 5, Step 2 will do:** compare 2, 3 and 5 times the average from the project document, plus 1.5 times, which this baseline suggests is more useful. Pick the one with the best balance and say why.

### Calculated from the baseline (budget candidates)
| Budget | Stuck tasks stopped | Good tasks stopped |
|---|---|---|
| 1.5 times the average ($0.000677) | 6 of 13 | 0 of 37 (about 7.8% of cost saved, estimated) |
| 2 times the average | 3 | 0 |
| 3 times the average (the project document's example) | 0 | 0 |
| Just above the costliest good task ($0.000637) | 7 of 13 | 0 (about 8.9% saved, estimated) |

### Honest notes
- "Average" can mean the overall average or the not-stuck average ($0.000347). The choice changes every budget.
- These were tuned on the same 50 tasks (overfitting risk), with one weak model and one failure.

---

## Phase 4, Step 3: Detect Repeats

**Project step:** "Keep a list of (tool_name, arguments) the agent has called. If the exact same call appears again, treat it as a loop."

### What we evaluated
That the same call (same tool, same arguments) is refused on its Nth request, before it runs, in both agents.

### How it was evaluated
**Offline tests** (9 repeat-tracker tests and 9 agent tests) plus a fake demo.
- With a limit of 3, the 1st and 2nd calls run and the 3rd is refused; the stop is `stop_reason="repeat"`.
- Different arguments are not repeats; the same arguments on a different tool are not repeats; calls in between do not reset the count; argument order does not matter.
- A repeated refund is not made a second time (the trace shows one tool run, not two).
- A final reply is never cut off, and the budget takes priority when both would stop the run.

### Calculated by replaying the 50 baseline traces (estimate, not a run)
| Stop on the Nth identical call | Stuck tasks stopped | Good tasks stopped by mistake | Cost saved |
|---|---|---|---|
| 2nd | 13 of 13 | 3 (t12, t37, t45) | about 34% |
| 3rd | 13 of 13 | 0 | about 25% |

### The decision that shapes later results
A task stopped by repeat detection has only 2 identical calls on record (the 3rd was refused). It is **still counted as stuck**, with its repeat count set to the limit. So the stuck rate will not fall after the controls. What falls is wasted steps and cost, and tasks become tickets.

### Honest notes
A limit of 3 matches the "stuck" definition, so it flatters detection. The strong model retried an identical call once, so a limit of 2 would wrongly stop that legitimate retry.

---

## Phase 4, Step 4: Escalate to a Human

**Project step:** "Create a 'needs human' ticket with the conversation and the trace, and tell the user someone will follow up."

### What we evaluated
That every stop reason (step limit, budget, repeat) opens exactly one ticket, and that a normal reply opens none.

### How it was evaluated
**Offline tests** (6 ticket tests plus agent, eval-runner and demo tests) and a fake demo.
- Each stop reason opens one ticket, with the customer's message, the stop reason, status `open` and the trace.
- Both versions make the same ticket and the same reply.
- If the ticket cannot be saved, the customer gets the plain fallback message, with no ticket number and no promise of a follow-up.
- Resetting the shop data between tasks does not delete tickets.
- Escalation is **off by default**, so the baseline stays reproducible.

### Honest notes
- A stopped task still fails the judge. Escalation makes a failure safe; it does not turn it into a pass.
- The agent cannot escalate on its own. Only the three controls open tickets.
- Test totals at this point: **157 offline tests** across the project, plus the task-set checker ("OK: 50 tasks").

---

## Phase 5, Step 1: Measure Before vs After

**Project step:** "Re-run the 50 tasks and compare stuck rate, average steps, and average cost against the baseline."

### Setup (recorded in `results/after_all_controls/` and `docs/results.json`; run on 2026-12-23, code version `b6b9f88`)
| | BEFORE (`baseline_weak_outage`) | AFTER (`after_all_controls`) |
|---|---|---|
| Model | `liquid/lfm-3-1.7b:free` | same |
| Failure mode | `outage` | same |
| Tasks | all 50 | all 50 |
| Agent | plain loop | plain loop |
| Step limit | 25 (safety net only) | **10** |
| Cost budget | off | **$0.001354** (3 times the baseline average) |
| Repeat limit | off | **3** |
| Escalation | off | **on** |

Both runs were complete (50 of 50, 0 errors). `compare.py` checked this and refused unfair pairs, so only the controls differ.

### Results (recorded unless marked)
| Measure | Before | After | Change (calculated) |
|---|---|---|---|
| Stuck tasks (the agent looped) | 13 (26%) | 16 (32%) | +3 tasks |
| **Stuck and left unhandled (no ticket)** | **13 (26%)** | **0 (0%)** | -13 |
| Average steps per task | 3.18 | 2.60 | -18% |
| Average cost per task | $0.000451 | $0.000338 | **-25%** |
| Total cost, 50 tasks | $0.022559 | $0.016910 | -25% |
| Cost spent on the stuck tasks | $0.009704 | $0.004975 | -49% (but see note 2) |
| Average steps of a stuck task | 5.31 | 3.00 | -43% (but see note 2) |
| Longest run (steps) | 8 | 4 | |
| Most repeats of one identical call | 7 | 3 | |
| Tickets opened for a human | 0 | 16 | |
| Success rate | 80% (40) | **58% (29)** | **-22 points** |

Tasks stopped by a control in the AFTER run: **repeat detection 16, step limit 0, cost budget 0.**

By category, stuck before > after: ambiguous 4 > 6, misspelled 4 > 5, multi_step 3 > 3, easy 2 > 2, refuse 0 > 0, wrong_id 0 > 0. Passed before > after: ambiguous 4 > 0, misspelled 5 > 0, easy 15 > 13, multi_step 5 > 5, refuse 4 > 4, wrong_id 7 > 7.

### What the results mean (the honest reading)
1. **The win:** every one of the 16 loops now ends in a ticket for a person. The share of tasks that were stuck and left with nothing went from 26% to 0%. Cost fell 25% and the worst run fell from 8 steps to 4.
2. **The stuck rate did not fall (26% to 32%), by design.** A task a control catches still counts as stuck. The 3 extra stuck tasks (t37, t39, t45) are most likely the model behaving differently this run, since a repeat stop means the same call was asked for 3 times. The "stuck tasks cost" and "stuck steps" rows compare 13 tasks before with 16 after, so treat them as indicative only.
3. **The cost of the controls: success fell 22 points.** Eight tasks that were stuck in the baseline (t10, t11, t36, t38, t42, t43, t44, t46) repeated the failing search 3 to 7 times and then **recovered by themselves**, telling the customer the search service was down and asking for an order number (I read the final replies of t10, t36, t42, t44 and t46 to confirm). Repeat detection at 3 cuts those short and hands them to a person, and the judge counts a stopped task as a fail.
   - Pass count: 40, minus the 8 above, minus t37, t39 and t45, minus t35, plus t30 = 29 (calculated).
   - So the controls trade "the model sometimes recovers by itself" for "a person always hears about it".
4. **Only repeat detection did anything.** No task reached the step limit of 10 (the longest had 4 steps), and none crossed $0.001354. Those two settings were too loose to matter at this setting.
5. **Run-to-run noise exists.** t35 (wrong_id) failed this time because the model called `update_address` instead of `get_order`, and t30 passed this time for the opposite reason. Neither involved a control.

### Honest limits
- One run each, one weak model, one failure type. The model is not fully repeatable.
- The settings were chosen from this same baseline, so they may look better here than on new tasks.
- The success rate here mostly measures "did the agent finish without being stopped", not whether the customer was helped. A ticket may be a better outcome than the agent's own reply, and the judge cannot see that.

### What this means for Phase 5, Step 2 (tuning)
- A repeat limit of 4 or 5 might keep the recoveries while still catching real loops; the baseline's longest repeat was 7.
- A tighter step limit (5) and budget (1.5 times the average) are the only settings that could add anything beyond repeat detection.
- Escalation should probably be judged separately from "pass", for example by counting a ticket for a task that was stuck as handled.

### Files produced
`results/after_all_controls/` (rows, traces, summary), `docs/results.json`, `docs/results.md` (full tables, including every task that changed), `compare.py` and `test_compare.py` (17 offline tests).

---

## Phase 5, Step 2: Tune the Thresholds

**Project step:** "Try step limits of 5, 10, and 15 and budgets of 2×, 3×, and 5×. Too tight and good tasks get escalated; too loose and loops burn money. Report the setting you chose and why."

### Status
- **Replay tuning: complete** (estimates, nothing run live).
- **Live confirmation run: complete, all 50 tasks, 0 errors.** It ran over three sessions because the free quota kept running out, and finished once t50 ran on a fresh key. All rows used the same setup (the runner stamps each row).
- **Official comparison:** `compare.py` accepted the pair (`baseline_weak_outage` vs `after_tuned`), saved as `docs/results_tuned.md` and `docs/results_tuned.json`. Step 1's comparison stays in `docs/results.md`.

### What we evaluated
Which threshold values for the step limit, cost budget and repeat limit give the best trade-off between saving cost and cutting off tasks that would have recovered by themselves.

### Why replay instead of live runs
The document's sweep is about 9 settings, and each is a full 50-task run: roughly 450 live tasks, or about 1,300 model requests. The four free keys give about 200 requests a day. So the baseline's recorded traces were **replayed through the real agent loop** with a stand-in model that says exactly what the baseline's model said, with one control switched on. The real code decides when to stop, so no rule is re-implemented by hand. This costs nothing and takes seconds.

### How it was checked
- **Trust check (recorded):** a replay with no controls reproduced all 50 recorded baseline runs exactly (steps, cost, tools called, pass or fail). The tool refuses to write results if this check fails.
- **18 offline tests** in `test_tune.py`: replay fidelity, each control stopping at the right call, fresh data for every replay, the decision rule, odd/even split, and the report text.

### The decision rule (fixed in `tune.py` before looking at any numbers)
For each control separately, using only the odd-numbered tasks: a setting qualifies if it stops at most 5% (rounded down) of the tasks that passed in the baseline AND saves at least 5% of cost. Of those, pick the biggest saving (a tie goes to the looser setting). If none qualifies, the control stays off. The chosen settings are then combined and checked on the even-numbered tasks, which played no part in choosing.

### Results of the sweep (calculated by replay, all 50 tasks)
| Control | Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Cost saved |
|---|---|---|---|---|---|
| Step limit | 5 | 6 | 6 of 13 | 3 of 40 | 10% |
| Step limit | 10 | 0 | 0 | 0 | 0% |
| Step limit | 15 | 0 | 0 | 0 | 0% |
| Cost budget | 1.5x avg ($0.000677) | 3 | 3 | 2 | 5% |
| Cost budget | 2x avg ($0.000902) | 1 | 1 | 1 | 1% |
| Cost budget | 3x avg ($0.001354) | 0 | 0 | 0 | 0% |
| Cost budget | 5x avg ($0.002256) | 0 | 0 | 0 | 0% |
| Repeat limit | stop at call 2 | 16 | 13 | 11 | 34% |
| Repeat limit | stop at call 3 | 13 | 13 | 8 | 25% |
| Repeat limit | stop at call 4 | 7 | 7 | 3 | 15% |
| Repeat limit | stop at call 5 | 6 | 6 | 3 | 10% |

The 1.5x budget and the repeat-limit sweep are my additions to the project document's list. The document's 3x and 5x budgets never trigger, because the baseline's loops are short (the longest run was 8 steps).

### What the rule chose
- **Step limit: 5.**
- **Cost budget: off.** No budget met the rule, so on this data the budget does not pay for itself.
- **Repeat limit: 4.**

### Checking the choice on tasks not used for choosing (calculated by replay)
| Half | Tasks stopped | Passing tasks stopped | Cost saved |
|---|---|---|---|
| Selection half (odd tasks) | 4 | **0 of 20** | 15% |
| Held-out half (even tasks) | 3 | **3 of 20** | 16% |
| All 50 | 7 | 3 of 40 | 15% |

**This is the overfitting showing up:** on the tasks used to choose, the setting lost no passes, but on the held-out tasks it lost 3 of 20. The saving held (about 15% on both halves), but "this costs no passes" did not.

### Live confirmation (recorded; all 50 tasks; official `compare.py` output)
Setting: step limit 5, repeat limit 4, budget off, escalation on. Same 50 tasks, model and failure as the baseline.

| Measure | Before | After (tuned) | Step 1's first guess (for comparison) |
|---|---|---|---|
| Stuck tasks (the agent looped) | 13 (26%) | 13 (26%) | 16 (32%) |
| **Stuck and left unhandled (no ticket)** | 13 (26%) | **6 (12%)** | 0 (0%) |
| Tickets opened | 0 | 7 | 16 |
| Average steps | 3.18 | 2.84 (-11%) | 2.60 (-18%) |
| **Average cost per task** | $0.000451 | $0.000377 (**-16%**) | $0.000338 (-25%) |
| Total cost | $0.022559 | $0.018867 | $0.016910 |
| Cost spent on the stuck tasks | $0.009704 | $0.005986 (-38%) | $0.004975 (-49%) |
| Longest run | 8 steps | 4 steps | 4 steps |
| Most repeats of one identical call | 7 | 4 | 3 |
| **Success rate** | 80% | **74%** (-6 points) | 58% (-22 points) |

- **Tasks stopped by a control:** repeat detection 7, step limit 0, budget off. The step limit of 5 never triggered live, because the repeat limit of 4 stops a loop at step 4 first. (The replay predicted the step limit would stop 6 baseline tasks when used alone; with both on, repeat detection acts first.)
- **6 stuck tasks got no ticket:** they repeated a call only 3 times and then finished by themselves, so a limit of 4 lets them through. A limit of 3 would have caught them, at the price of more lost passes.
- **Lost passes caused by the controls:** t36 and t44 looped in the baseline, recovered by themselves and passed, and are now stopped.
- **Run-to-run noise, not the controls:** t12 was stopped because the model repeated a call 4 times this run (the baseline did it twice, and the replay predicted no stop); t39 became stuck without a stop; t48 failed by calling `update_address` instead of `get_order`; t30 passed this time; t11 and t38 were no longer stuck.
- **Replay vs live:** the replay predicted about 15% saved; live saved 16%. The replay predicted 3 of 40 passing tasks stopped; live, 3 passing tasks were stopped (t12, t36, t44), though t12 was noise rather than a replay-predicted stop. Close, but the replay could not foresee t12.

### Honest conclusions
- **No setting is free.** Every setting that saves real money cuts off some tasks that would have recovered on their own. Repeat limit 2 saves 34% (replay) and costs 11 of 40 passing tasks; limit 5 saves 10% and costs 3.
- **Only repeat detection (and a tight step limit) do anything on this data.** The cost budget never helps at the project document's multiples, because the loops are short.
- **The tuned setting is the gentler trade-off.** Compared with step 1's first guess it keeps 16 more points of success (74% vs 58%) and saves less (16% vs 25%), but leaves 6 stuck tasks without a ticket (vs 0).
- **A reasonable way to describe the choice:** "I tuned on a replay of the baseline, held half the tasks back, and chose repeat limit 4 and step limit 5 with the budget off. It cut cost 16% and turned half of the unhandled stuck tasks into tickets, for a 6-point drop in success. A stricter limit of 3 catches all of them but costs 22 points."
- **Escalation still gives the main benefit:** a stuck task that is stopped ends in a ticket for a person instead of nothing.

### Honest limits
- The replay is exact about when a control would stop a recorded run, but it cannot say what the model would do on a new run (see t12).
- The settings were chosen using the same 50 tasks as the evaluation. The odd/even split reduces this but does not remove it.
- One weak model, one failure type. A different model or failure may want different settings.
- The live result is one run on one weak model, and the model is not fully repeatable (see t12, t30, t48).

### Files produced
`tune.py`, `test_tune.py` (18 tests), `docs/tuning.md`, `docs/tuning.json`, `docs/results_tuned.md`, `docs/results_tuned.json`, `results/after_tuned/` (all 50 tasks).

---

## Phase 5, Step 3 and Phase 6: API, Front End, Docker, Demo

**Project steps:** "Build the API and containerize" (`POST /v1/chat`, `GET /v1/tickets`, Docker Compose), then "Record the demo" and "Write the narrative".

### What we evaluated
Whether the finished system works end to end as a service, whether it is safe to put on a public page, and whether the demo shows the real behavior. This step added no new evaluation numbers: the headline numbers are the ones from Phase 5, Steps 1 and 2.

### How it was evaluated
- **API, offline (20 tests in `test_api.py`, fake model, no quota):** a normal answer opens no ticket; a loop under the tuned controls stops at step 4, refuses the 4th identical call and opens ticket #1 (listed, with its trace, through `/v1/tickets`); with controls off a loop runs to the demo's 12-step cap and opens no ticket; the "search down" switch is per request and does not touch `os.environ`; every chat starts from fresh shop data; bad input gives 422; a busy model gives a clean 503; an unexpected failure hides its details; without a model key, live chat gives 503 but replay still works; the password guards chat and tickets only; the per-visitor rate limit and the shared daily cap work; a replay never calls the model and never fills the real queue.
- **Docker (recorded, run on a Mac):** the image built (268 MB). Inside it there is no `.env`, `results/`, `traces/`, `support.db`, learning or evaluation log, or project document, and it runs as a non-root user with a writable `/data`. Started with Compose and a test password: `/health` ok and healthy, tickets `401` without the password and `200` with it, replay `t44` stopped at step 4, page `200`, memory about 62 MiB.
- **One real live chat through the container** (weak model, search down, controls on): the model repeated `search_orders("Lucas Martin")`, repeat detection stopped it at step 4 before the 4th call ran, ticket #1 was opened, and the customer was told a person would follow up. This is the only live model evidence for the web service.
- **Demo (recorded 23 December 2026):** a real Chrome window driven by a script against the Docker container, 47 seconds, silent with captions. Scenes 1 and 2 are replays of a real recorded run; scene 3 is a live model call. Five screenshots in `docs/screenshots/`.

### Test totals at this point
212 offline tests across 13 files, plus the task-set checker ("OK: 50 tasks"). All pass.

### Design choices worth remembering
- **A replay endpoint** lets anyone see a loop being caught with no model and no quota, using the recorded baseline run through the real agent code. It is the reliable part of a public demo, because the free model's daily quota is small.
- **Protection:** `APP_PASSWORD` guards live chat and the ticket queue (customer messages and traces); live chat is rate limited per visitor and capped per day for everyone together, so a stranger cannot use up the free key.
- **The ticket queue is labelled a demo** on the page ("nobody staffs it"), because the escalation message promises a follow-up and a visitor could otherwise believe it.
- **The image is built from an allowlist** (`.dockerignore`), so secrets and personal logs cannot be copied in by accident.

### What was NOT done or tested
- **Deployed on Render on 23 December 2026** by the user (Blueprint from `render.yaml`; the key and password typed into the dashboard by the user). Live address: https://support-agent-bgne.onrender.com. Checked from outside with no password: `/health` ok (model `liquid/lfm-3-1.7b:free`, password protected, live chat configured), the page, `/docs`, `/redoc`, `/v1/results` and `/v1/replay/tasks` answer 200, `/v1/tickets` answers 401, and a replay of `t44` with the controls on stops at step 4 and would open a ticket. A 27-second recording of the live page was made (replay scenes and Swagger only).
- **Live chat on Render: tested later the same day.** The first two attempts failed with `503 model_busy`. After adding logging of the upstream status (commit `fcd26b7`), the page showed "the model service answered 429" and Render's log gave OpenRouter's exact words: `Rate limit exceeded: free-models-per-day`. The cause was that the key stored in Render was a different key from the intended one, and had already used its 50 free requests (the five other local keys had used 53 to 64). After the user replaced it with a key that had quota and Render redeployed, live chat worked: the 1.7B model repeated `search_orders("Lucas Martin")`, repeat detection refused the 4th call at step 4, ticket #1 was opened, and it appeared in the queue. The password was typed by the user into the page; it was never shared with me.
- **Lesson:** the app used to hide the reason for a temporary model failure. It now logs the error type and status code (never the key) and returns `upstream_status` to the page, so "busy" and "out of daily quota" can be told apart.
- **Still not tested on Render:** several visitors at once, and the wake-up time from sleep.
- **Several visitors at once** were not tested (the service runs one agent at a time and resets the shop data before each).
- **The README's stuck-rate sentence** from the project document ("reduced stuck rate from X% to Y%") could not be used as written, because the stuck rate stayed at 26%. The README reports "stuck and left unhandled" (26% to 12%), cost (-16%) and the success cost (80% to 74%) instead.

### Files produced
`api.py`, `static/index.html`, `demo_data/` (via `make_demo_data.py`), `test_api.py`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `requirements-api.txt`, `render.yaml`, `DEPLOY.md`, `DEMO.md`, `docs/screenshots/`, `docs/demo/demo.mp4`, `docs/demo/demo.gif`, and the rewritten `README.md` (with a summary of this evaluation, not the full log).

---

## Related project: how the Hybrid RAG "I don't know" refusal was measured

**This section is about a different project** (Hybrid RAG, https://github.com/tejamiriyala3-ctrl/hybrid-rag), not the support agent. It is here because it is the same kind of evaluation question ("how did you pick a cutoff, and how did you check it?"), and it is the answer to an AI engineer's question on the LinkedIn post. Everything below is taken from that project's code (`src/hybrid_rag/answer/refusal.py`, `src/hybrid_rag/metrics/suite.py`) and its learning log (Step 12 "The threshold, from the data", Steps 13 and 14), not re-run. The sources are marked "recorded".

### What counts as a mistake
- **A false refusal (a cost):** the question had an answer in the documents, but the system said it did not know.
- **A wrong answer (a risk):** the question had no answer in the documents, but the system wrote one.
- The system can refuse in three ways: before the model (the score gate, reason `low_retrieval`), because the model itself declines (`model_declined`), or because the answer service was unavailable (`unavailable`).

### The gate
After reranking, the best chunk's relevance score (0 to 1) is compared with a cutoff. Below it, no answer is written and the reader gets the closest three passages, the question words that none of them contain, and up to three documents to check by hand. It is plain code with no model, so it still works when the free models are rate limited. The cutoff is `DEFAULT_MIN_CONFIDENCE = 0.38`, and `MIN_RETRIEVAL_CONFIDENCE` in `.env` overrides it.

### The process, in order
1. **Measure the best score of every question (Step 12, recorded).** At first there were 10 answerable starter questions and one unanswerable one, which the log says cannot place a cutoff. Six more unanswerable questions were added (reviewed by the user), giving 17. Best reranker scores:

   | Group | Best scores |
   |---|---|
   | 6 clearly unanswerable | 0.001 up to 0.276 (0.283 with a different hybrid weight) |
   | 1 near-miss unanswerable (q14, the rate limit) | 0.471 |
   | 10 answerable | 0.485 to 0.842 |

2. **Choose the cutoff.** The plan was to put it in the gap between the highest unanswerable and the lowest answerable score, here 0.471 to 0.485 (0.014 wide). It moved through three values:
   - 0.35, a midpoint chosen when only one unanswerable question had been measured.
   - 0.48, which separated all 17 questions but left only 0.005 of margin, so a slightly weaker real question would be refused.
   - **0.38**, in the wide gap between the six clearly unrelated questions (0.283 at most) and everything else.

3. **Leave the near-miss to a second layer.** At 0.38 the near-miss (q14) passes the gate, the answer model reads the closest passages and declines, and the reader gets the same structured reply with the reason "the model said the documents do not hold the answer". This costs one free-model request. It was checked live at 0.35 and at 0.38 (on q11, q14 and q16 together).

4. **Count the outcomes (starter-question check, recorded 3 December 2026).** The check counts refusals before the model, refusals by the model, an unavailable service, answerable questions refused (a cost) and unanswerable questions answered (a risk). At the then-cutoff of 0.48: all 10 answerable questions were answered, and all 7 unanswerable questions were refused before the model was asked. The full 17-question check was **not** repeated after the cutoff moved to 0.38, to save free requests.

5. **Build a larger test (Step 13, recorded).** A 60-question golden set: 32 lookup, 10 multi-hop, 9 no-answer and 9 ambiguous. A fixed-seed shuffle inside each category held 20 questions back as a test split (3 of them no-answer); the other 40 are dev. On the dev set the six no-answer questions scored 0.078 or less and the answerable ones 0.577 or more.

6. **Score refusals automatically (Step 14, `metrics/suite.py`, recorded).**
   - A no-answer question needs **no judge**: the only test is whether the system refused.
   - An answerable question that was refused scores **0 for correctness** (a false refusal is a wrong answer, not an unknown one).
   - **Separate denominators:** correctness is averaged over answerable questions only. No-answer questions are reported as refused or answered, so correct refusals cannot inflate the headline number.
   - A **retrieval-only mode** (no model) asks only whether the best score is below the cutoff ("the gate would refuse"), which makes repeat runs free.
   - The summary reports, for no-answer questions, how many were refused and answered, plus the **highest score among them** (`best_score_max`), which shows how close the closest unanswerable question comes to the cutoff.

7. **Results (recorded, 4 December 2026).** All six dev no-answer questions would be refused under every chunking strategy. A live run on four dev questions refused the no-answer one (n02) and answered the other three.

8. **Check on the public demo (recorded).** On the sample documents the answerable examples scored 0.80 to 0.89 and the transformer question scored 0.01. The first deployed question, "explain intersection and union with examples", was refused with a best score of 0.02, which was correct because the six-document sample had nothing on sets.

### What this process did not measure
- **The near-miss rate.** Only one near-miss (q14) was tested, and the dev no-answer questions were all clearly unrelated.
- **The held-out test split.** As of 4 December the log says it had not been run. I did not find a later threshold check on it in the passages I read.
- **A re-run at the final cutoff.** The full 17-question check was not repeated at 0.38.
- **The cutoff is tied to this reranker's score scale and this document set.** A different reranker or corpus needs a new cutoff.
- The 60-question golden set was written from private notes, so it is not in the public repository.

### How this was used
It was the basis for the reply to an AI engineer's LinkedIn comment asking how the cutoff for "I do not know" was decided. The reply pointed to `refusal.py` and the learning-log section "The threshold, from the data" on the repository's `main` branch (both checked to be present on GitHub).

