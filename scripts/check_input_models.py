"""One small live call for each way the whiteboard and speech inputs use a model.

Run it by hand after setting a key or changing a pin; it costs a few cents.
Reads OPENAI_API_KEY and the optional OPENAI_SPEECH_API_KEY from the environment or the
checkout's .env.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pymupdf
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apollo.agent._llm import bounded_client  # noqa: E402
from apollo.agent.structured_llm import call_structured  # noqa: E402
from config import models  # noqa: E402
from inputs.speech.secret import mint_transcription_secret  # noqa: E402
from inputs.work.fuse import fuse  # noqa: E402
from inputs.work.limits import PNG_DATA_URL_PREFIX  # noqa: E402
from inputs.work.read import read_work  # noqa: E402
from inputs.work.schema import WorkIn  # noqa: E402

WIDTH, HEIGHT = 400, 200


def sketch_url() -> str:
    page = pymupdf.open().new_page(width=WIDTH, height=HEIGHT)
    page.insert_text((60, 110), "v2 > v1", fontsize=48)
    return PNG_DATA_URL_PREFIX + base64.b64encode(page.get_pixmap().tobytes("png")).decode()


def check_work_reader() -> None:
    work = WorkIn.model_validate(
        {
            "sketch": {"data_url": sketch_url(), "width": WIDTH, "height": HEIGHT},
            "speech": [{"id": "s1", "t0": 0, "t1": 2000, "text": "the water speeds up"}],
            "ink": [],
            "confirmed_reading": None,
        }
    )
    asyncio.run(read_work(work, [], fuse(work)))


def check_live_observer() -> None:
    call_structured(
        purpose="live_observer",
        system="Copy the text in the image.",
        payload={},
        images=[sketch_url()],
        schema_name="copy",
        schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    )


def check_solver() -> None:
    client: Any = bounded_client()
    reply = client.responses.create(
        model=models.MAIN_MODEL,
        reasoning={"effort": models.MAIN_REASONING_EFFORT},
        text={"format": {"type": "json_object"}},
        input=[
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": 'Copy the image as JSON: {"steps": "..."}'},
                    {"type": "input_image", "image_url": sketch_url()},
                ],
            }
        ],
    )
    json.loads(reply.output_text)


def check_transcription_session() -> None:
    mint_transcription_secret("check-input-models")


CHECKS: dict[str, Callable[[], None]] = {
    "work_reader": check_work_reader,
    "live_observer": check_live_observer,
    "solver with a sketch": check_solver,
    "transcription session": check_transcription_session,
}


def main() -> None:
    load_dotenv(ROOT / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY is not set: nothing was checked.")
    failures = 0
    for name, check in CHECKS.items():
        try:
            check()
        except Exception as error:
            failures += 1
            print(f"FAILED {name}: {error.__cause__ or error!r}")
        else:
            print(f"ok {name}")
    if failures:
        sys.exit(f"{failures} of {len(CHECKS)} checks failed.")


if __name__ == "__main__":
    main()
