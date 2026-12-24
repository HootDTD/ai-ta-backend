---
doc: apollo/stages/exam/_index
description: Router for the Exam (stage 5).
owns:
  - apollo/stages/exam/__init__.py
related:
  - apollo/stages/exam/routes
  - apollo/stages/_index
  - apollo/stages/model
last_verified: 2026-12-24
stub: false
---

# apollo / stages / exam

**Parent router:** [`stages/_index`](../_index.md).

The package `__init__.py` holds only `SERVED_STAGES`, empty until stage 5 is
served; `implemented_stages()` reads it at call time.

## Leaf docs

| Doc | One-liner | Owns |
|---|---|---|
| [routes](routes.md) | Message route and verdict check; snapshot additions and submit (stubs) | `message.py`, `routes.py`, `snapshot.py`, `submit.py`, `verdicts.py` |
