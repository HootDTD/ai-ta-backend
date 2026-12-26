from __future__ import annotations

from inputs.limiter import SlidingWindow

TOKENS_PER_STUDENT = 20
WINDOW_S = 600

token_window = SlidingWindow(TOKENS_PER_STUDENT, WINDOW_S)
