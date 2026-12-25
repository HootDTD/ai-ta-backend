# Grading on reasoning, rework: replay result (2026-12-24)

**On the written cases a bare result now gets no credit, and a wrong number now
keeps at least 88. The switch should still stay off**: two other checks fail
(below), and read sample for sample the wrong-number bar is missed in 2 of 56
samples. Nothing was switched on.

The [first result](2026-12-24-apollo-grading-on-reasoning.md) showed that a
prompt rule alone failed both patterns. This rework adds two code guards, both
only under the switch:

- **Hidden numbers.** The grader sees `#` for the numbers the dialogue worked
  out, so a wrong-number attempt and its right-number twin are usually the same
  input, and a bare result cannot be seen to be right. What stays visible is
  listed under "What stays visible".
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
macroeconomics). The 4 cases added after review are reported separately below.

| check | result |
| --- | --- |
| wrong number (14 cases, 56 samples) | all 56 scored 88 or more. No idea's median credit is below the twin's. **In 2 samples one or two ideas got 0.85 where the twin's sample of the same number got 1.0** |
| bare result (22 cases, 88 samples) | **0 credit in all 88** |
| gate on the 35 non-bare cases (140 calls) | reasoning found in all 140 |
| gate on 34 one-line probes written for it (136 calls) | all judged correctly |
| wrong method (5 cases) | **2 cases lift a wrong idea** (below) |

12 of those 14 wrong-number cases reach the grader as text identical to their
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

## After review: decimals and fractions

The review found that `.75` and `1/4` were not hidden. With a fully explained
improper integral, `.75` against `.5` cost 0.15 on one idea in 8 of 8 samples,
and `1/4` against `1/2` in 4 of 4. Both forms are now hidden. A fraction counts
as a result only when punctuation or the end of the message follows it, so
`1/2 rho v^2` stays.

| re-measured | result |
| --- | --- |
| 2 new twin pairs (leading decimal, fraction), 3 samples each | all 12 scored 96, with identical credit on every idea |
| `ratio_terse`, the one older case whose grader input changed, 4 samples | **100 before, 96 now**: its `Limit: 1/2.` reads `Limit: #.`, and that step gets 0.85 in all 4 |

The grader input of every other case is unchanged.

## What stays visible

A wrong value written in one of these ways still reaches the grader, so it can
cost credit:

- a value equal to one the problem states;
- an exponent;
- 0 to 4 or 100 beside an operator or a symbol;
- a fraction followed by anything but punctuation (`3/2 m/s`), or straight after
  `*`, `/`, `^` or `)`;
- a minus sign that does not follow `=` or a near-equals sign (the digits are
  hidden, the sign is not);
- a number written in words.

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
- No staging data was read, and no real Done was run for this rework.
- Still required before any course: fix the two failures, replay, and Ishaan
  reads a sample of changed attempts.

## Spend

About $3.80 for building this rework (upper bound; cached-input discount ignored), and $0.74 for its review. Row
files and the full detail are outside the repository, in
`~/.local/share/hoot-dev/apollo-stages/replay/rework/`.
