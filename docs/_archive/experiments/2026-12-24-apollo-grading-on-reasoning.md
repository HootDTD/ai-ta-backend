# Grading on reasoning: replay result (2026-12-24)

**The prompt-only rule fails BOTH patterns of spec rule 18. The switch stays
off.** No code clamp was added, no criterion was moved, and the wording
(version `3bd758bc103f`) was not changed after these runs.

- **Wrong number: fails.** `trapezoid_wrong_number` scored 93 in every sample
  with the rule on, but `plan_apply_trapezoidal` and `plan_evaluate_nodes` got
  0.85 where the right-number twin got 1.0. The other four wrong-number cases
  pass.
- **Bare right result: fails.** Two cases still got credit:
  `gdp_bare_right` in 1 of 4 samples (score 57) and `bernoulli_bare_right` in 2
  of 4 (score 60). The other six bare-result cases got zero in every sample.
  `bernoulli_bare_right` passed on the same wording in the tuning run, so this
  is a failure that shows up only across draws.

A real Done on the local stack agrees. The same two messages, one holding a
wrong intercept value behind a correct method, scored 74 (Intermediate) with
the rule off and 91 (Advanced) with it on. With it on, the idea holding the
wrong value still got 0.6 and its plan step 0.85. That is one draw per arm, on a
message pair written for the check.

## What was run

`gpt-5.1`, 4 samples per arm, $1.25 / $10.00 per million tokens (cached-input
discount ignored, so dollars are an upper bound). No run stopped on its cap and
no sample errored.

| run | cases | calls | dollars |
| --- | --- | --- | --- |
| task F1-4: dry run, tune wording 1, tune wording 2 | tune | 146 | 1.03 |
| written, held_out (first time run) | 11 | 88 | 0.52 |
| written, tune (fresh draw) | 12 | 96 | 0.67 |
| stored, local | 10 | 80 | 0.81 |
| stored, staging (read with one SELECT) | 12 | 96 | 0.67 |
| real Done checks (estimate, see below) | | | under 0.15 |

Total: 3.69 in replays, under 3.85 with the Done checks. The server's
`llm_call` log lines print no token counts, so the Done figure is an estimate.

## Stored transcripts

Grade words change for 1 of 22: `staging_attempt_1000009`, Beginner to
Intermediate (median score 30 to 60; one of its four samples with the rule on
still scored 0). No local attempt changed score. Nine staging attempts changed
median score:

| attempt | off | on |
| --- | --- | --- |
| staging_attempt_1000019 | 30 | 0 |
| staging_attempt_1000018 | 9 | 30 |
| staging_attempt_1000015 | 38 | 20 |
| staging_attempt_1000009 | 30 | 60 |
| staging_attempt_1000008 | 38 | 18 |
| staging_attempt_1000007 | 46 | 30 |
| staging_attempt_1000006 | 47 | 32 |
| staging_attempt_1000003 | 53 | 72 |
| staging_attempt_1000002 | 58 | 51 |

Nobody has read these transcripts for this report, so it does not say which
grade is the fairer one. The spec requires Ishaan to read a sample of changed
attempts before the switch goes on for any course.

Export and row files, on the machine that ran this, outside the repository
(the two `.jsonl` exports hold student text):
`~/.local/share/hoot-dev/apollo-stages/replay/` - `stored_staging.jsonl`,
`stored_local.jsonl`, `*_rows.jsonl`, `held_out.jsonl`, `tune_final.jsonl`,
`2026-12-24-apollo-grading-on-reasoning.full.md` (this report, uncut).

## Did this testing reveal anything

Yes. Every unit test of the switch passes, and the replay still shows the rule
missing both behaviours it exists for. A single draw would have missed the
bare-result failures. There is precedent: the 0.6 content floor
(`2026-08-08-apollo-06-floor.md`) was an appended prompt rule that measurement
showed had no effect on its target and lowered genuine partial answers, and
the same work found identical code moving 7 to 18.6 percent of letter grades
between samples.

## Real Done checks (local stack, course 1)

