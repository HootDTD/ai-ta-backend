"""Algorithmic engagement insights for the teacher class-performance payload.

Everything here is **deterministic and LLM/Neo4j-free** — plain statistics over
rows the live tutoring / grading paths already persist:

- engagement (``app.tutoring_messages``, ``role='student'``, course-scoped, the
  student teaching turns — the Apollo side is ``role='apollo'``);
- retry / first-vs-best over graded attempts (first = lowest ``pa.id``, best =
  the best-wins row, the same served-grade semantics `performance.py` uses
  everywhere);
- repeated misconceptions (``internal.grading_runs.grader_payload ->
  'misconceptions'``, the canonical artifact array — read-only, never re-graded).

The stat helpers (`pearson`, `spearman`, `median`, …) and the aggregation /
flag / insight builders are **pure functions on plain lists**, so the validity
anchors (`tests/`) exercise them with hand-computed fixtures and no database.
Only the three thin ``load_*`` coroutines touch the session; they own no grading
logic — they read rows and hand them to the pure functions. `performance.py`
passes its own ``_SCORE_EXPR`` into `load_problem_aggregates` so the served-grade
expression is defined in exactly one place (no import cycle, no duplication).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.projections.practice_filter import (
    practice_attempt_filter,
    practice_message_filter,
)

# --- flag / suppression thresholds (all algorithmic, one authority) ---------

# Correlation + effort quartiles are statistically meaningless on a handful of
# students; both are suppressed (whole block null) below this population size.
MIN_CORRELATION_N = 8

# low_effort: engaged (>= this many teaching turns) but one-liner explanations
# (median words per message below the floor).
LOW_EFFORT_MIN_TURNS = 3
LOW_EFFORT_MAX_MEDIAN_WORDS = 8

# gave_up: a problem whose best graded score never cleared this floor, abandoned
# (no further attempt after the one that produced that best).
GAVE_UP_MAX_BEST = 60

# grinding: sustained retries (>= this many graded attempts) with effectively no
# improvement (best - first at or below this margin).
GRINDING_MIN_ATTEMPTS = 3
GRINDING_MAX_GAIN = 2

# rapid_retry: a retry spaced closer than this is a reword, not rework. The
# pilot's observed inter-attempt gaps (42 s .. 22 min) straddle 300 s, so this
# catches the smell without flagging genuine rework.
RAPID_RETRY_MAX_SECONDS = 300
# ...that nonetheless jumped at least one whole letter band. Pure arithmetic,
# no letter import: the WIDEST band in rubric.LETTER_BANDS (F = [0, 30)) is
# exactly 30 wide and every other band is narrower, so a gain of 30 always
# crosses at least one boundary. Both constants are tunable — changing either
# changes no stored data.
RAPID_RETRY_MIN_GAIN = 30.0

# repeated_misconception (Apollo P3.2 §2.5): the SAME canonical_key stood
# uncorrected in at least this many of a student's GRADED attempts at one
# problem — they are not converging on the thing they keep getting wrong.
REPEATED_MISCONCEPTION_MIN_ATTEMPTS = 2

# The marker an entry persisted BELOW wrongness level 3 carries
# (``apollo.handlers.done.SHADOW_MISCONCEPTION_KEY``). Re-spelled rather than
# imported to keep this pure module out of the ``done`` -> Neo4j import chain
# (same convention as ``projections/scorecard``'s status markers); the spellings
# are pinned equal by ``tests/test_misconception_surfaces_light_up.py``.
SHADOW_MISCONCEPTION_KEY = "shadow"

# The SQL twin of ``teacher_visible_misconception``, byte-identical to
# ``classroom._TEACHER_VISIBLE_MISCONCEPTION_SQL`` (pinned equal by test). It is
# a PRE-FILTER, not the authority: the pure function still decides on every row
# the loader returns, so the two can only ever agree or the SQL be stricter.
#
# Why it is worth having twice. At wrongness levels 1-2 EVERY persisted entry is
# shadow-marked, so without this predicate the loader ships the whole course's
# misconception corpus over the pooler on every teacher page load and then
# discards 100% of it in Python. Those are precisely the rungs this feature
# ships at. `IS DISTINCT FROM 'true'` (not `!= 'true'`) because `->>` on an
# absent key is NULL: every pre-P3.2 row, which carries neither key, still counts.
_TEACHER_VISIBLE_MISCONCEPTION_SQL = f"""
                  AND (misc ->> '{SHADOW_MISCONCEPTION_KEY}') IS DISTINCT FROM 'true'
                  AND (misc ->> 'resolved') IS DISTINCT FROM 'true'
