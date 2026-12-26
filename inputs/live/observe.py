from __future__ import annotations

from apollo.agent.structured_llm import call_structured
from inputs.live.prompts import LIVE_PROMPT
from inputs.live.schema import AskedObservation, Observation, ObserveRequest
from inputs.work.context import work_images
from inputs.work.fuse import fuse
from inputs.work.schema import InkItem, WorkIn

RECENT_MS = 60_000


def observe(request: ObserveRequest) -> Observation:
    """What Hoot says about the last minute of the work. Blocks on one model call."""
    recent = _recent(request.work)
    targets = [item for item in recent.ink if item.removed_at is None]
    allowed = AskedObservation if request.asked else Observation
    result = call_structured(
        purpose="live_observer",
        system=LIVE_PROMPT,
        payload={
            "situation": _situation(request),
            "timeline": fuse(recent),
            "ink": [
                item.model_dump(include={"id", "kind", "color", "bbox", "text"}) for item in targets
            ],
            "already_told": request.recent_reactions,
        },
        images=work_images(request.work, []),
        schema_name="observation",
        schema=allowed.model_json_schema(),
    )
    observation = allowed.model_validate(result.data)
    if observation.action == "hint" and not (request.asked or request.impasse):
        return Observation(action="quiet", text="", target=None)
    if observation.target not in {item.id for item in targets}:
        return observation.model_copy(update={"target": None})
    return observation


def _situation(request: ObserveRequest) -> str:
    if request.asked:
        return "asked"
    return "stuck" if request.impasse else "pause"


def _recent(work: WorkIn) -> WorkIn:
    ends = [segment.t1 for segment in work.speech] + [_last_change(item) for item in work.ink]
    start = max(ends, default=0) - RECENT_MS
    return work.model_copy(
        update={
            "speech": [segment for segment in work.speech if segment.t1 >= start],
            "ink": [item for item in work.ink if _last_change(item) >= start],
        }
    )


def _last_change(item: InkItem) -> int:
    return item.t1 if item.removed_at is None else item.removed_at
