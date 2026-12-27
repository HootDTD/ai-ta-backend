from __future__ import annotations

import asyncio

from apollo.agent.structured_llm import StructuredLLMError, call_structured
from inputs.work.context import work_images
from inputs.work.prompts import READING_PROMPT
from inputs.work.reading import Reading
from inputs.work.schema import WorkIn


class UnreadableWorkError(Exception):
    """The work was not read, so the turn must not be answered.

    ``call_failed`` tells a call that failed from work the model could not make out.
    """

    def __init__(self, message: str, *, call_failed: bool = False) -> None:
        super().__init__(message)
        self.call_failed = call_failed


async def read_work(
    work: WorkIn, photos: list[str], fused_lines: list[str], *, system: str = READING_PROMPT
) -> Reading:
    try:
        result = await asyncio.to_thread(
            call_structured,
            purpose="work_reader",
            system=system,
            payload={
                "ink_colours": list(dict.fromkeys(item.color for item in work.ink)),
                "timeline": fused_lines,
            },
            images=work_images(work, photos),
            schema_name="reading",
            schema=Reading.model_json_schema(),
            max_retries=1,
        )
    except StructuredLLMError as error:
        raise UnreadableWorkError("the reading call failed", call_failed=True) from error
    reading = Reading.model_validate(result.data)
    if not reading.readable:
        raise UnreadableWorkError("the model could not read the work")
    return reading