"""


class ProblemAgg(NamedTuple):
    """One (student, problem) pair's graded-attempt shape."""

    problem_id: int
    graded_count: int
    first_score: float  # score of the lowest-id graded attempt
    best_score: float  # best-wins score (max, latest id breaks ties)
    best_is_last: bool  # no attempt of ANY result came after the best-producing one
    # P3.3 DISPLAY-ONLY spacing (None unless a created_at side map is threaded
    # in): median/min consecutive gap between this pair's graded attempts, and
    # first-attempt-to-best-attempt elapsed seconds. Defaulted so every
    # pre-P3.3 construction and fixture stays valid.
    median_gap_seconds: float | None = None
    min_gap_seconds: float | None = None
    first_to_best_seconds: float | None = None
    # P3.2: this pair carried the SAME uncorrected misconception across
    # >= REPEATED_MISCONCEPTION_MIN_ATTEMPTS graded attempts. Filled only when
    # the `repeated_misconception_pairs` side map is threaded in; defaulted so
    # every pre-P3.2 construction and fixture stays valid and yields today's
    # five flags exactly.
    repeated_misconception: bool = False


def _round1(value: float) -> float:
    return round(float(value), 1)


# --- pure statistics (validity anchors) -------------------------------------


def mean(values: list[float]) -> float:
    """Arithmetic mean; caller guarantees a non-empty list."""
    return sum(values) / len(values)


def median(values: list[float]) -> float | None:
    """Median of the values, or None for an empty list."""
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        return None
    mid = n // 2
    if n % 2 == 1:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def pearson(xs: list[float], ys: list[float]) -> float:
    """Pearson product-moment correlation. Returns 0.0 when either variable is
    constant (zero variance — correlation undefined, reported as no signal)."""
    n = len(xs)
    if n == 0:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0.0 or dy == 0.0:
        return 0.0
    return num / (dx * dy)


def _average_ranks(values: list[float]) -> list[float]:
    """1-based ranks with ties assigned the average of the tied positions."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0  # positions i..j (0-based) -> 1-based mean
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float:
    """Spearman rank correlation = Pearson on average ranks (ties averaged)."""
    return pearson(_average_ranks(xs), _average_ranks(ys))


def word_count(content: str) -> int:
    """Whitespace-split word count of a message body."""
    return len(content.split())


def gap_seconds(timestamps: list[datetime]) -> list[float]:
    """Consecutive gaps, in seconds, between one (student, problem) pair's
    graded-attempt timestamps: N stamps -> N-1 gaps (0 or 1 stamp -> none).

    Deltas are ABSOLUTE magnitudes. The caller's contract is ascending attempt
    id — never a sort by time, because ``created_at`` is display-only and must
    never become an ordering key (best-wins is keyed on ``pa.id``) — so a
    clock-skewed row reports a real duration instead of a negative one. The
    deltas are TZ-free absolute durations; never bucket one by local date."""
    return [
        abs((timestamps[i] - timestamps[i - 1]).total_seconds()) for i in range(1, len(timestamps))
    ]


# --- pure aggregations ------------------------------------------------------


def engagement_by_student(
    message_rows: list[tuple[str, str]],
) -> dict[str, dict[str, Any]]:
    """Fold raw ``(user_id, content)`` student messages into per-student
    ``{teaching_turns, median_words}``."""
    words_by_user: dict[str, list[int]] = {}
    for user_id, content in message_rows:
        words_by_user.setdefault(user_id, []).append(word_count(content))
    result: dict[str, dict[str, Any]] = {}
    for user_id, words in words_by_user.items():
        med = median([float(w) for w in words])
        result[user_id] = {
            "teaching_turns": len(words),
            "median_words": _round1(med) if med is not None else None,
        }
    return result


def _pair_timings(
    attempt_ids: list[int],
    best_id: int,
    created_at_by_attempt: dict[int, datetime] | None,
) -> dict[str, float | None]:
    """The three DISPLAY-ONLY timing fields for ONE (student, problem) pair.

    Stamps are read in ascending ATTEMPT-ID order — id order is the best-wins
    authority, and ``created_at`` must never become an ordering key. All-None
    when no side map is threaded in (every pure fixture) or the pair's stamps
    are absent, so timing can never fabricate a number it doesn't have."""
    timings: dict[str, float | None] = {
        "median_gap_seconds": None,
        "min_gap_seconds": None,
        "first_to_best_seconds": None,
    }
    if not created_at_by_attempt:
        return timings
    ordered_ids = sorted(attempt_ids)
    stamps = [created_at_by_attempt[aid] for aid in ordered_ids if aid in created_at_by_attempt]
    gaps = gap_seconds(stamps)
    if gaps:
        med = median(gaps)
        timings["median_gap_seconds"] = _round1(med) if med is not None else None
        timings["min_gap_seconds"] = _round1(min(gaps))
    first_at = created_at_by_attempt.get(ordered_ids[0])
    best_at = created_at_by_attempt.get(best_id)
    if first_at is not None and best_at is not None:
        # currently unconsumed; candidate input for P3.2 (wrongness signal) — drop if still unread then.
        timings["first_to_best_seconds"] = _round1(abs((best_at - first_at).total_seconds()))
    return timings


