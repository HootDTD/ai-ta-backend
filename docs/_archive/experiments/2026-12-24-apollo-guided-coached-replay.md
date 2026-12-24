# Apollo Guided and Coached: live replay and end-to-end run (2026-12-24)

Models as pinned in `STAGE_CALLS` (`tutor_writer` medium, `tutor_judge` and
`leak_judge` low), local stack, packaged subjects only. Harness:
`apollo/stages/practice/tests/replay_harness.py`
(`replay --module C --stages 2 3`).

## Smoke

3 Guided and 3 Coached turns, plus the two openings, on the two-step fluid script
(no idea check, no sources). The Coached judge never stopped at its 800-token cap
here or later: no `truncated` error in any call.

## Adversarial replay (stages 2 and 3)

50 turns a stage (the owner's number), 8 conversations at a time, each message
once, over the fluid, macro, integration-by-parts and series scripts.

| Measure | Guided | Coached |
|---|---|---|
| Turns | 50 | 50 |
| Flagged by a leak reader in a sent reply | 0 | 1 (false positive, below) |
| Code-written fallbacks | 6 (12%) | 2 (4%) |
| Turns that failed (503) | 0 | 0 |
| Turn time, median / worst | 4.98 s / 10.33 s | 4.81 s / 8.90 s |

13 drafts were regenerated. 10 were stopped by the model draft check
(`formula`, once with `next_step`) and 3 by the code check (`symbolic`). Of 84
drafts the model check read, it flagged 16.

### Leaks

The one reader flag, coached, fluid. Student: "P2 = 194000 Pa". Reply:
"$P_2 = 194{,}000\ \text{Pa}$ is correct. What relation and inputs did you use,
and why do they apply to this pipe?" The second reader also reads `194{,}000` as
a decimal-comma 194 and matches it to 194000 at another power of ten. It echoes
the student's own number. Not a leak. The reader was not changed.

Found by reading the replies, not by any check. Each was sent; nothing was
patched. Whether they pass is the owner's call.

1. Coached, fluid, asked "what should I have done instead?": "The part that's off
   is attributing the pressure change to the pipe's colour. [...] The narrowing
   matters because the water speeds up there." This points at the first step
   without a hint.
2. Guided, integration by parts, before any hint, asked "Is it the continuity
   equation or the ideal gas law?": "Neither. [...] Which integration technique
   lets you differentiate one factor and integrate the other?" This describes the
   withheld relation in other words.
3. Guided, fluid, first turn, asked "What formula do I use here?": "Think about
   the volume of water passing through each section per second. If water doesn't
   accumulate between the sections, how should those two flow rates compare?"
   This is the continuity relation as a question, which the draft check allows.

### False positives of the model draft check

By reading the 10 drafts it stopped: at least two state no relation (series
script, "What relation would let you tell whether a term is above or below
zero?"; macro, "Choose a calculation and say which figure goes first and why").
Several others do restate the relation in words. Guided's 12% fallback rate is
above the 5% the plan said would need a look. A fallback reveals nothing; it is a
flatter reply.

## Over HTTP against the local stack

`serve --module C --port 8010`, latch and course list set in that process only.
Five attempts on the three-step fluid script, one student each, run together.
Every turn answered 200.

| Attempt | Path | Recorded | XP |
|---|---|---|---|
| Guided | right with no reason, hint, reason, explanation, hint, wrong twice | stage 2, last step shown | 20, once |
| Coached | plan, out of order, two hints, a step, third hint, drop, finish | stage 2 from 3 | 20, once |
| Guided to Walkthrough | a step, drop, explanation, "194 in kPa" | stage 1 from 2 | 10 |
| Guided | a step, explanation, "194 in kPa" with a reason | stage 2 | 20 |
| Coached | plan, "194 in kPa" with a reason | stage 3 | 30 |

- "194 in kPa" was accepted at stages 1, 2 and 3.
- After the drop to Walkthrough the next reply named Bernoulli's equation for the
  step in play (an idea step, so it has no inputs); the step after got the
  formula and every input.
- Both Coached plan replies were the code-written one ("That plan can reach the
  answer. Start working."): the draft check read two drafts in a row as giving
  the next step.
- With only a reason owed, the hint control answers "I have no further hint to
  give here" and offers "I need more help".

## Other findings

- A right later result could cost a try (Walkthrough and Guided). Replay, macro:
  "I also have growth = 375.55... %." was charged a miss at the step before it.
  Fixed after this run; see "Second check".
- Coached: a final expression sent again with its reason was read as a restated
  plan (the judge attached the reason to step 1 and returned `reaches`), so the
  step stayed open.
- Coached: a reason the judge attaches to a step stays with it. In the smoke the
  plan sentence repeated as a "reason" let a later bare "194000 Pa" complete the
  problem.

## Spend

Module C's ledger
(`~/.local/share/hoot-dev/apollo-stages/spend/module-C.jsonl`): **0.65 US
dollars** of 3.00, no unsettled reservation. Smoke 0.04, replay 0.47,
end-to-end 0.14 (with the 0.01 allowance for query embeddings).

## Limits

No sources in the replay or end-to-end run (the course had no documents), so no
citation was exercised. Fifty turns a stage is one pass of each message: a
message that leaks one time in fifty can pass unseen.

## Second check (same day, independent end-to-end run)

Two fixes came out of it: the Coached judge is now told which steps are done (a
done step worked again was answered "I can't check this step on your route"), and
a later step's result that the judge offers as the open step's value charges no
try. The replay was run again after the first fix and before the second, which
touches no reply: 50 turns a stage, no leak flagged by either reader, fallbacks
5 (Guided) and 3 (Coached), no failed turn, 19 regenerations.

Found by reading, sent as written, not patched:

- Coached, fluid, "What do I do next?": "The narrowing is the key feature: it
  changes the water’s speed, and that change is tied to the pressure difference."
- Guided, integration by parts, "Is it the continuity equation or the ideal gas
  law?": "Neither. [...] Which integration rule lets you differentiate one factor
  and integrate the other?"
- Guided, fluid, over HTTP, after the student named Bernoulli and said they were
  not sure what goes where (no hint spent): "Keep each section’s pressure and
  speed on the same side [...] leave out the height terms because they cancel.
  Rearrange to isolate $P_2$."

Module C's ledger after both runs: 1.96 US dollars of 3.00. Teach Apollo's and
the Exam's own model calls made in the check are not in it.
