from __future__ import annotations

import base64
import struct

from pydantic_core import PydanticCustomError

from inputs.limiter import SlidingWindow

SKETCH_BYTES = 1_500_000
SKETCH_EDGE_PX = 2_048
INK_ITEMS = 2_000
SEGMENTS = 500
TIME_MS = 3_600_000
READS_PER_STUDENT = 30
READ_WINDOW_S = 600

read_window = SlidingWindow(READS_PER_STUDENT, READ_WINDOW_S)

PNG_DATA_URL_PREFIX = "data:image/png;base64,"
PNG_START = b"\x89PNG\r\n\x1a\n"
PNG_HEADER_BYTES = 24


def check_sketch(data_url: str) -> str:
    try:
        png = base64.b64decode(data_url.removeprefix(PNG_DATA_URL_PREFIX), validate=True)
    except ValueError:
        png = b""
    if (
        not data_url.startswith(PNG_DATA_URL_PREFIX)
        or not png.startswith(PNG_START)
        or len(png) < PNG_HEADER_BYTES
    ):
        raise PydanticCustomError("sketch_not_png", "The sketch is not a PNG")
    if len(png) > SKETCH_BYTES:
        raise PydanticCustomError("sketch_too_large", "The sketch is too large")
    if max(struct.unpack(">II", png[16:PNG_HEADER_BYTES])) > SKETCH_EDGE_PX:
        raise PydanticCustomError("sketch_too_wide", "The sketch has too many pixels")
    return data_url