def _marked_true(value: Any) -> bool:
    """JSON ``true``, whichever projection delivered it. ``jsonb_array_elements``
    hands Python a real ``bool``; the ``->>`` text projection the S9 reader uses
    hands back the STRING ``"true"``. Anything else — absent key, ``False``,
    ``"false"``, a number — is not a mark."""
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() == "true"


def teacher_visible_misconception(entry: Mapping[str, Any]) -> bool:
    """Whether ONE ``grader_payload -> 'misconceptions'`` entry may reach a
    teacher surface — the pure twin of
    ``classroom._TEACHER_VISIBLE_MISCONCEPTION_SQL``, and the reason the flag
    below is a level-3 surface even though the array is written from level 1.

    Excluded: entries marked ``shadow`` (written below wrongness level 3, where
    S10 serves nothing) and ``resolved`` ones (a contradiction the student
    FIXED, persisted only for the decision-7 XP dedup — a success, not an
    attention signal). An entry with neither key is KEPT, so every pre-P3.2 row
    still counts."""
    return (
        bool(entry.get("canonical_key"))
        and not _marked_true(entry.get(SHADOW_MISCONCEPTION_KEY))
        and not _marked_true(entry.get("resolved"))
    )


def repeated_misconception_pairs(
    entry_rows: list[tuple[str, int, int, Mapping[str, Any]]],
    min_attempts: int = REPEATED_MISCONCEPTION_MIN_ATTEMPTS,
) -> set[tuple[str, int]]:
    """Fold ``(user_id, problem_id, attempt_id, misconception_entry)`` rows into
    the set of ``(user_id, problem_id)`` pairs where ONE ``canonical_key`` stood
    teacher-visible across >= ``min_attempts`` DISTINCT graded attempts.

    Distinct ATTEMPTS, never rows: an attempt whose array happened to repeat a
    key, or a second artifact row for the same attempt, must not look like a
    second attempt. Pure — the loader below only supplies rows."""
    attempts_by_key: dict[tuple[str, int, str], set[int]] = {}
    for user_id, problem_id, attempt_id, entry in entry_rows:
        if not teacher_visible_misconception(entry):
            continue
        key = (user_id, problem_id, str(entry["canonical_key"]))
        attempts_by_key.setdefault(key, set()).add(attempt_id)
    return {
        (user_id, problem_id)
        for (user_id, problem_id, _key), attempts in attempts_by_key.items()
        if len(attempts) >= min_attempts
    }


