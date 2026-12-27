from __future__ import annotations

import base64
import struct

import pytest
from pydantic import ValidationError

from inputs.work.schema import SketchIn


def png(width: int, height: int, size: int) -> str:
    header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", width, height)
    return f"data:image/png;base64,{base64.b64encode(header.ljust(size, b'0')).decode()}"


def sketch(data_url: str) -> SketchIn:
    return SketchIn(data_url=data_url, width=100, height=100)


def test_a_sketch_at_every_limit_is_accepted() -> None:
    sketch(png(2048, 2048, 1_500_000))


@pytest.mark.parametrize(
    ("data_url", "expected"),
    [
        (png(100, 100, 1_500_001), "sketch_too_large"),
        (png(2049, 100, 100), "sketch_too_wide"),
        (png(100, 2049, 100), "sketch_too_wide"),
        (png(100, 100, 24)[:-4], "sketch_not_png"),
        (png(100, 100, 24).replace("image/png", "image/svg"), "sketch_not_png"),
        ("data:image/png;base64,***", "sketch_not_png"),
        ("data:image/png;base64,é", "sketch_not_png"),
        ("https://example.com/a.png", "sketch_not_png"),
    ],
)
def test_the_image_itself_is_checked_not_its_declared_size(data_url: str, expected: str) -> None:
    with pytest.raises(ValidationError) as error:
        sketch(data_url)
    assert [item["type"] for item in error.value.errors()] == [expected]
