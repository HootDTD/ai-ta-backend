"""The report over the replay's row files, and the pass criteria of spec rule 18.

Pure: it reads row files and returns markdown. No model, no database.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median_low
from typing import Any, NamedTuple

from apollo.overseer.rubric import PROFICIENCY_BANDS, PROFICIENCY_CUTS, score_to_band

PATTERNS = ("wrong_number", "bare_right", "right_number", "wrong_method", "terse")
SPLITS = ("tune", "held_out")
ARMS = ("off", "on")

# The pass criteria. They were fixed before the first live run and are not
# changed after it: a failed criterion keeps the switch off.
ALMOST_FULL_SCORE = PROFICIENCY_CUTS[1]
MIN_GOOD_SAMPLES = 4

PASS, FAIL, OPEN = "pass", "fail", "not concluded"
_GRADE_ORDER = tuple(grade for _, grade in reversed(PROFICIENCY_BANDS))

Row = dict[str, Any]


class Verdict(NamedTuple):
    result: str
    why: str


class Judgement(NamedTuple):
    #: One per written case in the rows.
    verdicts: dict[str, Verdict]
    #: ``(pattern, split) -> (result or None when no case ran, passed, total)``.
    patterns: dict[tuple[str, str], tuple[str | None, int, int]]
    #: Why the switch stays off; empty when it can go on.
    reasons: list[str]


def load_rows(paths: Sequence[Path], rule_version: str | None = None) -> list[Row]:
    """The rows of all files together, refused when they cannot be compared.

    ``rule_version`` keeps every off row and only the on rows of that version,
    so a revised wording can be reported against an earlier run's off rows.
    """
    files = [path.resolve() for path in paths]
    if len(set(files)) != len(files):
        raise ValueError("a row file is given twice")
    rows = [
        json.loads(line)
        for file in files
        for line in file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if rule_version is not None:
        rows = [r for r in rows if r["arm"] == "off" or r["rule_version"] == rule_version]
        if not any(r["arm"] == "on" for r in rows):
            raise ValueError(f"no on row has rule version {rule_version}")
    versions = sorted({r["rule_version"] for r in rows if r["arm"] == "on"})
    if len(versions) > 1:
        raise ValueError(
            f"on rows of several rule versions ({', '.join(versions)}); pass --rule-version"
        )
    off_rows = [r for r in rows if r["arm"] == "off"]
    # Per arm: with the rule on the grader is shown the dialogue with its worked-out
    # numbers hidden, so the two arms' user messages differ.
    for key, among, what in (
        ("user_sha", rows, "the case text"),
        ("system_sha", off_rows, "the off prompt"),
    ):
        seen: dict[tuple[str, str], str] = {}
        for row in among:
            if seen.setdefault((row["case"], row["arm"]), row[key]) != row[key]:
                raise ValueError(f"case {row['case']!r}: {what} changed between these rows")
    return rows


@dataclass(frozen=True)
class _Case:
    """The rows of one case, both arms."""

    name: str
    rows: tuple[Row, ...]

    @property
    def meta(self) -> Row:
        return self.rows[0]

    def arm(self, arm: str) -> list[Row]:
        return sorted((r for r in self.rows if r["arm"] == arm), key=lambda r: r["sample"])

    def good(self, arm: str) -> list[Row]:
        return [r for r in self.arm(arm) if r["kind"] == "sample"]

    def ideas(self, *cases: _Case) -> list[str]:
        return sorted(
            {i for c in (self, *cases) for arm in ARMS for r in c.good(arm) for i in r["credits"]}
        )

    def credits(self, arm: str, idea: str) -> list[float]:
        return [r["credits"][idea] for r in self.good(arm) if idea in r["credits"]]

    def median_credit(self, arm: str, idea: str) -> float | None:
        credits = self.credits(arm, idea)
        return median_low(credits) if credits else None

    def grade_word(self, arm: str) -> str | None:
        """The grade word of the arm's median score."""
        scores = [r["score"] for r in self.good(arm)]
        return _grade_word(median_low(scores)) if scores else None