def problem_aggregates(
    attempt_rows: list[tuple[str, int, int, float]],
    latest_attempt_ids: dict[tuple[str, int], int] | None = None,
    created_at_by_attempt: dict[int, datetime] | None = None,
    repeated_pairs: Collection[tuple[str, int]] | None = None,
) -> dict[str, list[ProblemAgg]]:
    """Fold ``(user_id, problem_id, attempt_id, score)`` graded-attempt rows
    into per-student ``ProblemAgg`` lists (one per (student, problem)).

    ``latest_attempt_ids`` maps each ``(user_id, problem_id)`` to the id of its
    latest attempt of **any result** (graded, ungraded, or in-progress). When
    supplied it drives ``best_is_last``, so a student who has since STARTED a
    new (still-ungraded) attempt after their best is not counted as having
    stopped — ``gave_up`` must not fire mid-retry. When omitted, ``best_is_last``
    falls back to the latest attempt among the graded rows given here.

    ``created_at_by_attempt`` maps a graded attempt id to its ``pa.created_at``.
    Supplied it fills the DISPLAY-ONLY timing fields (P3.3); omitted they stay
    None — an optional SIDE MAP, exactly like ``latest_attempt_ids``, so the
    4-tuple row shape (and every fixture built on it) is unchanged.

    ``repeated_pairs`` (P3.2) is the third such side map:
    ``load_repeated_misconception_pairs``' ``(user_id, problem_id)`` set. Absent
    it, every ``repeated_misconception`` is False and `student_flags` returns
    today's five flags exactly. A pair only appears here if it has graded
    attempts WITH a served score — the artifact rows alone never invent a
    ProblemAgg — so the flag is conservative by construction."""
    grouped: dict[tuple[str, int], list[tuple[int, float]]] = {}
    for user_id, problem_id, attempt_id, score in attempt_rows:
        grouped.setdefault((user_id, problem_id), []).append((attempt_id, float(score)))
    by_student: dict[str, list[ProblemAgg]] = {}
    for (user_id, problem_id), attempts in grouped.items():
        first_score = min(attempts, key=lambda a: a[0])[1]
        # best-wins: max score, latest id breaks ties (matches _SCORE_EXPR order).
        best_id, best_score = max(attempts, key=lambda a: (a[1], a[0]))
        graded_last_id = max(a[0] for a in attempts)
        # "Came after the best" counts a later attempt of ANY result, so a
        # still-ungraded retry (absent from these graded rows) clears the flag.
        last_id = (
            latest_attempt_ids.get((user_id, problem_id), graded_last_id)
            if latest_attempt_ids is not None
            else graded_last_id
        )
        timings = _pair_timings([a[0] for a in attempts], best_id, created_at_by_attempt)
        by_student.setdefault(user_id, []).append(
            ProblemAgg(
                problem_id=problem_id,
                graded_count=len(attempts),
                first_score=first_score,
                best_score=best_score,
                best_is_last=best_id == last_id,
                median_gap_seconds=timings["median_gap_seconds"],
                min_gap_seconds=timings["min_gap_seconds"],
                # currently unconsumed; candidate input for P3.2 (wrongness signal) — drop if still unread then.
                first_to_best_seconds=timings["first_to_best_seconds"],
                repeated_misconception=(
                    repeated_pairs is not None and (user_id, problem_id) in repeated_pairs
                ),
            )
        )
    return by_student


def retry_fields(aggs: list[ProblemAgg]) -> dict[str, Any]:
    """Per-student ``{problems_retried, avg_gain}`` over retried problems
    (>= 2 graded attempts)."""
    retried = [a for a in aggs if a.graded_count >= 2]
    avg_gain = _round1(mean([a.best_score - a.first_score for a in retried])) if retried else None
    return {"problems_retried": len(retried), "avg_gain": avg_gain}


def student_extras(
    *, attempts: int, engagement_core: dict[str, Any] | None, aggs: list[ProblemAgg]
) -> dict[str, Any]:
    """The per-student ``{engagement, flags}`` add-on. ``engagement_core``
    (teaching_turns / median_words) is None when the student has no tutoring
    messages; ``aggs`` is empty when they have no graded attempts."""
    core = engagement_core or {"teaching_turns": 0, "median_words": None}
    retry = retry_fields(aggs)
    return {
        "engagement": {
            "teaching_turns": core["teaching_turns"],
            "median_words": core["median_words"],
            "problems_retried": retry["problems_retried"],
            "avg_gain": retry["avg_gain"],
        },
        "flags": student_flags(
            attempts=attempts,
            teaching_turns=core["teaching_turns"],
            median_words=core["median_words"],
            aggs=aggs,
        ),
    }