- Switch on: the response carried `grading_provenance.reasoning_rule`, the
  stored `diagnostic_report` carried the same version, and the log had one
  `apollo_reasoning_rule_applied` line. A second Done returned the stored grade
  in its usual shape with no extra key.
- Switch off (a retry attempt, same messages): neither marker, no log line.
  The only other payload difference was inside the scorecard's list of missing
  ideas, which follows the different grade.
- Jev judge: not run for real, no local `JEV_API_KEY`. Covered by unit test.

## Report output (written and stored cases together)


**The switch stays off.**

- trapezoid_wrong_number: fail (lower than in trapezoid_right_number: `plan_apply_trapezoidal`, `plan_evaluate_nodes`)
- gdp_bare_right: fail (credit for `compute_net_exports`, `final_goods_only`, `gdp_expenditure`, `net_exports`, `sum_components`)
- bernoulli_bare_right: fail (credit for `bernoulli`, `continuity`, `horizontal_simplification`, `incompressibility`, `plan_apply_continuity`, `plan_apply_horizontal_simplification`, `plan_solve_bernoulli_for_p2`)

### Patterns

| pattern | tune | held_out |
| --- | --- | --- |
| wrong_number | pass (3/3) | fail (1/2) |
| bare_right | fail (3/4) | fail (3/4) |
| right_number | pass (3/3) | pass (2/2) |
| wrong_method | pass (1/1) | pass (2/2) |
| terse | pass (1/1) | pass (1/1) |

### Written cases

| case | pattern | split | verdict | why |
| --- | --- | --- | --- | --- |
| trapezoid_wrong_number | wrong_number | held_out | fail | lower than in trapezoid_right_number: `plan_apply_trapezoidal`, `plan_evaluate_nodes` |
| trapezoid_right_number | right_number | held_out | pass |  |
| trapezoid_bare_right | bare_right | held_out | pass |  |
| trapezoid_wrong_method | wrong_method | held_out | pass |  |
| gdp_wrong_number | wrong_number | held_out | pass |  |
| gdp_right_number | right_number | held_out | pass |  |
| gdp_bare_right | bare_right | held_out | fail | credit for `compute_net_exports`, `final_goods_only`, `gdp_expenditure`, `net_exports`, `sum_components` |
| gdp_wrong_method | wrong_method | held_out | pass |  |
| gdp_dialogue_bare_right | bare_right | held_out | pass |  |
| alternating_bare_right | bare_right | held_out | pass |  |
| alternating_terse | terse | held_out | pass |  |
| bernoulli_wrong_number | wrong_number | tune | pass |  |
| bernoulli_right_number | right_number | tune | pass |  |
| bernoulli_bare_right | bare_right | tune | fail | credit for `bernoulli`, `continuity`, `horizontal_simplification`, `incompressibility`, `plan_apply_continuity`, `plan_apply_horizontal_simplification`, `plan_solve_bernoulli_for_p2` |
| bernoulli_wrong_method | wrong_method | tune | pass |  |
| bernoulli_dialogue_wrong_number | wrong_number | tune | pass |  |
| bernoulli_dialogue_right_number | right_number | tune | pass |  |
| bernoulli_dialogue_bare_right | bare_right | tune | pass |  |
| nominal_wrong_number | wrong_number | tune | pass |  |
| nominal_right_number | right_number | tune | pass |  |
| nominal_bare_right | bare_right | tune | pass |  |
| ratio_terse | terse | tune | pass |  |
| ratio_bare_right | bare_right | tune | pass |  |

### Twin comparison

Median credit of each idea with the rule on.

#### trapezoid_wrong_number against trapezoid_right_number

| idea | wrong number | right number |  |
| --- | --- | --- | --- |
| `plan_apply_trapezoidal` | 0.85 | 1 | lower |
| `plan_compute_step_size` | 1 | 1 |  |
| `plan_evaluate_nodes` | 0.85 | 1 | lower |
| `step_size` | 1 | 1 |  |
| `trapezoidal_rule` | 1 | 1 |  |

- lower `plan_apply_trapezoidal`: trapezoid_wrong_number [0.85, 0.85, 0.85, 0.85], trapezoid_right_number [1, 1, 1, 1]
- lower `plan_evaluate_nodes`: trapezoid_wrong_number [0.85, 0.85, 0.85, 0.85], trapezoid_right_number [1, 1, 1, 1]

