"""A per-build time limit for /build.

Why (2026-11-27, verified by the engine log, Render CPU metrics and the job rows): one rebuild, a 33 x 55 inch
poster (job 3e626a0f), kept this engine at 100 % CPU from 5:38 to 8:06 PM PHT. The engine runs one uvicorn worker and
/build is an `async def` that does all its work synchronously on the event loop, so nothing else ran: every other
build timed out at the worker (its crisp-lane client gives up after 5 minutes), 37 rebuilds were parked, and only
Render's restart ended it.

How: `/build` arms SIGALRM for BUILD_TIME_LIMIT_S seconds (default 1200, 20 minutes; 0 turns it off). When it fires,
`BuildTimeLimit` is raised inside the build, the request answers 422 and the next build can start. Safe here
because the handler never awaits: while the alarm is armed, the main thread runs only this build, so the signal can
only interrupt it. `BuildTimeLimit` derives from BaseException so the build's own `except Exception` blocks cannot
swallow it. A signal is handled between Python bytecodes, so a single long C call (one huge rasterisation) finishes
before the build stops. Off the main thread (Starlette's TestClient runs the app in a worker thread) the limit is
not armed: signal handlers can only be set from the main thread.
"""
import logging
import os
import signal
import threading

logger = logging.getLogger("build_time_limit")

DEFAULT_LIMIT_S = 1200


class BuildTimeLimit(BaseException):
    """The build ran past BUILD_TIME_LIMIT_S."""


def limit_seconds() -> int:
    raw = os.getenv("BUILD_TIME_LIMIT_S", "").strip()
    if not raw:
        return DEFAULT_LIMIT_S
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("BUILD_TIME_LIMIT_S=%r is not a whole number of seconds; using %d", raw, DEFAULT_LIMIT_S)
        return DEFAULT_LIMIT_S


class BuildTimer:
    """arm() at the start of a build, disarm() on every way out (put it in a finally)."""

    def __init__(self):
        self.seconds = 0
        self._previous = None
        self._armed = False

    def arm(self) -> None:
        self.seconds = limit_seconds()
        if self.seconds <= 0 or threading.current_thread() is not threading.main_thread():
            return
        seconds = self.seconds

        def _on_alarm(signum, frame):
            raise BuildTimeLimit(f"build stopped after {seconds} s (per-build time limit, BUILD_TIME_LIMIT_S)")

        self._previous = signal.signal(signal.SIGALRM, _on_alarm)
        signal.alarm(seconds)
        self._armed = True

    def disarm(self) -> None:
        if not self._armed:
            return
        signal.alarm(0)
        signal.signal(signal.SIGALRM, self._previous if self._previous is not None else signal.SIG_DFL)
        self._armed = False