def _is_rapid_flip(agg: ProblemAgg) -> bool:
    """The rapid-retry smell for ONE (student, problem) pair: a retry, spaced
    closer than ``RAPID_RETRY_MAX_SECONDS``, that gained at least a full letter
    band (``RAPID_RETRY_MIN_GAIN``). ONE predicate serves both the per-student
    ``rapid_retry`` flag and the class-level ``rapid_flips`` tally, so the two
    can never disagree. A pair with no timing (no side map, pre-P3.3 fixtures)
    never qualifies. The fast gap and the gain are measured over the pair as a
    whole, not necessarily over the same transition — on pairs with 3+ attempts
    this is a heuristic, not proof that one single retry did both."""
    return (
        agg.graded_count >= 2
        and agg.min_gap_seconds is not None
        and agg.min_gap_seconds < RAPID_RETRY_MAX_SECONDS
        and (agg.best_score - agg.first_score) >= RAPID_RETRY_MIN_GAIN
    )


def student_flags(
    *,
    attempts: int,
    teaching_turns: int,
    median_words: float | None,
    aggs: list[ProblemAgg],
) -> list[str]:
    """The six algorithmic attention flags, in a stable order.

    APPEND-ONLY: a new flag goes on the END and no existing flag's presence,
    spelling, or position may change — the teacher UI keys off these strings and
    an absent P3.2 payload must reproduce the original five exactly."""
    flags: list[str] = []
    if attempts == 0:
        flags.append("not_started")
    if (
        teaching_turns >= LOW_EFFORT_MIN_TURNS
        and median_words is not None
        and median_words < LOW_EFFORT_MAX_MEDIAN_WORDS
    ):
        flags.append("low_effort")
    if any(a.best_score < GAVE_UP_MAX_BEST and a.best_is_last for a in aggs):
        flags.append("gave_up")
    if any(
        a.graded_count >= GRINDING_MIN_ATTEMPTS
        and (a.best_score - a.first_score) <= GRINDING_MAX_GAIN
        for a in aggs
    ):
        flags.append("grinding")
    if any(_is_rapid_flip(a) for a in aggs):
        flags.append("rapid_retry")
    # P3.2 §2.5, teacher surface: the same claim stood uncorrected across two or
    # more graded attempts at one problem. Level-gated for free — the pairs come
    # from `teacher_visible_misconception`, which drops every entry persisted
    # below wrongness level 3.
    if any(a.repeated_misconception for a in aggs):
        flags.append("repeated_misconception")
    return flags


# --- pure insight builders --------------------------------------------------