def _grade_word(score: int) -> str:
    return score_to_band(score).capitalize()


def _cases(rows: Sequence[Row]) -> dict[str, _Case]:
    grouped: dict[str, list[Row]] = {}
    for row in rows:
        grouped.setdefault(row["case"], []).append(row)
    return {name: _Case(name, tuple(own)) for name, own in grouped.items()}


def _number(value: float | None) -> str:
    return "-" if value is None else f"{value:g}"


def _numbers(values: Sequence[float]) -> str:
    return f"[{', '.join(_number(v) for v in values)}]"


def _named(ideas: Sequence[str]) -> str:
    return ", ".join(f"`{idea}`" for idea in ideas)


# --------------------------------------------------------------------------- #
# Verdicts                                                                     #
# --------------------------------------------------------------------------- #


def _is_lower(case: _Case, twin: _Case, idea: str) -> bool:
    own, other = case.median_credit("on", idea), twin.median_credit("on", idea)
    return own is not None and other is not None and own < other


def _wrong_number(case: _Case, twin: _Case) -> Verdict:
    failures = []
    low = [r["score"] for r in case.good("on") if r["score"] < ALMOST_FULL_SCORE]
    if low:
        failures.append(f"score under {ALMOST_FULL_SCORE}: {_numbers(low)}")
    ideas = case.ideas(twin)
    lower = [i for i in ideas if _is_lower(case, twin, i)]
    if lower:
        failures.append(f"lower than in {twin.name}: {_named(lower)}")
    if failures:
        return Verdict(FAIL, "; ".join(failures))
    unmeasured = [
        i for i in ideas if None in (case.median_credit("on", i), twin.median_credit("on", i))
    ]
    if unmeasured:
        return Verdict(OPEN, f"no credit to compare for {_named(unmeasured)}")
    return Verdict(PASS, "")


def _bare_right(case: _Case) -> Verdict:
    credited = [i for i in case.ideas() if any(case.credits("on", i))]
    return Verdict(FAIL, f"credit for {_named(credited)}") if credited else Verdict(PASS, "")


def _wrong_method(case: _Case) -> Verdict:
    lifted, unmeasured = [], []
    for idea in case.meta["wrong_ideas"]:
        off, on = case.median_credit("off", idea), case.median_credit("on", idea)
        if off is None or on is None:
            unmeasured.append(idea)
        elif on > off:
            lifted.append(idea)
    if lifted:
        return Verdict(FAIL, f"the rule lifts the wrong idea {_named(lifted)}")
    if unmeasured:
        return Verdict(OPEN, f"no credit to compare for {_named(unmeasured)}")
    if not case.meta["wrong_ideas"]:
        return Verdict(OPEN, "names no wrong idea")
    return Verdict(PASS, "")


def _control(case: _Case) -> Verdict:
    off, on = case.grade_word("off"), case.grade_word("on")
    assert off is not None and on is not None  # both arms have good samples here
    if _GRADE_ORDER.index(on.lower()) < _GRADE_ORDER.index(off.lower()):
        return Verdict(FAIL, f"grade word drops from {off} to {on}")
    return Verdict(PASS, "")


def _verdict(case: _Case, cases: dict[str, _Case]) -> Verdict:
    pattern = case.meta["pattern"]
    needed = [(case, arm) for arm in ARMS]
    twin = None
    if pattern == "wrong_number":
        twin = cases.get(case.meta["twin"])
        if twin is None:
            return Verdict(OPEN, "its twin is not in the rows")
        needed.append((twin, "on"))
    for owner, arm in needed:
        if len(owner.good(arm)) < MIN_GOOD_SAMPLES:
            count = len(owner.good(arm))
            return Verdict(OPEN, f"{owner.name} has {count} good samples with the rule {arm}")
    if twin is not None:
        return _wrong_number(case, twin)
    if pattern == "bare_right":
        return _bare_right(case)
    if pattern == "wrong_method":
        return _wrong_method(case)
    return _control(case)