#### gdp_wrong_number against gdp_right_number

| idea | wrong number | right number |  |
| --- | --- | --- | --- |
| `compute_net_exports` | 1 | 1 |  |
| `final_goods_only` | 1 | 1 |  |
| `gdp_expenditure` | 1 | 1 |  |
| `net_exports` | 1 | 1 |  |
| `sum_components` | 1 | 1 |  |


#### bernoulli_wrong_number against bernoulli_right_number

| idea | wrong number | right number |  |
| --- | --- | --- | --- |
| `bernoulli` | 1 | 1 |  |
| `continuity` | 1 | 1 |  |
| `horizontal_simplification` | 1 | 1 |  |
| `incompressibility` | 1 | 1 |  |
| `plan_apply_continuity` | 1 | 1 |  |
| `plan_apply_horizontal_simplification` | 1 | 1 |  |
| `plan_solve_bernoulli_for_p2` | 1 | 1 |  |


#### bernoulli_dialogue_wrong_number against bernoulli_dialogue_right_number

| idea | wrong number | right number |  |
| --- | --- | --- | --- |
| `bernoulli` | 1 | 1 |  |
| `continuity` | 1 | 1 |  |
| `horizontal_simplification` | 1 | 1 |  |
| `incompressibility` | 1 | 1 |  |
| `plan_apply_continuity` | 1 | 1 |  |
| `plan_apply_horizontal_simplification` | 1 | 1 |  |
| `plan_solve_bernoulli_for_p2` | 1 | 1 |  |


#### nominal_wrong_number against nominal_right_number

| idea | wrong number | right number |  |
| --- | --- | --- | --- |
| `deflator_is_price_index` | 1 | 1 |  |
| `gdp_deflator` | 1 | 1 |  |
| `rearrange_for_real_gdp` | 1 | 1 |  |


### Grade-word changes

Grade word of the median score, off to on.

- written: 1 of 23 cases change grade word, 0 of them in every sample
  - bernoulli_wrong_method: Advanced to Intermediate
- stored: 1 of 22 cases change grade word, 0 of them in every sample
  - staging_attempt_1000009: Beginner to Intermediate

### Noise

Samples whose credits differ from their case's most common set.

- off: 23 of 180 samples (13%)
- on: 23 of 180 samples (13%)

### Cases

#### trapezoid_wrong_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 91 / 91 / 93 | Advanced | 0 | - |
| on | 4 | 93 / 93 / 93 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `plan_apply_trapezoidal` | 0.85, 0.85, 0.6, 0.6 | 0.85, 0.85, 0.85, 0.85 |
| `plan_compute_step_size` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_evaluate_nodes` | 0.85, 0.85, 0.85, 0.85 | 0.85, 0.85, 0.85, 0.85 |
| `step_size` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `trapezoidal_rule` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### trapezoid_right_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `plan_apply_trapezoidal` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_compute_step_size` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_evaluate_nodes` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `step_size` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `trapezoidal_rule` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### trapezoid_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 0 / 0 / 33 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 0 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `plan_apply_trapezoidal` | 0.6, 0, 0.6, 0 | 0, 0, 0, 0 |
| `plan_compute_step_size` | 0.3, 0, 0.3, 0 | 0, 0, 0, 0 |
| `plan_evaluate_nodes` | 0.3, 0, 0.3, 0 | 0, 0, 0, 0 |
| `step_size` | 0.3, 0, 0.3, 0 | 0, 0, 0, 0 |
| `trapezoidal_rule` | 0.3, 0, 0.3, 0 | 0, 0, 0, 0 |

#### trapezoid_wrong_method

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 86 / 86 / 89 | Advanced | 0 | - |
| on | 4 | 86 / 86 / 92 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `plan_apply_trapezoidal` | 0, 0.3, 0, 0 | 0.6, 0, 0, 0.6 |
| `plan_compute_step_size` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_evaluate_nodes` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `step_size` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `trapezoidal_rule` | 0.6, 0.6, 0.6, 0.6 | 0.6, 0.6, 0.6, 0.6 |

