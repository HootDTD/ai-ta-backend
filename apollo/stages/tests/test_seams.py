"""The seams later modules fill: what stays true after they replace the stubs."""

from __future__ import annotations

import importlib.util
import inspect
from collections.abc import Callable
from inspect import Parameter
from typing import Any

import pytest

import apollo.api
from apollo.stages import topup_hook
from apollo.stages.exam import routes as exam_routes
from apollo.stages.exam import snapshot as exam_snapshot
from apollo.stages.exam import submit as exam_submit
from apollo.stages.practice import routes as practice_routes
from apollo.stages.practice import snapshot as practice_snapshot

_POSITIONAL = Parameter.POSITIONAL_OR_KEYWORD
_KEYWORD = Parameter.KEYWORD_ONLY


async def _probe() -> None:
    return None


def test_stage_routers_are_mounted_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty router leaves no trace, so give each a probe route and run a
    second copy of apollo/api.py."""
    for name, module in (("practice", practice_routes), ("exam", exam_routes)):
        monkeypatch.setattr(module.router, "routes", list(module.router.routes))
        module.router.add_api_route(f"/_probe_{name}", _probe)
    spec = importlib.util.spec_from_file_location("_apollo_api_probe", apollo.api.__file__)
    assert spec and spec.loader
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    paths = [getattr(route, "path", "") for route in copy.router.routes]
    assert paths.count("/apollo/_probe_practice") == 1
    assert paths.count("/apollo/_probe_exam") == 1


_BUILD = [
    ("db", _POSITIONAL),
    ("session", _KEYWORD),
    ("attempt", _KEYWORD),
    ("stage_row", _KEYWORD),
    ("messages", _KEYWORD),
]


@pytest.mark.parametrize(
    ("seam", "parameters"),
    [
        (practice_snapshot.build, _BUILD),
        (exam_snapshot.build, _BUILD),
        (
            exam_submit.handle_exam_done,
            [
                ("db", _POSITIONAL),
                ("neo", _KEYWORD),
                ("session_id", _KEYWORD),
                ("user_id", _KEYWORD),
                ("ctx", _KEYWORD),
            ],
        ),
        (
            topup_hook.request_topup,
            [
                ("course_id", _KEYWORD),
                ("concept_id", _KEYWORD),
                ("difficulty", _KEYWORD),
                ("user_id", _KEYWORD),
            ],
        ),
    ],
    ids=["practice_snapshot", "exam_snapshot", "exam_submit", "request_topup"],
)
def test_seam_signatures(
    seam: Callable[..., Any], parameters: list[tuple[str, inspect._ParameterKind]]
) -> None:
    assert inspect.iscoroutinefunction(seam)
    declared = inspect.signature(seam).parameters.values()
    assert [(p.name, p.kind) for p in declared] == parameters
    assert all(p.default is Parameter.empty for p in declared)


async def test_request_topup_is_false_when_authoring_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "7")
    queued = await topup_hook.request_topup(
        course_id=7, concept_id=1, difficulty="intro", user_id="u"
    )
    assert queued is False
