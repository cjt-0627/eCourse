"""Shared request budget for Web and Worker containers on one Docker host."""
from __future__ import annotations

import asyncio
import logging
import os
import random
import sqlite3
import time
from contextlib import closing
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)
# Average starts/second and burst capacity. Static assets share the total
# budget but do not consume slots intended for document / API traffic.
TOTAL = (16, 20)
DYNAMIC = (5, 5)
MAX_WAIT = 14.0
STATIC = {"image", "font", "stylesheet", "script", "media"}


def _path():
    return os.environ.get("ECOURSE_SCHOOL_BUDGET")


def _retry_seconds(value, now):
    try:
        if value and value.isdecimal():
            return max(1, int(value))
        return max(1, parsedate_to_datetime(value or "").timestamp() - now)
    except (ValueError, TypeError, OverflowError, OSError):
        return 60


def _step(path, static=False, pause=None, clock=time.time):
    """Check and debit both buckets atomically. Never hold a lock while waiting."""
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS budget (id INTEGER PRIMARY KEY, total REAL, dynamic REAL, blocked REAL)")
        now = clock()
        total, dynamic, blocked = db.execute(
            "SELECT total,dynamic,blocked FROM budget WHERE id=1"
        ).fetchone() or (0., 0., 0.)
        if pause is not None:
            blocked = max(blocked, now + _retry_seconds(pause, now))
        else:
            if blocked > now:
                raise httpx.PoolTimeout("School requested a pause")
            # Virtual finish times encode token debt. A full bucket allows
            # 'burst' simultaneous starts before spacing further requests.
            rate, burst = TOTAL
            delay = max(0., total - now - (burst - 1) / rate)
            if not static:
                rate, burst = DYNAMIC
                delay = max(delay, dynamic - now - (burst - 1) / rate)
            if delay > 1e-6:
                return delay
            total = max(total, now) + 1 / TOTAL[0]
            if not static:
                dynamic = max(dynamic, now) + 1 / DYNAMIC[0]
        db.execute("INSERT OR REPLACE INTO budget VALUES (1,?,?,?)", (total, dynamic, blocked))
        return 0.


def _check(path, static=False, pause=None):
    try:
        return _step(path, static, pause)
    except sqlite3.Error as exc:
        log.error("School budget unavailable: %s", exc)
        raise httpx.PoolTimeout("School budget unavailable") from exc


async def acquire(static=False):
    path = _path()
    if not path:
        return
    deadline = time.monotonic() + MAX_WAIT
    while True:
        delay = await asyncio.to_thread(_check, path, static)
        if not delay:
            return
        if time.monotonic() + delay > deadline:
            raise httpx.PoolTimeout("School request queue busy")
        await asyncio.sleep(delay + random.uniform(.001, .025))


async def _request(request):
    await acquire()


async def _response(response):
    if response.status_code == 429 and (path := _path()):
        await asyncio.to_thread(_check, path, False, response.headers.get("retry-after", ""))
        log.warning("School returned 429, pausing shared request budget")


def hooks():
    # HTTPX invokes request hooks again on each redirect.
    return {"request": [_request], "response": [_response]} if _path() else {}


def sync_hooks():
    def before(request):
        deadline = time.monotonic() + MAX_WAIT
        while delay := _check(_path()):
            if time.monotonic() + delay > deadline:
                raise httpx.PoolTimeout("School request queue busy")
            time.sleep(delay + .01)

    def after(response):
        if response.status_code == 429:
            _check(_path(), pause=response.headers.get("retry-after", ""))

    return {"request": [before], "response": [after]} if _path() else {}


def _school(url):
    host = (urlsplit(url).hostname or "").rstrip(".")
    return host == "nthu.edu.tw" or host.endswith(".nthu.edu.tw")


async def protect_context(context):
    if not _path():
        return

    async def gate(route):
        if _school(route.request.url):
            try:
                await acquire(route.request.resource_type in STATIC)
            except httpx.PoolTimeout:
                await route.abort("blockedbyclient")
                return
        await route.fallback()

    async def observe(response):
        if response.status == 429 and _school(response.url):
            await asyncio.to_thread(_check, _path(), False, response.headers.get("retry-after", ""))
            log.warning("School browser returned 429, pausing shared request budget")

    context.on("response", observe)
    await context.route("**/*", gate)
