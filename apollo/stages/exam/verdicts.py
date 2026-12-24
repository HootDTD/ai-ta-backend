"""Every graded idea of an Exam has a verdict, or the grade fails."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection
from typing import Any, cast

from apollo.errors import CoverageGradingError
from apollo.overseer.coverage_contract import CoverageVerdict

_LOG = logging.getLogger(__name__)

# ``negotiation_counts`` is not here: it is a fixed-key counter, not per node.
_PER_NODE_KEYS = (
    "per_step",
    "procedure_scores",
    "confidences",
    "basis",
    "hoot_assisted",
    "wrongness",
)

Graded = tuple[CoverageVerdict, dict[str, str]]


async def require_every_verdict(
    coverage: CoverageVerdict,
    spans: dict[str, str],
    *,
    graded_ids: Collection[str],
    readjudicate: Callable[[], Awaitable[Graded]],
    attempt_id: int,
) -> Graded:
    """Return ``coverage`` and ``spans`` with a verdict for every graded id.

    Ids without one are graded once more and only those are taken from the second
    pass; if any is still missing, raise ``CoverageGradingError``. The inputs are
    not mutated.
    """
    missing = set(graded_ids) - coverage["procedure_scores"].keys()
    if not missing:
        return coverage, spans

    second, second_spans = await readjudicate()
    filled = missing & second["procedure_scores"].keys()
    still_missing = missing - filled
    if still_missing:
        _LOG.error(
            "apollo_exam_missing_verdict attempt_id=%s node_ids=%s",
            attempt_id,
            sorted(still_missing),
        )
        # The 503 body sends last_error to the browser, and a node id would
        # reveal the solution.
        raise CoverageGradingError(
            stage="exam_missing_verdict",
            last_error=f"{len(still_missing)} ideas without a verdict",
        )

    merged = dict(cast(dict[str, Any], coverage))
    second_maps = cast(dict[str, Any], second)
    for key in _PER_NODE_KEYS:
        if key in merged:
            found = second_maps.get(key, {})
            merged[key] = merged[key] | {i: found[i] for i in filled if i in found}
    _LOG.info(
        "apollo_exam_second_pass attempt_id=%s filled=%d graded=%d",
        attempt_id,
        len(filled),
        len(graded_ids),
    )
    return cast(CoverageVerdict, merged), spans | {
        i: second_spans[i] for i in filled if i in second_spans
    }
