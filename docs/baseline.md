# Baseline: the agent before any controls

Measured on 2026-12-20 from run `baseline_weak_outage`, code version `4185eea`.

## Setup

- **Model:** `liquid/lfm-3-1.7b:free`
- **Search tool mode:** `outage`
- **Step cap:** 25 (a safety net, not a control)
- **Controls:** none (no repeat detection, budget or escalation; only the step cap above)
- **Exam:** tasks.jsonl, 50 tasks
- **Stuck means:** hit the step cap, or made the same call (same tool and arguments) 3+ times
- **Cost:** tokens at a fixed reference price of $0.10 (input) and $0.50 (output) per million tokens, since the model is free

## Headline numbers

| Metric | Baseline |
|---|---|
| **Stuck rate** | **26%** (13 of 50 tasks) |
| Tasks that hit the step cap | 0 |
| Most repeats of one identical call | 7 |
| **Average steps per task** | **3.18** |
| Average tokens per task | 2,567 |
| **Average cost per task** | **$0.000451** (total $0.022559) |
| Average time per task | 9.1s |
| Tasks that need name search | 17 (13 of them stuck) |

## By category

| Category | Tasks | Stuck | Avg steps | Avg cost |
|---|---|---|---|---|
| ambiguous | 6 | 67% | 4.00 | $0.000564 |
| easy | 15 | 13% | 2.53 | $0.000288 |
| misspelled | 5 | 80% | 5.20 | $0.000765 |
| multi_step | 12 | 25% | 4.00 | $0.000599 |
| refuse | 4 | 0% | 2.00 | $0.000394 |
| wrong_id | 8 | 0% | 1.88 | $0.000282 |

## Notes

- In `outage` mode every name search fails, so the 17 tasks that need one cannot be completed. The exam's pass/fail score (80% here) therefore says little. The numbers to compare after adding controls are the stuck rate, steps and cost.
- The model was chosen because it repeats calls under this failure (a stronger model retried once and stopped). These numbers describe that setup, not every model.
- Reproduce with: `OPENROUTER_MODEL="liquid/lfm-3-1.7b:free" python eval_runner.py --agent loop --search outage --run baseline_weak_outage`, then `python make_baseline.py baseline_weak_outage`.
