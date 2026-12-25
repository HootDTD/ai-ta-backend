# Grading on reasoning, rework: replay result (2026-12-24)

**On the written cases a bare result now gets no credit, and a wrong number now
keeps at least 88. The switch should still stay off**: two other checks fail
(below), and read sample for sample the wrong-number bar is missed in 2 of 56
samples. Nothing was switched on.

The [first result](2026-12-24-apollo-grading-on-reasoning.md) showed that a
prompt rule alone failed both patterns. This rework adds two code guards, both
only under the switch:

- **Hidden numbers.** The grader sees `#` for every number the dialogue worked
  out, so a wrong-number attempt and its right-number twin are the same input,
  and a bare result cannot be seen to be right.
- **Reasoning gate.** With numbers hidden the grader still gave 0.6 per idea to
  answers like `# m/s`. A separate call that never sees the rubric must now
  quote the student's reasoning, and code checks each quote is in a student
  message. No quote: every idea gets 0 and the grader is not called.

## The bar

From the spec ("almost full", "no credit") and contracts decision 16: a
wrong-number case scores at least 85 in every sample with no idea credited lower
than in its right-number twin; a bare right result gets 0 on every idea in every
sample.

## Result

`gpt-5.1`, 4 samples per case, rule version `f0aefb573fd6`. Written cases only:
23 from the first run and 34 new ones, on packaged problems (fluids, calculus,
macroeconomics).

| check | result |
| --- | --- |
| wrong number (14 cases, 56 samples) | all 56 scored 88 or more. No idea's median credit is below the twin's. **In 2 samples one or two ideas got 0.85 where the twin's sample of the same number got 1.0** |
| bare result (22 cases, 88 samples) | **0 credit in all 88** |
| gate on the 35 non-bare cases (140 calls) | reasoning found in all 140 |
| gate on 34 one-line probes written for it (136 calls) | all judged correctly |
| wrong method (5 cases) | **2 cases lift a wrong idea** (below) |

12 of the 14 wrong-number cases reach the grader as text identical to their
twin's, so what separates them is the grader's own variation from call to call.
The other two differ only in the live tutor's tally state. One of the 2 samples
above is on identical text.

The grader samples and the final gate wording were measured in separate runs:
the grader prompt did not change after its samples (checked by sha256), and the
gate was then run over every case on its final wording. No single run exercises
the two together on the non-bare cases.

The gate wording was changed twice after seeing misses: it first let through "I
used the usual formula", then rejected a reason put in everyday words. 8 probes
written after the last change all passed.

## What fails

1. **Wrong method.** In two older cases the rule now credits a wrong idea more
   than the grader does with the rule off (median 0.6 to 0.85 where a pipe's
   speed change is backwards; 0 to 0.6 where every node gets weight 1). Scores:
   86 to 93 in the first, 86 to 81 in the second. The first run's wording did
   not do this.
2. **Problems whose ideas are numbers.** 10 stored local attempts, 2 samples
   each against 4 earlier rule-off samples: 4 unchanged, 6 lower (100 to 92,
   70 to 51, 100 to 83-85, 100 to 95-97, 100 to 98, 100 to 94-98). One dropped
   from Advanced to Intermediate in one sample. The rubric keeps its numbers
   while the student's are hidden, so an idea that is a numeric answer can read
   as unmet. The packaged problems have no such idea, so the written cases
   could not show this.

A one-sample probe of the two worst attempts with the same numbers hidden in the
rubric items too gave 70 and 100, their rule-off scores. That changes the grader
prompt, so it needs its own full replay and is **not** in the code.

Right-number answers in the trapezoid and midpoint cases score 88, not 100: the
grader gives 0.85 to a step shown only as hidden values.

## Also true

- One extra model call per graded attempt under the switch. A bare result costs
  only that call.
- Numbers written as words are not hidden.
- No staging data was read, and no real Done was run for this rework.
- Still required before any course: fix the two failures, replay, and Ishaan
  reads a sample of changed attempts.

## Spend

About $3.66 for this rework (upper bound; cached-input discount ignored). Row
files and the full detail are outside the repository, in
`~/.local/share/hoot-dev/apollo-stages/replay/rework/`.
