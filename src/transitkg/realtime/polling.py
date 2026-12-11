"""Finite polling and a checkout-wide, persistent shared rate budget."""

from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from .archive import ArchiveError, ELIGIBLE, transaction


MIN_INTERVAL = 60
DEFAULT_INTERVAL = 300
QUOTA_REQUESTS = 60
QUOTA_SECONDS = 3600
PERMANENT = {"AUTHENTICATION_REJECTED", "REDIRECT_REJECTED", "TLS_CERTIFICATE_REJECTED",
             "CREDENTIAL_ECHO_REJECTED", "STORAGE_BUDGET", "UNEXPECTED_HTTP_STATUS"}


@dataclass(frozen=True)
class Settings:
    interval: int = DEFAULT_INTERVAL
    max_requests: int = 1
    max_duration_seconds: int = 60
    connect_timeout: float = 10
    response_timeout: float = 20
    retries: int = 2
    max_response_bytes: int = 16 * 1024 * 1024
    storage_budget: int | None = None

    def __post_init__(self):
        limits = (self.interval, self.max_requests, self.max_duration_seconds, self.retries,
                  self.max_response_bytes)
        if any(type(value) is not int for value in limits):
            raise ValueError("INVALID_INTEGER_LIMIT")
        if self.interval < MIN_INTERVAL:
            raise ValueError("INTERVAL_BELOW_MINIMUM")
        if min(self.max_requests, self.max_duration_seconds, self.max_response_bytes) < 1 or not 0 <= self.retries <= 10:
            raise ValueError("INVALID_COLLECTION_LIMIT")
        if any(not math.isfinite(v) or not 0 < v <= 3600 for v in (self.connect_timeout, self.response_timeout)):
            raise ValueError("INVALID_TIMEOUT")
        if self.storage_budget is not None and (type(self.storage_budget) is not int or self.storage_budget < 1):
            raise ValueError("INVALID_STORAGE_BUDGET")


def lock_file(stream):
    if os.name == "nt":
        import msvcrt
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def quota_session(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "collector.lock").open("a+b") as lock:
        try:
            lock_file(lock)
        except OSError:
            raise ArchiveError("COLLECTOR_ALREADY_RUNNING_OR_LOCK_UNAVAILABLE") from None
        db = sqlite3.connect(directory / "quota.sqlite3", isolation_level=None, timeout=5)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("CREATE TABLE IF NOT EXISTS quota (id TEXT PRIMARY KEY, stamp REAL NOT NULL, scheduled INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS cooldown (until REAL NOT NULL)")
            yield db
        finally:
            db.close()


def reserve(db, request_id, now, *, scheduled, interval=MIN_INTERVAL):
    """Reserve before network I/O. Aborted reservations remain charged for an hour."""
    with transaction(db):
        db.execute("DELETE FROM quota WHERE stamp<=?", (now - QUOTA_SECONDS,))
        db.execute("DELETE FROM cooldown WHERE until<=?", (now,))
        attempts, oldest = db.execute("SELECT count(*),min(stamp) FROM quota").fetchone()
        last_slot = db.execute("SELECT max(stamp) FROM quota WHERE scheduled=1").fetchone()[0]
        cooldown = db.execute("SELECT max(until) FROM cooldown").fetchone()[0]
        earliest = max(now, cooldown or now)
        if attempts >= QUOTA_REQUESTS:
            earliest = max(earliest, oldest + QUOTA_SECONDS)
        if scheduled and last_slot is not None:
            earliest = max(earliest, last_slot + interval)
        if earliest == now:
            db.execute("INSERT INTO quota VALUES (?,?,?)", (request_id, now, int(scheduled)))
        return earliest - now


def pause_quota(db, until):
    with transaction(db):
        existing = db.execute("SELECT max(until) FROM cooldown").fetchone()[0]
        db.execute("DELETE FROM cooldown")
        db.execute("INSERT INTO cooldown VALUES (?)", (max(until, existing or until),))


def collect(archive, transport, key, settings, quota_directory, *, static_release=None,
            monotonic=time.monotonic, wall=time.time, sleep=time.sleep):
    with quota_session(quota_directory) as quota:
        run_id = archive.start_run(settings)
        deadline = monotonic() + settings.max_duration_seconds
        next_slot = monotonic()
        attempts, slot, accepted, retry = 0, 0, 0, 0
        next_retry, outcomes = 0.0, []
        reason = "ATTEMPT_LIMIT"
        try:
            while attempts < settings.max_requests:
                target = next_retry if retry else next_slot
                if max(target, monotonic()) >= deadline:
                    reason = "DURATION_LIMIT"
                    break
                delay = target - monotonic()
                if delay > 0:
                    sleep(delay)
                    continue
                request_id = uuid4().hex
                start_wall = wall()
                delay = reserve(quota, request_id, start_wall, scheduled=retry == 0, interval=settings.interval)
                if delay:
                    if monotonic() + delay >= deadline:
                        reason = "QUOTA_OR_COOLDOWN_LIMIT"
                        break
                    sleep(delay)
                    continue
                if retry == 0:
                    slot += 1
                    archive.schedule(run_id)
                    next_slot = monotonic() + settings.interval
                archive.start_request(request_id, run_id, slot, retry, start_wall)
                start = monotonic()
                if start >= deadline:
                    reason = "DURATION_LIMIT"
                    break
                attempts += 1
                response = transport.request(key, settings, deadline)
                received, latency = wall(), max(0.0, monotonic() - start)
                if response.status == 429 or response.retry_after is not None:
                    fallback = MIN_INTERVAL if response.status == 429 else 0
                    pause_quota(quota, received + (response.retry_after if response.retry_after is not None else fallback))
                outcome, obs_id = archive.finish_request(request_id, response, received, latency, settings, static_release)
                accepted += outcome in ELIGIBLE
                outcomes.append({"request_id": request_id, "outcome": outcome, "http_status": response.status,
                                 "observation_id": obs_id})
                if outcome in PERMANENT:
                    reason = outcome
                    break
                if response.transient and retry < settings.retries:
                    retry += 1
                    next_retry = monotonic() + min(60, 2 ** retry)
                    if response.retry_after is not None:
                        next_retry = max(next_retry, monotonic() + response.retry_after)
                else:
                    retry = 0
        except KeyboardInterrupt:
            reason = "CANCELLED"
        except BaseException:
            reason = "INTERRUPTED"
            raise
        finally:
            archive.end_run(run_id, reason)
        return {"run_id": run_id, "status": reason, "scheduled_requests": slot,
                "network_attempts": attempts, "accepted_observations": accepted, "outcomes": outcomes}
