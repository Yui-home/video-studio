"""Video studio's Run: re-scan the inbox, start queued work,
direct anything waiting.

The work itself - analysis, directing, rendering - happens from
the page's presses and the worker jobs they queue. Run is the
housekeeping press the tile carries: it reconciles dead workers,
relaunches queued jobs, and directs edits whose analysis landed
while the page was closed (the config a Run is handed is what
the house-model ask needs).
"""

from __future__ import annotations

from typing import Any

from yui_shared import base
from yui_shared.base import AppResult

try:
    from . import studio
except ImportError:  # pragma: no cover - standalone tests
    import studio  # type: ignore[no-redef]

APP_ID = "video-studio"
PAGE = "/video-studio"


def run(app: Any, config: Any) -> AppResult:
    running = base.start(app)
    try:
        message = studio.run_house(config, running.say)
    except Exception as exc:  # noqa: BLE001 - named, not raised
        return running.result(
            False, f"Video studio Run failed: {exc}",
            stderr=str(exc), details=running.details)
    return running.done(message)
