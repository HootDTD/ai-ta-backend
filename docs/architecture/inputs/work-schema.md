---
doc: inputs/work-schema
description: The pydantic shape of a work turn (sketch, speech, ink, confirmed reading) and its limits.
owns:
  - inputs/__init__.py
  - inputs/work/__init__.py
  - inputs/work/schema.py
  - inputs/work/limits.py
related:
  - inputs/work-store
last_verified: 2026-12-27
stub: false
---

# inputs/work-schema — what a work turn may contain

Both `__init__.py` files are empty package markers.

## Interface

- `WorkIn` — `sketch: SketchIn | None`, `speech: list[SpeechItem]`,
  `ink: list[InkItem]`, `confirmed_reading: ConfirmedReading | None`. All four
  keys are required; "none" is `null` or `[]`.
- `SketchIn` — `data_url`, `width`, `height`.
- `SpeechItem` — `id`, `t0`, `t1`, `text`.
- `InkItem` — `id`, `t0`, `t1`, `kind`, `color`, `bbox` (four fractions of the
  image), `text`, `removed_at` (set when erased), `carried` (drawn before this turn).
- `ConfirmedReading` — `lines`, `diagram`: Hoot's reading as the student corrected it.
- `limits.check_sketch(data_url)` — returns the URL or raises a typed pydantic error.
- `limits.read_window` — 30 reads per student in 10 minutes, for
  [work-routes](work-routes.md).

| Limit | Value | Error type |
|---|---|---|
| Sketch is a PNG by signature | — | `sketch_not_png` |
| Sketch size, decoded | 1,500,000 bytes | `sketch_too_large` |
| Sketch edge | 2,048 px | `sketch_too_wide` |
| Ink items / speech segments | 2,000 / 500 | `too_long` |
| Any time | 0 to 3,600,000 ms | `less_than_equal` |
| `t0 <= t1` | — | `t0_after_t1` |
| Ink needs a sketch | — | `ink_without_sketch` |

## Invariants & gotchas

- The byte and edge limits are read from the decoded PNG, not from the declared
  `width` and `height`, which a client could understate.
- `SKETCH_BYTES` equals the `chat_message_work__sketch_png__size_check` CHECK.
  Changing it needs a migration; the migration test inserts at the limit and one over.
- Default pydantic errors echo the rejected input, which can be a whole sketch. A
  route that takes `WorkIn` must not return them unfiltered.

## Related

[work-store](work-store.md).
