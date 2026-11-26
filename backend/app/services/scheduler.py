"""Background job runner (in-process). Jobs register with @job and run every interval.

For multi-worker deployments run exactly one scheduler (EIMS_SCHEDULER_ENABLED=true
on a single instance only).
"""
from __future__ import annotations

import logging
import threading
import time
import traceback
from typing import Callable

from ..config import settings
from ..models import utcnow

log = logging.getLogger("eims.scheduler")
JOBS: dict[str, Callable] = {}
_state = {"running": False, "last_run": None, "last_errors": {}, "runs": 0}
_thread: threading.Thread | None = None
_stop = threading.Event()


def job(name: str):
    def deco(fn):
        JOBS[name] = fn
        return fn
    return deco


def run_once() -> dict:
    results = {}
    for name, fn in list(JOBS.items()):
        try:
            results[name] = fn()
            _state["last_errors"].pop(name, None)
        except Exception as e:  # keep other jobs running
            log.error("job %s failed: %s", name, e)
            _state["last_errors"][name] = f"{type(e).__name__}: {e}"
            results[name] = {"error": str(e), "trace": traceback.format_exc(limit=3)}
    _state["last_run"] = utcnow().isoformat() + "Z"
    _state["runs"] += 1
    return results


def _loop():
    while not _stop.wait(settings.scheduler_interval_s):
        run_once()


def start() -> None:
    global _thread
    from . import jobs  # noqa: F401  (registers jobs)
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="eims-scheduler", daemon=True)
    _thread.start()
    _state["running"] = True


def stop() -> None:
    _stop.set()
    _state["running"] = False


def status() -> dict:
    return {"running": _state["running"], "interval_s": settings.scheduler_interval_s, "last_run": _state["last_run"],
            "runs": _state["runs"], "jobs": sorted(JOBS), "errors": dict(_state["last_errors"])}
