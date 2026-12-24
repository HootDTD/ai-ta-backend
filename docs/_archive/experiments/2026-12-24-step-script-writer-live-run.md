# Step-script writer: first live run (2026-12-24)

`gpt-6.2-sol` at high effort, against the local stack.

## What came out

| Set | Problems | Usable on the first run | Usable after prompt fixes |
|---|---|---|---|
| Course 1 (econ), written to the local database | 24 | 22 | 24 |
| Packaged problems, not stored | 8 (2 fluid, 2 macro, 4 calculus) | 7 | 8 |

7 of the 24 course scripts needed the one repair call on the first run.

## Why scripts were unusable

All were gaps in the writer's prompt. No evaluator rule was changed.

| Problem | Reason | Fix |
|---|---|---|
| Trapezoidal rule with rounded nodes (packaged) | The script rounded nodes with `floor`, so the reference equation left 5e-6 over | Never round inside an expression |
| Course problem 46 | A value at the starting bundle reused the reference solution's symbol, which means the value at the optimum | Give it its own symbol |
| Course problem 40, first run | `diff` inside a symbolic check, twice | No calculus in a symbolic check |
| Course problem 40, second run | Letters in a symbolic expression were not listed as inputs | Say so for symbolic checks; several letters means an `idea` check |

## Cost and time

| | Dollars per script | Seconds of model time per script |
|---|---|---|
| Course 1, mean / median / max | 0.057 / 0.047 / 0.117 | 54 / 44 / 108 |
| Packaged, mean / median / max | 0.025 / 0.016 / 0.047 | 27 / 17 / 47 |

- 44 logged calls cost $1.80. The three earlier schema probes were not logged
  and are not in that figure.
- The largest reply was 5,490 tokens and the slowest call 62 s. The
  `script_writer` cap and timeout are now three times those.

## How much code checked (24 course scripts)

- 103 numeric checks. 30 are `weak`: the value is already visible in the problem
  or its inputs, so a scan for it in Hoot's reply means nothing.
- 60 reference equations passed the residual check. 32 were not checkable, in 13
  scripts. Every script had at least one checked equation.
- Every stored final answer equals the problem's own.
- Packaged calculus: the function-valued and integer-by-inequality scripts had
  no checkable equation, and the prose-verdict one has no numbers. The first two
  rest on the scripts' own expressions.

## What the schema could not express

- A symbolic check is a function of one variable. A formula in several letters
  (a general rate of substitution, say) becomes an `idea` check, judged by the
  model call and not by code.
- "This function is the derivative of that one": a symbolic check has no
  calculus, so `equals` compares two hand-written forms. Nothing ties
  `verify.of` to the problem's real function.
- A variable of a symbolic check or a calculus call has no LaTeX name, so worked
  lines print `x1`, not x with a subscript.
- Rounded working ("round each node to 4 places") has no form. The unrounded
  value is stored and rule 10 accepts the student's rounding.
- One quantity at two points needs two symbols, with nothing linking the second
  to the reference solution.
- No course script used a `material` input.