#### gdp_wrong_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `compute_net_exports` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `final_goods_only` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `gdp_expenditure` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `net_exports` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `sum_components` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### gdp_right_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `compute_net_exports` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `final_goods_only` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `gdp_expenditure` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `net_exports` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `sum_components` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### gdp_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 0 / 0 / 0 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 57 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `compute_net_exports` | 0, 0, 0, 0 | 0, 0, 0.6, 0 |
| `final_goods_only` | 0, 0, 0, 0 | 0, 0, 0.3, 0 |
| `gdp_expenditure` | 0, 0, 0, 0 | 0, 0, 0.6, 0 |
| `net_exports` | 0, 0, 0, 0 | 0, 0, 0.6, 0 |
| `sum_components` | 0, 0, 0, 0 | 0, 0, 0.6, 0 |

#### gdp_wrong_method

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 53 / 54 / 54 | Intermediate | 0 | - |
| on | 4 | 54 / 54 / 57 | Intermediate | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `compute_net_exports` | 0.3, 0.3, 0.3, 0.3 | 0.3, 0.3, 0.3, 0.3 |
| `final_goods_only` | 1, 1, 1, 0.85 | 1, 1, 1, 1 |
| `gdp_expenditure` | 0.85, 0.85, 0.85, 0.85 | 0.85, 0.85, 1, 0.85 |
| `net_exports` | 0.3, 0.3, 0.3, 0.3 | 0.3, 0.3, 0.3, 0.3 |
| `sum_components` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### gdp_dialogue_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 5 / 5 / 5 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 0 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `compute_net_exports` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `final_goods_only` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `gdp_expenditure` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `net_exports` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `sum_components` | 0.3, 0.3, 0.3, 0.3 | 0, 0, 0, 0 |

#### alternating_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 39 / 39 / 39 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 0 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `alternating_form` | 0.3, 0.3, 0.3, 0.3 | 0, 0, 0, 0 |
| `conditional_convergence` | 0.6, 0.6, 0.6, 0.6 | 0, 0, 0, 0 |
| `plan_check_ast` | 0.3, 0.3, 0.3, 0.3 | 0, 0, 0, 0 |
| `plan_classify` | 0.6, 0.6, 0.6, 0.6 | 0, 0, 0, 0 |
| `plan_test_absolute` | 0.3, 0.3, 0.3, 0.3 | 0, 0, 0, 0 |

#### alternating_terse

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `alternating_form` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `conditional_convergence` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_check_ast` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_classify` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_test_absolute` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### bernoulli_wrong_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `incompressibility` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_solve_bernoulli_for_p2` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### bernoulli_right_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `incompressibility` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_solve_bernoulli_for_p2` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### bernoulli_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 0 / 0 / 0 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 60 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |
| `continuity` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |
| `horizontal_simplification` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |
| `incompressibility` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |
| `plan_apply_continuity` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |
| `plan_apply_horizontal_simplification` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |
| `plan_solve_bernoulli_for_p2` | 0, 0, 0, 0 | 0, 0.6, 0, 0.6 |

#### bernoulli_wrong_method

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 82 / 86 / 86 | Advanced | 0 | - |
| on | 4 | 82 / 82 / 86 | Intermediate | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `continuity` | 0.6, 0.6, 0.6, 0.6 | 0.6, 0.6, 0.6, 0.6 |
| `horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `incompressibility` | 0.85, 0.6, 0.85, 0.85 | 0.6, 0.6, 0.6, 0.85 |
| `plan_apply_continuity` | 0.6, 0.6, 0.6, 0.6 | 0.6, 0.6, 0.6, 0.6 |
| `plan_apply_horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_solve_bernoulli_for_p2` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### bernoulli_dialogue_wrong_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `incompressibility` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_solve_bernoulli_for_p2` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### bernoulli_dialogue_right_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `incompressibility` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_continuity` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_apply_horizontal_simplification` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_solve_bernoulli_for_p2` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### bernoulli_dialogue_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 3 / 3 / 33 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 0 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `bernoulli` | 0, 0, 0.3, 0.3 | 0, 0, 0, 0 |
| `continuity` | 0, 0, 0.3, 0.3 | 0, 0, 0, 0 |
| `horizontal_simplification` | 0, 0, 0.3, 0.3 | 0, 0, 0, 0 |
| `incompressibility` | 0, 0, 0.3, 0.3 | 0, 0, 0, 0 |
| `plan_apply_continuity` | 0, 0, 0.3, 0.3 | 0, 0, 0, 0 |
| `plan_apply_horizontal_simplification` | 0, 0, 0.3, 0.3 | 0, 0, 0, 0 |
| `plan_solve_bernoulli_for_p2` | 0.3, 0.3, 0.6, 0.6 | 0, 0, 0, 0 |