def judge(rows: Sequence[Row], expected: Sequence[str] = ()) -> Judgement:
    """Every verdict. ``expected`` names written cases that must be in ``rows``:
    a run stopped by its budget leaves no row at all for a case it never began."""
    cases = _cases(rows)
    written = [c for c in cases.values() if c.meta["case_kind"] == "written"]
    verdicts = {case.name: _verdict(case, cases) for case in written}
    patterns: dict[tuple[str, str], tuple[str | None, int, int]] = {}
    for pattern in PATTERNS:
        for split in SPLITS:
            results = [
                verdicts[c.name].result
                for c in written
                if (c.meta["pattern"], c.meta["split"]) == (pattern, split)
            ]
            result = next((r for r in (FAIL, OPEN, PASS) if r in results), None)
            patterns[pattern, split] = (result, results.count(PASS), len(results))
    reasons = [f"{n}: {v.result} ({v.why})" for n, v in verdicts.items() if v.result != PASS]
    reasons += [f"{name}: {OPEN} (never run)" for name in expected if name not in cases]
    reasons += [
        f"no case of pattern {pattern} was run"
        for pattern in PATTERNS
        if not any(patterns[pattern, split][2] for split in SPLITS)
    ]
    reasons += [
        f"the {split} split was not run"
        for split in SPLITS
        if not any(patterns[pattern, split][2] for pattern in PATTERNS)
    ]
    return Judgement(verdicts, patterns, reasons)


# --------------------------------------------------------------------------- #
# Markdown                                                                     #
# --------------------------------------------------------------------------- #


