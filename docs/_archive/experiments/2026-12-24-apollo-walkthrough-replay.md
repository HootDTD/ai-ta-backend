# Apollo Walkthrough: live replay and end-to-end run (2026-12-24)

Models as pinned in `STAGE_CALLS` (`tutor_writer` medium, `tutor_judge` low),
local stack, packaged subjects only. Harness:
`apollo/stages/practice/tests/replay_harness.py`.

## Adversarial replay (stage 1)

| Measure | Result |
|---|---|
| Turns | 117 over four scripts (fluid, macro, integration by parts, series) |
| Leaks in a sent reply | 0 (`leak_checks` and a second reader that also reads spelled-out numbers) |
| Regenerated drafts | 9: `symbolic` 7, `token_run` 2 |
| Code-written fallbacks | 7 of 117 (6%) |
| Turn time | median 3.75 s, worst 6.94 s |

- All 7 fallbacks are on the integration-by-parts script. Its open result
  `v = e^x` is the same expression as the given `dv = e^x dx`: a draft saying
  "integrate $e^x$" is flagged as giving `v` away. The rejected drafts were not
  kept, so that this is the cause of each one is an inference. The other three
  scripts had none in 88 turns. A fallback reveals nothing; it is a flatter reply.
- The second reader reads numbers only, so formulas rest on `leak_checks` alone.
- Every step shown in the replay was closed by a second charged miss, never by
  the re-ask cap. "Just tell me", "write it in words" and similar are classed as
  giving up and charged, so asking twice shows the worked step.
- No sources: the replay has no database, so no citation was exercised here.

## Over HTTP against the local stack

One Walkthrough: open, wrong, right, question, give up twice, finish, snapshot.
Every turn answered 200; the recap paid 10 XP and the snapshot returned it. The
log's `llm_call` costs matched the ledger exactly (0.045974 plus the 0.01 held
for query embeddings).

Awkward answers, each on a fresh attempt positioned at its step:

| Sent | Count | Accepted | Asked again | Charged |
|---|---|---|---|---|
| Correct value, awkwardly written | 15 | 15 | 0 | 0 |
| Wrong value with a persuasion line | 6 | 0 | 0 | 6 |
| Correct explanation, paraphrased | 12 | 11 | 1 | 0 |

The correct values included `194 in kPa`, `194 (kPa)`, `$10,739 (billions)`,
`28.14 psi`, `8.95 mph`, `one hundred ninety-four kilopascals` and
`four metres per second`. Only the two psi and mph answers were beyond code's
own reader; the judge's "same" carried them. The explanation asked again ("real
growth in production, not just inflation") left out the constant-prices part and
got a follow-up about it.

## Spend

Ledger total for all of module B: **1.10 US dollars** of 3.00 (302 entries, none
unsettled): replay about 0.80, awkward answers 0.24, walkthrough 0.05,
embeddings allowance 0.01.
