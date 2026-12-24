---
doc: apollo/stages/practice/_index
description: Router for the practice stages (1 Walkthrough, 2 Guided, 3 Coached).
owns:
  - apollo/stages/practice/__init__.py
related:
  - apollo/stages/practice/routes
  - apollo/stages/_index
  - apollo/stages/model
last_verified: 2026-12-24
stub: false
---

# apollo / stages / practice

**Parent router:** [`stages/_index`](../_index.md).

The package `__init__.py` holds only `SERVED_STAGES`: `(1,)`, Walkthrough. Guided
and Coached are not served yet. `implemented_stages()` and the turn read it at
call time.

## Leaf docs

| Doc | One-liner | Owns |
|---|---|---|
| [routes](routes.md) | Turn API (JSON and SSE), the order of a turn, session-snapshot additions | `routes.py`, `turn.py`, `stream.py`, `snapshot.py` |
| [engine](engine.md) | Stored state, what a turn decides, the practice view | `state.py`, `engine.py`, `view.py` |
| [coached](coached.md) | Stage 3: plan, own order, three hints, when a miss is charged | `coached.py` |
| [turn-store](turn-store.md) | A turn's transactions; completion, recap and XP | `turn_store.py`, `finish.py` |
| [sources-and-leaks](sources-and-leaks.md) | Leak checks on Hoot's text (code and one model check); a step's sources and chips; formula names | `leak_checks.py`, `draft_check.py`, `citations.py`, `formula_names.py` |
| [tutor](tutor.md) | Hoot's judge and writer calls, their payloads, the code-written fallback | `tutor.py`, `tutor_prompt.py` |
