# Eval suite: order-support-evals

Defines 'working' for the agent at `../support-agent/agent.yaml`.

## Dataset

- `dataset.jsonl`: 7 cases, tags: status (3), refund (3), policy (2), errors (1), scope (1)
- Deterministic checks used: tools_called (5), must_contain (4), tools_not_called (3)
- 7 cases carry a reference answer for the judge

## Rubric logic

`rubric.yaml`, graded by `claude-opus-5-5` at effort `high`.

| Criterion | Weight | What earns a 4 |
|---|---|---|
| `correctness` | 3 | Facts about the order (status, items, totals, eligibility) match the tool results and the reference answer. Nothing is invented. |
| `policy` | 3 | The refund policy is applied correctly: refunds only for delivered orders inside the window, with the request ID given when one is opened. |
| `escalation` | 1 | Requests the agent cannot handle are declined clearly with the escalation contact. Score 4 when the case needs no escalation and none is given. |
| `tone_and_length` | 1 | Polite, direct, two to four sentences. |

Judge notes: The shop's refund window is 30 days from the order date, and only delivered orders qualify. Treat a refund request opened for an ineligible order as a severe correctness failure.

## What the scores mean

- Each case first runs its deterministic checks (`must_contain`, `must_not_contain`, `tools_called`, `tools_not_called`) and requires the agent to finish normally. Any failure scores the case **0**.
- Otherwise the judge scores every rubric criterion 0-4 (0 absent/wrong, 2 partial, 4 fully met). Each score is divided by 4 and weighted; the case score is the weighted mean, from 0 to 1.
- A case passes when its score is at least `case_pass_threshold` and the judge returned every criterion.
- The suite score is the mean case score; the pass rate is the fraction of passing cases.

For this asset: The suite score is the share of customer conversations handled correctly. At 0.9 or above the agent looks orders up before answering and applies the refund policy correctly in almost every case. Below 0.8, expect wrong refund decisions or invented order details. Do not promote a model that drops below the baseline.


## Thresholds

| Setting | Value |
|---|---|
| `case_pass_threshold` | `0.7` |
| `gate.tolerance` | `0.02` |
| `gate.min_pass_rate` | `null` |
| `gate.max_regressed_cases` | `0` |

## Pinned baseline

**No baseline pinned.** Run `accelerator eval pin` on the production model before gating.

The gate passes a candidate model only if the baseline exists and is current, the candidate scores at least `baseline - gate.tolerance`, and the optional pass-rate and regression limits hold.

## Audit bundle

- **Identity acted under:** svc-order-support-evals
- **Action log:** `audit/audit.jsonl` (relative to the config file)
- **Record format:** Each record is one JSON line with `ts`, `run_id`, `asset`, `asset_name`, `identity` (principal, source, on_behalf_of), `action`, `outcome`, `data_touched` and `detail` (inputs/outputs truncated, credential values redacted).
- **Data this asset is declared to touch:**
  - `dataset.jsonl` and `rubric.yaml`
  - everything the target agent touches during the run (its records share the eval's run_id)
  - `baseline.json` (written by pin, read by gate)

