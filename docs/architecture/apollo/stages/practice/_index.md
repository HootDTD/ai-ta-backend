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

The package `__init__.py` holds only `SERVED_STAGES`, empty until stage 1 to 3 is
served; `implemented_stages()` reads it at call time.

## Leaf docs

| Doc | One-liner | Owns |
|---|---|---|
| [routes](routes.md) | Router (empty), session-snapshot additions | `routes.py`, `snapshot.py` |
| [engine](engine.md) | Stored state, what a turn decides, the practice view | `state.py`, `engine.py`, `view.py` |
| [turn-store](turn-store.md) | A turn's transactions; completion, recap and XP | `turn_store.py`, `finish.py` |
| [sources-and-leaks](sources-and-leaks.md) | Leak checks on Hoot's text; a step's sources and chips | `leak_checks.py`, `citations.py` |
| [tutor](tutor.md) | Hoot's judge and writer calls, their payloads, the code-written fallback | `tutor.py`, `tutor_prompt.py` |
