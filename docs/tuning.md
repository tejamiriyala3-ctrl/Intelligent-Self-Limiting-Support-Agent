# Tuning the thresholds

Replayed the recorded baseline `baseline_weak_outage` through the real agent loop (code version `cdfac9d`). Nothing was run live for these tables, so every number here is an **estimate**: a control cuts a recorded run off, and we assume nothing else would have changed.

First check: a replay with **no controls reproduces all 50 recorded baseline runs exactly** (steps, cost, tools called, pass or fail). Without that, nothing below would be trusted.

## The decision rule (written before looking at any numbers)

For each control separately, using only the **odd-numbered tasks**:
1. A setting qualifies if it stops at most 5% (rounded down) of the tasks that passed in the baseline, and saves at least 5% of the cost.
2. Of the qualifying settings, pick the one that saves the most cost (a tie goes to the looser one).
3. If none qualifies, that control stays off: it does not pay for itself on this data.

The chosen settings are then combined and checked on the **even-numbered tasks**, which played no part in choosing.

Budgets are multiples of the baseline average cost, $0.000451 per task. The 1.5x budget and the repeat-limit sweep are our additions to the project document's list.

## Every setting, on all 50 tasks

"Passing" means the task passed the judge in the baseline. A stopped task always fails the judge, so a passing task that gets stopped is a lost pass. "Not-stuck" tasks never repeated a call 3 times.

### Step limit

| Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Not-stuck tasks stopped | Cost saved | Steps saved |
|---|---|---|---|---|---|---|
| 5 steps **(chosen)** | 6 | 6 of 13 | 3 of 40 | 0 | 10% | 10 |
| 10 steps | 0 | 0 of 13 | 0 of 40 | 0 | 0% | 0 |
| 15 steps | 0 | 0 of 13 | 0 of 40 | 0 | 0% | 0 |

### Cost budget

| Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Not-stuck tasks stopped | Cost saved | Steps saved |
|---|---|---|---|---|---|---|
| 1.5x average ($0.000677) | 3 | 3 of 13 | 2 of 40 | 0 | 5% | 4 |
| 2x average ($0.000902) | 1 | 1 of 13 | 1 of 40 | 0 | 1% | 1 |
| 3x average ($0.001354) | 0 | 0 of 13 | 0 of 40 | 0 | 0% | 0 |
| 5x average ($0.002256) | 0 | 0 of 13 | 0 of 40 | 0 | 0% | 0 |

### Repeat limit

| Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Not-stuck tasks stopped | Cost saved | Steps saved |
|---|---|---|---|---|---|---|
| stop at call 2 | 16 | 13 of 13 | 11 of 40 | 3 | 34% | 46 |
| stop at call 3 | 13 | 13 of 13 | 8 of 40 | 0 | 25% | 30 |
| stop at call 4 **(chosen)** | 7 | 7 of 13 | 3 of 40 | 0 | 15% | 17 |
| stop at call 5 | 6 | 6 of 13 | 3 of 40 | 0 | 10% | 10 |

## What was chosen, and why

| Control | Chosen setting |
|---|---|
| step limit | 5 steps |
| cost budget | OFF (no setting met the rule) |
| repeat limit | stop at call 4 |

Chosen settings combined, replayed:

| Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Not-stuck tasks stopped | Cost saved | Steps saved |
|---|---|---|---|---|---|---|
| Selection half (odd tasks) | 4 | 4 of 6 | 0 of 20 | 0 | 15% | 8 |
| Held-out half (even tasks) | 3 | 3 of 7 | 3 of 20 | 0 | 16% | 9 |
| All 50 tasks | 7 | 7 of 13 | 3 of 40 | 0 | 15% | 17 |

For comparison, the first guess from Phase 5 step 1 (step limit 10, repeat limit 3, budget $0.001354), replayed:

| Setting | Tasks stopped | Stuck tasks stopped | Passing tasks stopped | Not-stuck tasks stopped | Cost saved | Steps saved |
|---|---|---|---|---|---|---|
| Step 1 setting | 13 | 13 of 13 | 8 of 40 | 0 | 25% | 30 |

## How to read this honestly

- **These are estimates, not measurements.** A replay is exact about when a control would stop a recorded run, but it cannot say what a model would do on a new run.
- **The settings were chosen on these same 50 tasks.** The odd/even split makes that less flattering, but it is still a small test and not new data.
- **One weak model and one failure type.** Another model or failure could want different settings.
- **Loops here are short.** The longest baseline run was 8 steps and the most repeats of one call was 7, so a limit above those changes nothing.
