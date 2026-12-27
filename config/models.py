"""Pinned platform model configuration (2026-07 flag reset).

``MAIN_MODEL`` / ``MAIN_REASONING_EFFORT`` used to be Railway env vars read at
~15 call sites with drifting defaults (gpt-4o here, gpt-5 there). The flag
reset hardcodes the single served value: changing a model is now a code
change + deploy, by design. Per-surface env overrides that layer ON TOP of
these constants (``APOLLO_MODEL``, ``APOLLO_CHEAP_MODEL``,
``VISION_ANSWER_MODEL``, ``APOLLO_UNIFIED_QUESTION_MODEL``, ``REPORTS_MODEL``)
are unchanged and still resolve from the environment.
"""

from decimal import Decimal

MAIN_MODEL: str = "gpt-5.1"
MAIN_REASONING_EFFORT: str = "low"

# Model calls of the Apollo stages and of the whiteboard and speech inputs, made only through
# apollo/agent/structured_llm.py. Code constants, no env override.
# purpose: (model, reasoning_effort, max_completion_tokens, timeout_s)
# script_writer is three times the worst of 44 live calls (5,490 tokens, 62 s).
# The authoring rows come from the writer comparison (12 problems): three times
# the largest sol reply (9,023 tokens, 101 s) and cold solve (578, 7 s), never
# under 1,000 tokens or 30 s for a check, whose measured replies are tiny.
# work_reader and live_observer are not measured yet.
STAGE_CALLS: dict[str, tuple[str, str, int, float]] = {
    "tutor_writer": ("gpt-6.2-sol", "medium", 1500, 20.0),
    "tutor_judge": ("gpt-6.2-sol", "low", 800, 15.0),
    "script_writer": ("gpt-6.2-sol", "high", 17000, 190.0),
    "problem_writer": ("gpt-6.2-sol", "high", 27000, 310.0),
    "cold_solve": ("gpt-6.2-sol", "high", 1800, 30.0),
    "idea_compare": ("gpt-6.2-sol", "low", 1000, 30.0),
    "leak_judge": ("gpt-6.2-sol", "low", 1000, 30.0),
    "number_reader": ("gpt-6.2-sol", "low", 1000, 8.0),
    "work_reader": ("gpt-6.2-sol", "low", 4000, 30.0),
    "live_observer": ("gpt-6.2-sol", "low", 1000, 15.0),
}

STAGE_CALL_CEILING: frozenset[tuple[str, str]] = frozenset(
    {
        ("gpt-6.2-sol", "low"),
        ("gpt-6.2-sol", "medium"),
        ("gpt-6.2-sol", "high"),
        ("gpt-6.3-astra", "low"),
        ("gpt-6.3-astra", "medium"),
    }
)

# (input, cached input, output) USD per million tokens, OpenAI pricing page 2026-12-23
STAGE_MODEL_PRICES_USD_PER_MTOK: dict[str, tuple[Decimal, Decimal, Decimal]] = {
    "gpt-6.2-sol": (Decimal("2"), Decimal("0.10"), Decimal("10")),
    "gpt-6.3-astra": (Decimal("8"), Decimal("0.40"), Decimal("40")),
}