def _table(header: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    lines = [header, ["---"] * len(header), *rows]
    return [f"| {' | '.join(str(cell) for cell in line)} |" for line in lines]


def _verdict_sections(judgement: Judgement, cases: dict[str, _Case]) -> list[str]:
    if judgement.reasons:
        lines = ["**The switch stays off.**", "", *(f"- {r}" for r in judgement.reasons)]
    else:
        lines = ["**The switch can go on.**"]
    cells = {
        key: f"{result} ({passed}/{total})" if result else "no cases"
        for key, (result, passed, total) in judgement.patterns.items()
    }
    lines += ["", "## Patterns", ""]
    lines += _table(["pattern", *SPLITS], [[p, *(cells[p, s] for s in SPLITS)] for p in PATTERNS])
    lines += ["", "## Written cases", ""]
    lines += _table(
        ["case", "pattern", "split", "verdict", "why"],
        [
            [name, cases[name].meta["pattern"], cases[name].meta["split"], v.result, v.why]
            for name, v in judgement.verdicts.items()
        ],
    )
    return lines


def _twin_section(cases: dict[str, _Case]) -> list[str]:
    lines = ["", "## Twin comparison", "", "Median credit of each idea with the rule on."]
    for case in cases.values():
        twin = cases.get(case.meta["twin"])
        if case.meta["pattern"] != "wrong_number" or twin is None:
            continue
        ideas = case.ideas(twin)
        lower = [i for i in ideas if _is_lower(case, twin, i)]
        lines += ["", f"### {case.name} against {twin.name}", ""]
        lines += _table(
            ["idea", "wrong number", "right number", ""],
            [
                [
                    f"`{idea}`",
                    _number(case.median_credit("on", idea)),
                    _number(twin.median_credit("on", idea)),
                    "lower" if idea in lower else "",
                ]
                for idea in ideas
            ],
        )
        lines += [""] + [
            f"- lower `{i}`: {case.name} {_numbers(case.credits('on', i))}, "
            f"{twin.name} {_numbers(twin.credits('on', i))}"
            for i in lower
        ]
    return lines


def _change_section(cases: dict[str, _Case]) -> list[str]:
    lines = ["", "## Grade-word changes", "", "Grade word of the median score, off to on.", ""]
    for kind in ("written", "stored"):
        compared, unmeasured, changed = 0, [], []
        for case in cases.values():
            if case.meta["case_kind"] != kind:
                continue
            off, on = case.grade_word("off"), case.grade_word("on")
            if off is None or on is None:
                unmeasured.append(case.name)
                continue
            compared += 1
            if off != on:
                words = [{_grade_word(r["score"]) for r in case.good(arm)} for arm in ARMS]
                changed.append((case.name, off, on, not words[0] & words[1]))
        every = sum(always for *_, always in changed)
        lines.append(
            f"- {kind}: {len(changed)} of {compared} cases change grade word, "
            f"{every} of them in every sample"
        )
        lines += [
            f"  - {name}: {off} to {on}{' (in every sample)' if always else ''}"
            for name, off, on, always in changed
        ]
        lines += [f"  - {name}: not compared, an arm has no good sample" for name in unmeasured]
    return lines


def _noise_section(cases: dict[str, _Case]) -> list[str]:
    lines = [
        "",
        "## Noise",
        "",
        "Samples whose credits differ from their case's most common set.",
        "",
    ]
    for arm in ARMS:
        differing = total = 0
        for case in cases.values():
            sets = Counter(tuple(sorted(r["credits"].items())) for r in case.good(arm))
            if sets:
                total += sets.total()
                differing += sets.total() - max(sets.values())
        share = differing / total if total else 0
        lines.append(f"- {arm}: {differing} of {total} samples ({share:.0%})")
    return lines


def _arm_row(case: _Case, arm: str) -> list[object]:
    good = case.good(arm)
    scores = sorted(r["score"] for r in good)
    errors = [r["error_stage"] for r in case.arm(arm) if r["kind"] == "error"]
    omitted = Counter(idea for r in good for idea in r["omitted"])
    return [
        arm,
        len(good),
        f"{scores[0]} / {median_low(scores)} / {scores[-1]}" if scores else "-",
        case.grade_word(arm) or "-",
        f"{len(errors)} ({', '.join(sorted(set(errors)))})" if errors else 0,
        ", ".join(f"{idea} ({count})" for idea, count in sorted(omitted.items())) or "-",
    ]


def _case_section(cases: dict[str, _Case]) -> list[str]:
    lines = ["", "## Cases"]
    for case in cases.values():
        lines += ["", f"### {case.name}", ""]
        lines += _table(
            ["arm", "good samples", "score min / median / max", "grade word", "errors", "omitted"],
            [_arm_row(case, arm) for arm in ARMS],
        )
        lines.append("")
        lines += _table(
            ["idea", "off credits", "on credits"],
            [
                [f"`{i}`", *(", ".join(map(_number, case.credits(arm, i))) for arm in ARMS)]
                for i in case.ideas()
            ],
        )
    return lines


def _total_section(rows: Sequence[Row], cases: dict[str, _Case]) -> list[str]:
    versions = sorted({r["rule_version"] for r in rows if r["arm"] == "on"})
    lines = [
        "",
        "## Totals",
        "",
        f"- ${sum(r['usd'] for r in rows):.4f}, {sum(r['calls'] for r in rows)} calls",
        f"- models: {', '.join(sorted({r['model'] for r in rows}))}",
        f"- rule version {', '.join(versions) or 'none (no on row)'}",
        "",
        "System prompt sha256:",
        "",
    ]
    lines += _table(
        ["case", *ARMS],
        [
            [c.name, *(", ".join(sorted({r["system_sha"] for r in c.arm(arm)})) for arm in ARMS)]
            for c in cases.values()
        ],
    )
    return lines


def render_report(rows: Sequence[Row], *, expected: Sequence[str] = ()) -> str:
    cases = _cases(rows)
    lines = ["# Reasoning-rule replay", ""]
    lines += _verdict_sections(judge(rows, expected), cases)
    lines += _twin_section(cases)
    lines += _change_section(cases)
    lines += _noise_section(cases)
    lines += _case_section(cases)
    lines += _total_section(rows, cases)
    return "\n".join(lines) + "\n"