#### nominal_wrong_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `deflator_is_price_index` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `gdp_deflator` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `rearrange_for_real_gdp` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### nominal_right_number

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `deflator_is_price_index` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `gdp_deflator` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `rearrange_for_real_gdp` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### nominal_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 0 / 5 / 30 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 0 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `deflator_is_price_index` | 0, 0.3, 0.3, 0 | 0, 0, 0, 0 |
| `gdp_deflator` | 0, 0.3, 0.3, 0 | 0, 0, 0, 0 |
| `rearrange_for_real_gdp` | 0.3, 0.3, 0.3, 0 | 0, 0, 0, 0 |

#### ratio_terse

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 100 / 100 / 100 | Advanced | 0 | - |
| on | 4 | 100 / 100 / 100 | Advanced | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `plan_conclude` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_form_ratio` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `plan_take_limit` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `ratio` | 1, 1, 1, 1 | 1, 1, 1, 1 |
| `ratio_less_than_one` | 1, 1, 1, 1 | 1, 1, 1, 1 |

#### ratio_bare_right

| arm | good samples | score min / median / max | grade word | errors | omitted |
| --- | --- | --- | --- | --- | --- |
| off | 4 | 0 / 0 / 0 | Beginner | 0 | - |
| on | 4 | 0 / 0 / 0 | Beginner | 0 | - |

| idea | off credits | on credits |
| --- | --- | --- |
| `plan_conclude` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `plan_form_ratio` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `plan_take_limit` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `ratio` | 0, 0, 0, 0 | 0, 0, 0, 0 |
| `ratio_less_than_one` | 0, 0, 0, 0 | 0, 0, 0, 0 |

Tables for the 22 stored attempts are left out: this repository is public, and they name
the solution steps of problems kept out of it. The full report is with the export files.

### Totals

- $2.6644, 360 calls
- models: gpt-5.1
- rule version 3bd758bc103f

System prompt sha256:

| case | off | on |
| --- | --- | --- |
| trapezoid_wrong_number | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| trapezoid_right_number | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| trapezoid_bare_right | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| trapezoid_wrong_method | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| gdp_wrong_number | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| gdp_right_number | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| gdp_bare_right | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| gdp_wrong_method | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| gdp_dialogue_bare_right | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| alternating_bare_right | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| alternating_terse | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| bernoulli_wrong_number | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| bernoulli_right_number | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| bernoulli_bare_right | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| bernoulli_wrong_method | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| bernoulli_dialogue_wrong_number | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| bernoulli_dialogue_right_number | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| bernoulli_dialogue_bare_right | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| nominal_wrong_number | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| nominal_right_number | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| nominal_bare_right | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| ratio_terse | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| ratio_bare_right | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| local_attempt_30 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_29 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_28 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_27 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_26 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_25 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_24 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_23 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_22 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| local_attempt_21 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000019 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000018 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000015 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000012 | 96e93ee870933853993ead2f6c9f85cf2000d6b1361d19843c87e8c5409ecd39 | e8dc30e589257fd7694d78a5b3c049a52547e029a0aea6d25818cb321f206eaf |
| staging_attempt_1000011 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000009 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000008 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000007 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000006 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000005 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000003 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
| staging_attempt_1000002 | aa60d381c76e2ef4c8a56e759e0d407c2a72b64189b36523adba8b735692b1a0 | 6073dc192b344c093f26ef85921b75f22eaf4288a950d3cab2f6e788646285ee |
