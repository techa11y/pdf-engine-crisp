#!/usr/bin/env python3
"""Regression test: one /build may not hold the engine past BUILD_TIME_LIMIT_S (build_time_limit.py).

2026-11-27: a 33 x 55 inch poster kept this single-worker engine at 100 % CPU for 2.5 hours and every other build
timed out. The handler is called directly on the main thread, the way uvicorn runs it with one worker (Starlette's
TestClient runs the app in another thread, where no signal can be armed).

Run with:  python tests/test_build_time_limit.py   (or pytest)
"""
import asyncio
import io
import json
import logging
import os
import signal
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
for k in ("SUPABASE_URL", "SUPABASE_KEY"):
    os.environ.pop(k, None)  # /build then returns the PDF inline instead of uploading it
try:
    import commonforms  # noqa: F401
except ImportError:  # heavy ML dependency not needed for /build
    stub = types.ModuleType("commonforms")
    stub.prepare_form = lambda *a, **k: None
    sys.modules["commonforms"] = stub
logging.disable(logging.CRITICAL)

try:
    import pymupdf as mupdf
except ImportError:
    import fitz as mupdf
from fastapi import BackgroundTasks
from starlette.datastructures import UploadFile

import build_time_limit
import main


def _original_pdf():
    d = mupdf.open()
    p = d.new_page(width=612, height=792)
    p.insert_text((72, 72), "Original page", fontsize=12)
    return d.tobytes()


def _build():
    return asyncio.run(main.build_pdf(
        background_tasks=BackgroundTasks(),
        html_content="<h1>Report</h1><p>Intro paragraph.</p>",
        corrected_forms_json="{}",
        original_pdf=UploadFile(file=io.BytesIO(_original_pdf()), filename="orig.pdf"),
        document_title="Time limit",
        pdf_keywords="",
        guide_style="classic",
        document_lang=None,
    ))


def _with(limit, slow_step=None):
    saved_env = os.environ.get("BUILD_TIME_LIMIT_S")
    saved_step = main.strip_duplicate_leading_title
    os.environ["BUILD_TIME_LIMIT_S"] = str(limit)
    if slow_step is not None:
        main.strip_duplicate_leading_title = slow_step
    try:
        start = time.monotonic()
        res = _build()
        return res, time.monotonic() - start
    finally:
        main.strip_duplicate_leading_title = saved_step
        if saved_env is None:
            os.environ.pop("BUILD_TIME_LIMIT_S", None)
        else:
            os.environ["BUILD_TIME_LIMIT_S"] = saved_env


def _assert_disarmed():
    assert signal.alarm(0) == 0, "no alarm left armed after the build"
    assert signal.getsignal(signal.SIGALRM) in (signal.SIG_DFL, None), "the previous SIGALRM handler is restored"


def test_a_build_past_the_limit_is_stopped_and_answers_422():
    def slow(html, title):
        time.sleep(30)
        return html

    res, took = _with(1, slow)
    assert res.status_code == 422, res.status_code
    body = json.loads(res.body)
    assert "per-build time limit" in body["error"] and body["timeLimitSeconds"] == 1, body
    assert took < 10, f"stopped after {took:.1f} s, not 30"
    _assert_disarmed()
    print(f"ok: a 30 s step is stopped by a 1 s limit after {took:.1f} s (422)")


def test_the_build_s_own_except_exception_cannot_swallow_the_stop():
    def swallowing(html, title):
        try:
            time.sleep(30)
        except Exception:
            pass
        return html

    res, took = _with(1, swallowing)
    assert res.status_code == 422 and took < 10, (res.status_code, took)
    _assert_disarmed()
    print("ok: an `except Exception` inside the build does not catch the stop")


def test_a_normal_build_is_untouched_and_leaves_no_alarm():
    res, _ = _with(120)
    assert getattr(res, "status_code", 200) == 200, res.status_code
    assert getattr(res, "media_type", "") == "application/pdf" or res.path.endswith(".pdf")
    _assert_disarmed()
    print("ok: a build under the limit returns its PDF and disarms the alarm")


def test_zero_turns_the_limit_off_and_bad_values_fall_back():
    def quick(html, title):
        time.sleep(1.5)
        return html

    res, _ = _with(0, quick)
    assert getattr(res, "status_code", 200) == 200
    _assert_disarmed()
    os.environ["BUILD_TIME_LIMIT_S"] = "twenty"
    try:
        assert build_time_limit.limit_seconds() == build_time_limit.DEFAULT_LIMIT_S
    finally:
        os.environ.pop("BUILD_TIME_LIMIT_S", None)
    assert build_time_limit.limit_seconds() == 1200
    print("ok: BUILD_TIME_LIMIT_S=0 builds with no limit; an unreadable value means 20 minutes")


if __name__ == "__main__":
    test_a_build_past_the_limit_is_stopped_and_answers_422()
    test_the_build_s_own_except_exception_cannot_swallow_the_stop()
    test_a_normal_build_is_untouched_and_leaves_no_alarm()
    test_zero_turns_the_limit_off_and_bad_values_fall_back()
    print("\nALL build_time_limit tests passed")