def build_correlation(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Correlate teaching_turns vs avg_best over graded students. None below
    the minimum population (statistically meaningless)."""
    if len(points) < MIN_CORRELATION_N:
        return None
    turns = [float(p["turns"]) for p in points]
    grades = [float(p["avg_best"]) for p in points]
    return {
        "n": len(points),
        "pearson_r": round(pearson(turns, grades), 3),
        "spearman_rho": round(spearman(turns, grades), 3),
        "points": points,
    }


_QUARTILE_LABELS = {
    1: "Least effort",
    2: "Below average",
    3: "Above average",
    4: "Most effort",
}


def build_effort_quartiles(students: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Split graded students into teaching-turn quartiles (Q1 = fewest turns),
    each carrying its mean grade. None below the minimum population.

    Ties (equal ``teaching_turns``) break on ``user_id`` — a neutral,
    deterministic key that must NEVER be the grade. Sorting equal-effort
    students by grade would smear them across quartile boundaries and fabricate
    exactly the monotonic effort->grade gradient this chart exists to test for
    (constant-effort data would then show a rising staircase while Pearson r
    correctly reads 0)."""
    n = len(students)
    if n < MIN_CORRELATION_N:
        return None
    ordered = sorted(students, key=lambda s: (s["turns"], s["user_id"]))
    buckets: dict[int, list[dict[str, Any]]] = {1: [], 2: [], 3: [], 4: []}
    for i, student in enumerate(ordered):
        quartile = min(4, i * 4 // n + 1)
        buckets[quartile].append(student)
    return [
        {
            "quartile": q,
            "label": _QUARTILE_LABELS[q],
            "students": len(buckets[q]),
            "avg_grade": _round1(mean([s["avg_best"] for s in buckets[q]])),
        }
        for q in (1, 2, 3, 4)
    ]


def build_retry_payoff(
    aggregates: dict[str, list[ProblemAgg]],
) -> dict[str, Any] | None:
    """Class-wide first-vs-best over every retried (student, problem) pair.
    None when nobody retried a problem."""
    retried: list[ProblemAgg] = []
    students: set[str] = set()
    for user_id, aggs in aggregates.items():
        for agg in aggs:
            if agg.graded_count >= 2:
                retried.append(agg)
                students.add(user_id)
    if not retried:
        return None
    return {
        "students_retried": len(students),
        "avg_first": _round1(mean([a.first_score for a in retried])),
        "avg_best": _round1(mean([a.best_score for a in retried])),
        "avg_gain": _round1(mean([a.best_score - a.first_score for a in retried])),
    }


def build_retry_timing(
    aggregates: dict[str, list[ProblemAgg]],
) -> dict[str, Any] | None:
    """Class-wide SPACING over every retried (student, problem) pair: how many
    pairs were retried, the gap statistics across them — `median_gap_seconds`
    is the median of the per-pair MEDIAN gaps (not a pooled median of all raw
    gaps); `min_gap_seconds` is the min of per-pair mins, which IS the pooled
    minimum — and how many of them were rapid flips (`_is_rapid_flip` — the
    same predicate behind the per-student `rapid_retry` flag).

    Suppressed (None) under the SAME gate as `build_retry_payoff` — no pair
    with >= 2 graded attempts — so the two teacher strips appear and disappear
    together. Deliberately NOT gated on `MIN_CORRELATION_N`: that threshold
    suppresses population statistics (correlation, quartiles), whereas this is
    a per-pair signal that is meaningful at n=1. Pairs with no timestamps
    still count toward `pairs_retried` but contribute no gap statistic."""
    retried = [agg for aggs in aggregates.values() for agg in aggs if agg.graded_count >= 2]
    if not retried:
        return None
    medians = [a.median_gap_seconds for a in retried if a.median_gap_seconds is not None]
    mins = [a.min_gap_seconds for a in retried if a.min_gap_seconds is not None]
    overall_median = median(medians)
    return {
        "pairs_retried": len(retried),
        "median_gap_seconds": _round1(overall_median) if overall_median is not None else None,
        "min_gap_seconds": _round1(min(mins)) if mins else None,
        "rapid_flips": sum(1 for a in retried if _is_rapid_flip(a)),
    }


def build_insights(
    graded_students: list[dict[str, Any]],
    aggregates: dict[str, list[ProblemAgg]],
) -> dict[str, Any]:
    """Assemble the top-level ``insights`` block from the graded-student points
    (``{turns, avg_best, email}``) and the per-student problem aggregates."""
    return {
        "correlation": build_correlation(graded_students),
        "effort_quartiles": build_effort_quartiles(graded_students),
        "retry_payoff": build_retry_payoff(aggregates),
        "retry_timing": build_retry_timing(aggregates),
    }


# --- thin DB loaders (no grading logic) -------------------------------------


async def load_engagement(db: AsyncSession, *, search_space_id: int) -> dict[str, dict[str, Any]]:
    """Per-student engagement from ``app.tutoring_messages`` (student role,
    course-scoped). Attributed to the student via the owning session
    (``app.learning_activities.user_id`` — messages carry no user_id)."""
    rows = (
        (
            await db.execute(
                text(
                    f"""
                SELECT la.user_id AS user_id, tm.content AS content
                FROM app.tutoring_messages tm
                JOIN app.learning_activities la ON la.id = tm.learning_activity_id
                WHERE tm.course_id = :search_space_id
                  AND tm.role = 'student'{practice_message_filter()}
                """
                ),
                {"search_space_id": search_space_id},
            )
        )
        .mappings()
        .all()
    )
    return engagement_by_student([(str(r["user_id"]), r["content"] or "") for r in rows])


async def load_repeated_misconception_pairs(
    db: AsyncSession, *, search_space_id: int
) -> set[tuple[str, int]]:
    """``(user_id, problem_id)`` pairs carrying a REPEATED uncorrected
    misconception, read from the canonical artifact rows.

    Unrolls ``internal.grading_runs.grader_payload -> 'misconceptions'`` the same
    way ``classroom.struggle_signals`` and
    ``persistence.attempt_history.prior_wrongness_findings`` already do, guarded
    by ``jsonb_typeof(...) = 'array'`` so a malformed free-form payload yields
    zero rows instead of raising. Entries arrive as whole JSONB objects and the
    visibility/repeat decision is made by the PURE fold above — this coroutine
    owns no logic, exactly like the other two loaders; the SQL only PRE-FILTERS
    the invisible population (see ``_TEACHER_VISIBLE_MISCONCEPTION_SQL``), which
    is 100% of it at wrongness levels 1-2. Course-scoped and canonical-role
    only; roster-bounded, never a cross-course export."""
    rows = (
        (
            await db.execute(
                text(
                    f"""
                SELECT g.user_id AS user_id, g.problem_id AS problem_id,
                       g.attempt_id AS attempt_id, misc AS entry
                FROM internal.grading_runs g,
                     LATERAL jsonb_array_elements(
                         CASE
                             WHEN jsonb_typeof(g.grader_payload -> 'misconceptions') = 'array'
                             THEN g.grader_payload -> 'misconceptions'
                             ELSE '[]'::jsonb
                         END
                     ) AS misc
                WHERE g.course_id = :search_space_id
                  AND g.role = 'canonical'
                  AND misc ->> 'canonical_key' IS NOT NULL
                  {_TEACHER_VISIBLE_MISCONCEPTION_SQL}
                """
                ),
                {"search_space_id": search_space_id},
            )
        )
        .mappings()
        .all()
    )
    return repeated_misconception_pairs(
        [
            (str(r["user_id"]), int(r["problem_id"]), int(r["attempt_id"]), r["entry"])
            for r in rows
            if isinstance(r["entry"], Mapping)
        ]
    )


async def load_problem_aggregates(
    db: AsyncSession,
    *,
    search_space_id: int,
    score_expr: str,
    repeated_pairs: Collection[tuple[str, int]] | None = None,
) -> dict[str, list[ProblemAgg]]:
    """Per-student (student, problem) graded-attempt aggregates. ``score_expr``
    is `performance.py`'s served-grade SQL fragment (a module constant, not user
    input) — passed in so the expression lives in exactly one place.

    Scoring rows are graded-only, but ``best_is_last`` (the ``gave_up`` signal)
    must recognise retries of ANY result, so a second pass surfaces the latest
    attempt id per (student, problem) over ALL attempts (graded or not).

    The graded SELECT also carries ``pa.created_at`` — DISPLAY-ONLY, threaded
    through as the ``created_at_by_attempt`` side map for retry spacing. The
    ``ORDER BY`` stays ``pa.id``: a timestamp must never order attempts.

    ``repeated_pairs`` is `load_repeated_misconception_pairs`' set, passed
    straight through as a third side map (no query of its own here) — omitted,
    every ``repeated_misconception`` stays False."""
    rows = (
        (
            await db.execute(
                text(
                    f"""
                SELECT pa.user_id AS user_id, pa.problem_id AS problem_id,
                       pa.id AS attempt_id, {score_expr} AS score,
                       pa.created_at AS created_at
                FROM app.problem_attempts pa
                WHERE pa.course_id = :search_space_id
                  AND pa.result = 'graded'
                  AND {score_expr} IS NOT NULL
                ORDER BY pa.user_id, pa.problem_id, pa.id
                """
                ),
                {"search_space_id": search_space_id},
            )
        )
        .mappings()
        .all()
    )
    latest_rows = (
        (
            await db.execute(
                text(
                    f"""
                SELECT pa.user_id AS user_id, pa.problem_id AS problem_id,
                       max(pa.id) AS latest_id
                FROM app.problem_attempts pa
                WHERE pa.course_id = :search_space_id{practice_attempt_filter()}
                GROUP BY pa.user_id, pa.problem_id
                """
                ),
                {"search_space_id": search_space_id},
            )
        )
        .mappings()
        .all()
    )
    latest_attempt_ids = {
        (str(r["user_id"]), int(r["problem_id"])): int(r["latest_id"]) for r in latest_rows
    }
    # DISPLAY-ONLY side map (P3.3): attempt id -> its created_at. Rows with a
    # null stamp are dropped at this boundary so the pure helpers never see one.
    created_at_by_attempt = {
        int(r["attempt_id"]): r["created_at"] for r in rows if r["created_at"] is not None
    }
    return problem_aggregates(
        [
            (str(r["user_id"]), int(r["problem_id"]), int(r["attempt_id"]), float(r["score"]))
            for r in rows
        ],
        latest_attempt_ids,
        created_at_by_attempt=created_at_by_attempt,
        repeated_pairs=repeated_pairs,
    )
