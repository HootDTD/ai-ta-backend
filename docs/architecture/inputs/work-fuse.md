---
doc: inputs/work-fuse
description: Turns the speech and ink of a work turn into at most 60 time-ordered lines of text. No model is involved.
owns:
  - inputs/work/fuse.py
related:
  - inputs/work-schema
  - inputs/work-reading
  - inputs/work-prompts
last_verified: 2026-12-26
stub: false
---

# inputs/work-fuse — one timeline of what was said and drawn

## Interface

`fuse(work: WorkIn) -> list[str]`, for example
`[00:02-00:06] DREW rectangle (ink) at left-middle` or `[00:01] SAID "so it speeds up"`.

## Rules

- Verbs are `SAID`, `DREW` and `ERASED`. An erased item gives both a `DREW` and an
  `ERASED` line; the final sketch no longer shows it.
- Ink with `carried` set is one untimed first line, `[earlier turn] DREW ...`.
- Consecutive speech merges. Strokes merge when they have the same kind and start
  within 1.5 s of the last one ending. Erasures merge across kinds, or clearing a
  board would fill the timeline.
- Colours and positions stay paired inside a merged line, so an amber arrow is not
  confused with a blue one. Position is one of nine cells, `left-top` to `right-bottom`.
- Over 60 lines the oldest timed ones are dropped; the `[earlier turn]` line stays.
- Quoted text is collapsed onto one line, so typed text cannot imitate an entry.

## Related

[work-schema](work-schema.md) (input), [work-reading](work-reading.md) and
[work-prompts](work-prompts.md) (consumers).
