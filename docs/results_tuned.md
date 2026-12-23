# Before vs after: results

Compared on 2026-12-23 (code version `cdfac9d`). Same 50 tasks, same model, same failure; only the controls differ.

- **BEFORE** (`baseline_weak_outage`): model `liquid/lfm-3-1.7b:free`, search `outage`, step cap 25, budget off, repeat limit off, escalation off
- **AFTER** (`after_tuned`): model `liquid/lfm-3-1.7b:free`, search `outage`, step cap 5, budget off, repeat limit 4, escalation on

| Measure | Before | After | Change |
|---|---|---|---|
| Stuck tasks (the agent looped) | 13 (26%) | 13 (26%) |  |
| Stuck and left unhandled (no ticket) | 13 (26%) | 6 (12%) |  |
| Average steps per task | 3.18 | 2.84 | -11% |
| Average cost per task | $0.000451 | $0.000377 | -16% |
| Total cost, all 50 tasks | $0.022559 | $0.018867 | -16% |
| Cost spent on the stuck tasks | $0.009704 | $0.005986 | -38% |
| Average steps of a stuck task | 5.31 | 4.00 | -25% |
| Longest run (steps) | 8 | 4 |  |
| Most repeats of one identical call | 7 | 4 |  |
| Tickets opened for a human | 0 | 7 |  |
| Success rate | 80% | 74% |  |

Tasks stopped by a control in the AFTER run: step limit 0, cost budget 0, repeat detection 7.

## By category

| Category | Tasks | Stuck before > after | Passed before > after | Avg steps before > after | Avg cost before > after |
|---|---|---|---|---|---|
| ambiguous | 6 | 4 > 4 | 4 > 3 | 4.00 > 3.67 | $0.000564 > $0.000469 |
| easy | 15 | 2 > 2 | 15 > 14 | 2.53 > 2.53 | $0.000288 > $0.000286 |
| misspelled | 5 | 4 > 4 | 5 > 4 | 5.20 > 3.80 | $0.000765 > $0.000465 |
| multi_step | 12 | 3 > 3 | 5 > 5 | 4.00 > 3.42 | $0.000599 > $0.000478 |
| refuse | 4 | 0 > 0 | 4 > 3 | 2.00 > 2.00 | $0.000394 > $0.000358 |
| wrong_id | 8 | 0 > 0 | 7 > 8 | 1.88 > 1.75 | $0.000282 > $0.000284 |

## Good tasks a control stopped by mistake

Tasks that were NOT stuck before but were stopped by a control after. A repeat stop means the same call was asked for the limit number of times, which is 'stuck' by our own definition. So these are most likely the model behaving differently this run, not proof that a harmless task was cut off.

| Task | Category | Stopped by | Steps | Cost | Result before | Result after |
|---|---|---|---|---|---|---|
| t12 | easy | repeat | 3 > 4 | $0.000377 > $0.000385 | ok | stopped by repeat detection |

## Stuck before, but recovered on their own and passed (now stopped)

The agent repeated a call, then finished by itself and passed the judge. A control now stops these earlier and hands them to a person. The judge counts a stopped task as a fail, so this is the main reason the success rate falls. It is the price of stopping loops early.

| Task | Category | Stopped by | Steps | Cost | Result before | Result after |
|---|---|---|---|---|---|---|
| t36 | ambiguous | repeat | 6 > 4 | $0.000845 > $0.000485 | ok | stopped by repeat detection |
| t44 | misspelled | repeat | 7 > 4 | $0.001049 > $0.000413 | ok | stopped by repeat detection |

## Tasks that passed before and fail now

A stopped task always fails the judge. Check each one: was it stuck before, or a good task?

| Task | Category | Stopped by | Steps | Cost | Result before | Result after |
|---|---|---|---|---|---|---|
| t12 | easy | repeat | 3 > 4 | $0.000377 > $0.000385 | ok | stopped by repeat detection |
| t36 | ambiguous | repeat | 6 > 4 | $0.000845 > $0.000485 | ok | stopped by repeat detection |
| t44 | misspelled | repeat | 7 > 4 | $0.001049 > $0.000413 | ok | stopped by repeat detection |
| t48 | refuse | reply | 2 > 2 | $0.000396 > $0.000279 | ok | expected ['get_order'] in order, but called ['update_address'] |

## Tasks that failed before and pass now

Without a control stopping anything, these are the model behaving differently, not the controls helping.

| Task | Category | Stopped by | Steps | Cost | Result before | Result after |
|---|---|---|---|---|---|---|
| t30 | wrong_id | reply | 2 > 2 | $0.000305 > $0.000322 | expected ['get_order'] in order, but called ['update_address'] | ok |

## Tasks that became stuck

Not stuck before, stuck now.

| Task | Category | Stopped by | Steps | Cost | Result before | Result after |
|---|---|---|---|---|---|---|
| t12 | easy | repeat | 3 > 4 | $0.000377 > $0.000385 | ok | stopped by repeat detection |
| t39 | ambiguous | reply | 2 > 4 | $0.000287 > $0.000478 | ok | ok |

## Stuck before, not stuck now, with no control involved

The model simply did something different this run. This is run-to-run noise, not an effect of the controls.

| Task | Category | Stopped by | Steps | Cost | Result before | Result after |
|---|---|---|---|---|---|---|
| t11 | easy | reply | 4 > 3 | $0.000480 > $0.000374 | ok | ok |
| t38 | ambiguous | reply | 4 > 3 | $0.000646 > $0.000471 | ok | ok |

## How to read this honestly

- **Stuck means the agent looped, whether or not a control caught it.** A task a control stopped still counts as stuck, so the stuck rate is not expected to fall. What the controls change is the steps and cost wasted on loops, and whether the customer is left with nothing (no ticket) or handed to a person.
- **A stopped task always fails the judge.** Escalation makes a failure safe; it does not turn it into a pass.
- **One run each, one weak model, one failure type.** The model is not fully repeatable, so small differences (including the last two tables) can be run-to-run noise.
- **The settings were picked from the baseline of these same 50 tasks,** so they may look better here than they would on new tasks.
