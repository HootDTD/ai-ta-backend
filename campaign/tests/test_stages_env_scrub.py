"""The apollo scrub test again, run under ``campaign/conftest.py``."""

from apollo.stages.tests.test_env_scrub import (  # noqa: F401
    _ambient_switches,
    test_ambient_stage_switches_are_scrubbed,
)
