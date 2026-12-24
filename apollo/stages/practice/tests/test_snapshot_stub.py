"""placeholder: the module that fills this stub deletes this file"""

from __future__ import annotations

from unittest.mock import MagicMock

from apollo.stages.practice.snapshot import build


async def test_stub_adds_nothing() -> None:
    """Until this module ships, the session snapshot gains no key from it."""
    db = MagicMock()
    payload = await build(
        db, session=MagicMock(), attempt=MagicMock(), stage_row=MagicMock(), messages=[]
    )
    assert payload == {}
    assert db.mock_calls == []
