"""Transactional raw objects, observations, run and request receipts."""

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from .changes import compare
from .feed import CONTRACT, PUBLIC_URL, SOURCE, FeedError, canonical, digest, parse_json, sha, utc, validate


SCHEMA = """
CREATE TABLE IF NOT EXISTS payload (
    sha TEXT PRIMARY KEY, body BLOB NOT NULL, bytes INTEGER NOT NULL CHECK (length(body)=bytes)
);
CREATE TABLE IF NOT EXISTS run (
    id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL,
    settings TEXT NOT NULL, scheduled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS request (
    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(id), slot INTEGER NOT NULL,
    retry INTEGER NOT NULL, started_at TEXT NOT NULL, received_at TEXT,
    latency REAL, http_status INTEGER, outcome TEXT NOT NULL, received_bytes INTEGER,
    media TEXT, encoding TEXT, retry_after REAL, url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS observation (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL,
    payload_sha TEXT NOT NULL REFERENCES payload(sha), request_id TEXT UNIQUE REFERENCES request(id),
    stamp INTEGER, semantics TEXT, feed_digest TEXT, raw_header TEXT, alerts INTEGER,
    status TEXT NOT NULL, archived_at TEXT NOT NULL, acquisition TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS observation_baseline ON observation(source,kind,semantics,stamp);
CREATE INDEX IF NOT EXISTS request_run ON request(run_id);
"""
ELIGIBLE = {"ACCEPTED", "ACCEPTED_EMPTY", "REPEATED"}
LIVE_MAX_AGE = 600
LIVE_FUTURE_SKEW = 60


class ArchiveError(ValueError):
    pass


@contextmanager
def transaction(db, *, read_only=False):
    db.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


class Archive:
    def __init__(self, path, clock=time.time, *, create=True, read_only=False):
        self.path = Path(path)
        self.read_only = read_only
        create = create and not read_only
        if not create and not self.path.is_file():
            raise ArchiveError("ARCHIVE_NOT_FOUND")
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        address = self.path.resolve().as_uri() + "?mode=ro" if read_only else self.path
        self.db = sqlite3.connect(address, uri=read_only, isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA query_only=ON" if read_only else "PRAGMA synchronous=FULL")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and create and not self.db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                self.db.executescript("BEGIN IMMEDIATE;" + SCHEMA + "PRAGMA user_version=1; COMMIT;")
            elif version != 1:
                raise ArchiveError("UNSUPPORTED_ARCHIVE_VERSION")
        except BaseException:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def historical(self, path, download_date=None, *, limit=16 * 1024 * 1024, static_release=None):
        if download_date is not None:
            try:
                download_date = date.fromisoformat(download_date).isoformat()
            except ValueError:
                raise ArchiveError("INVALID_HISTORICAL_DATE") from None
        with Path(path).open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ArchiveError("HISTORICAL_FILE_TOO_LARGE")
        acquisition = {"filename": Path(path).name, "declared_download_date": download_date,
                       "download_date_provenance": "operator supplied" if download_date else None,
                       "captured_at": None, "imported_at": utc(self.clock()),
                       "static_release_context": static_release}
        raw_hash = sha(data)
        obs_id = digest("historical-observation", [SOURCE, raw_hash, download_date])
        with transaction(self.db):
            prior = self.db.execute("SELECT payload_sha FROM observation WHERE id=?", (obs_id,)).fetchone()
            if prior:
                if prior[0] != raw_hash or self.payload(raw_hash) != data:
                    raise ArchiveError("OBSERVATION_ID_CONFLICT")
            else:
                self._ingest(obs_id, "historical", data, raw_hash, acquisition)
        return self.observation(obs_id), prior is None

    def _publish_payload(self, raw_hash, data, budget):
        row = self.db.execute("SELECT body FROM payload WHERE sha=?", (raw_hash,)).fetchone()
        if row:
            if row[0] != data:
                raise ArchiveError("CORRUPT_PAYLOAD_OR_HASH_COLLISION")
            return
        if budget is not None:
            used = self.db.execute("SELECT coalesce(sum(bytes),0) FROM payload").fetchone()[0]
            if used + len(data) > budget:
                raise ArchiveError("STORAGE_BUDGET")
        self.db.execute("INSERT INTO payload VALUES (?,?,?)", (raw_hash, data, len(data)))

    def _ingest(self, obs_id, kind, data, raw_hash, acquisition, *, request_id=None,
                received=None, media_ok=True, budget=None):
        self._publish_payload(raw_hash, data, budget)
        feed, raw_header = None, None
        if media_ok:
            try:
                feed = validate(data)
                raw_header = {"Timestamp": feed.timestamp, "Incrementality": 0,
                              "GtfsRealtimeVersion": feed.version}
                status = "ACCEPTED" if feed.alerts else "ACCEPTED_EMPTY"
            except FeedError as exc:
                status = str(exc)
                try:
                    obj = parse_json(data)
                    header = obj.get("Header") if isinstance(obj, dict) else None
                    if isinstance(header, dict):
                        raw_header = {k: header[k] for k in ("Timestamp", "Incrementality", "GtfsRealtimeVersion") if k in header}
                except FeedError:
                    pass
        else:
            status = "UNEXPECTED_MEDIA_TYPE"
        if feed and kind == "live":
            status = self._live_status(feed, received, status)
        if feed and kind == "historical":
            latest = self.db.execute("SELECT max(stamp) FROM observation WHERE source=? AND kind=? AND semantics=?",
                                     (SOURCE, kind, canonical(feed.semantics))).fetchone()[0]
            acquisition["arrived_out_of_feed_order"] = latest is not None and feed.timestamp < latest
        self.db.execute("""INSERT INTO observation VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            obs_id, SOURCE, kind, raw_hash, request_id, feed.timestamp if feed else None,
            canonical(feed.semantics) if feed else None, feed.feed_digest if feed else None,
            canonical(raw_header) if raw_header else None, len(feed.alerts) if feed else None,
            status, utc(self.clock()), json.dumps(acquisition, ensure_ascii=True)))
        return status

    def _live_status(self, feed, received, status):
        if feed.timestamp > received + LIVE_FUTURE_SKEW:
            return "FUTURE_FEED_TIMESTAMP"
        prior = self.db.execute("""SELECT * FROM observation
            WHERE source=? AND kind='live' AND semantics=? AND status IN ('ACCEPTED','ACCEPTED_EMPTY','REPEATED')
            ORDER BY stamp DESC, rowid DESC LIMIT 1""", (SOURCE, canonical(feed.semantics))).fetchone()
        if received - feed.timestamp > LIVE_MAX_AGE:
            return "STALE_FEED"
        if prior is None:
            return status
        self.checked_feed(self._metadata(prior))
        if feed.timestamp < prior["stamp"]:
            return "OUT_OF_ORDER"
        if feed.timestamp == prior["stamp"]:
            return "REPEATED" if feed.feed_digest == prior["feed_digest"] else "CONFLICTING_TIMESTAMP"
        if prior["alerts"] >= 20 and 2 * len(feed.alerts) < prior["alerts"]:
            return "QUESTIONABLE_COUNT_DECREASE"
        return status

    def start_run(self, settings):
        with transaction(self.db):
            now = utc(self.clock())
            self.db.execute("UPDATE request SET outcome='INTERRUPTED' WHERE outcome='STARTED'")
            self.db.execute("UPDATE run SET ended_at=?,status='INTERRUPTED' WHERE status='RUNNING'", (now,))
            run_id = uuid4().hex
            self.db.execute("INSERT INTO run VALUES (?,?,NULL,'RUNNING',?,0)",
                            (run_id, now, json.dumps(asdict(settings))))
        return run_id

    def schedule(self, run_id):
        self.db.execute("UPDATE run SET scheduled=scheduled+1 WHERE id=?", (run_id,))

    def start_request(self, request_id, run_id, slot, retry, started):
        self.db.execute("""INSERT INTO request(id,run_id,slot,retry,started_at,outcome,url)
                        VALUES (?,?,?,?,?,'STARTED',?)""", (request_id, run_id, slot, retry, utc(started), PUBLIC_URL))

    def finish_request(self, request_id, response, received, latency, settings, static_release):
        with transaction(self.db):
            outcome, obs_id = response.outcome, None
            if response.body is not None:
                obs_id = digest("live-observation", [SOURCE, request_id])
                raw_hash = sha(response.body)
                try:
                    outcome = self._ingest(obs_id, "live", response.body, raw_hash,
                                           {"response_received_at": utc(received),
                                            "static_release_context": static_release},
                                           request_id=request_id, received=received,
                                           media_ok=response.outcome == "RECEIVED", budget=settings.storage_budget)
                except ArchiveError as exc:
                    if str(exc) != "STORAGE_BUDGET":
                        raise
                    obs_id, outcome = None, str(exc)
            saved = self.db.execute("""UPDATE request SET received_at=?,latency=?,http_status=?,outcome=?,
                received_bytes=?,media=?,encoding=?,retry_after=? WHERE id=? AND outcome='STARTED'""",
                (utc(received) if response.status is not None else None, latency, response.status, outcome,
                 response.bytes_received, response.media, response.encoding, response.retry_after, request_id))
            if saved.rowcount != 1:
                raise ArchiveError("REQUEST_RECEIPT_CONFLICT")
        return outcome, obs_id

    def end_run(self, run_id, outcome):
        with transaction(self.db):
            self.db.execute("UPDATE request SET outcome='INTERRUPTED' WHERE run_id=? AND outcome='STARTED'", (run_id,))
            self.db.execute("UPDATE run SET ended_at=?,status=? WHERE id=?", (utc(self.clock()), outcome, run_id))

    def payload(self, raw_hash):
        row = self.db.execute("SELECT body,bytes FROM payload WHERE sha=?", (raw_hash,)).fetchone()
        if not row or len(row[0]) != row[1] or sha(row[0]) != raw_hash:
            raise ArchiveError("MISSING_OR_CORRUPT_PAYLOAD")
        return row[0]

    @staticmethod
    def _metadata(row):
        result = dict(row)
        for key in ("semantics", "acquisition", "raw_header"):
            if result[key] is not None:
                result[key] = parse_json(result[key].encode("ascii"))
        stamp = result["raw_header"].get("Timestamp") if result["raw_header"] else None
        result["feed_timestamp_raw"] = stamp
        result["feed_generated_at"] = utc(stamp) if type(stamp) is int and 0 < stamp <= 253402300799 else None
        return result

    def observation(self, obs_id):
        row = self.db.execute("SELECT * FROM observation WHERE id=?", (obs_id,)).fetchone()
        if row is None:
            raise ArchiveError("OBSERVATION_NOT_FOUND")
        return self._metadata(row)

    def observations(self, kind):
        return [self._metadata(row) for row in self.db.execute("SELECT * FROM observation WHERE kind=? ORDER BY rowid", (kind,))]

    def history(self, kind):
        """Partition eligible history and replay historical inputs by generation timestamp."""
        return self.ordered_history(kind, self.observations(kind))

    @staticmethod
    def ordered_history(kind, observations):
        groups = defaultdict(list)
        for obs in observations:
            if obs["kind"] == kind and obs["status"] in ELIGIBLE:
                groups[(obs["source"], tuple(obs["semantics"]))].append(obs)
        excluded = []
        if kind == "historical":
            for identity, rows in groups.items():
                stamps = defaultdict(list)
                for row in sorted(rows, key=lambda obs: (obs["stamp"], obs["id"])):
                    stamps[row["stamp"]].append(row)
                groups[identity] = []
                for batch in stamps.values():
                    if len({obs["feed_digest"] for obs in batch}) > 1:
                        excluded.extend({"id": obs["id"], "reason": "CONFLICTING_TIMESTAMP"} for obs in batch)
                        continue
                    groups[identity].extend(batch)
        return list(groups.values()), excluded

    def checked_feed(self, obs):
        feed = validate(self.payload(obs["payload_sha"]))
        if (feed.timestamp != obs["stamp"] or feed.semantics != obs["semantics"]
                or feed.feed_digest != obs["feed_digest"] or len(feed.alerts) != obs["alerts"]):
            raise ArchiveError("OBSERVATION_FEED_METADATA_MISMATCH")
        return feed

    def comparisons(self, rows):
        prior, old, seen = None, {}, set()
        for obs in rows:
            new = self.checked_feed(obs).alerts
            yield compare(prior, obs, old, new, seen)
            seen.update(new)
            prior, old = obs, new

    def compare_pair(self, previous_id, later_id):
        later = self.observation(later_id)
        groups, _ = self.history(later["kind"])
        for rows in groups:
            ids = [obs["id"] for obs in rows]
            if previous_id in ids and later_id in ids and ids.index(previous_id) < ids.index(later_id):
                i, j = ids.index(previous_id), ids.index(later_id)
                before, after = rows[i], rows[j]
                seen = {key for obs in rows[:j] for key in self.checked_feed(obs).alerts}
                return compare(before, after, self.checked_feed(before).alerts, self.checked_feed(after).alerts, seen)
        raise ArchiveError("PAIR_NOT_ELIGIBLE_OR_ORDERED")

    def verify(self):
        with transaction(self.db, read_only=self.read_only):
            if self.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or self.db.execute("PRAGMA foreign_key_check").fetchone():
                raise ArchiveError("ARCHIVE_INTEGRITY_CHECK_FAILED")
            total = 0
            rows = list(self.db.execute("SELECT sha FROM payload ORDER BY sha"))
            for row in rows:
                total += len(self.payload(row[0]))
            observations = self.observations("live") + self.observations("historical")
            for obs in observations:
                if obs["stamp"] is not None:
                    self.checked_feed(obs)
                    if obs["feed_timestamp_raw"] != obs["stamp"]:
                        raise ArchiveError("OBSERVATION_HEADER_MISMATCH")
                if obs["kind"] == "live":
                    expected = digest("live-observation", [obs["source"], obs["request_id"]])
                    request = self.db.execute("SELECT outcome, received_at FROM request WHERE id=?", (obs["request_id"],)).fetchone()
                    if not request or tuple(request) != (obs["status"], obs["acquisition"]["response_received_at"]):
                        raise ArchiveError("OBSERVATION_REQUEST_MISMATCH")
                else:
                    expected = digest("historical-observation", [obs["source"], obs["payload_sha"],
                                      obs["acquisition"]["declared_download_date"]])
                if expected != obs["id"]:
                    raise ArchiveError("OBSERVATION_ID_MISMATCH")
            orphans = self.db.execute("""SELECT count(*) FROM payload p WHERE NOT EXISTS
                (SELECT 1 FROM observation o WHERE o.payload_sha=p.sha)""").fetchone()[0]
            if orphans:
                raise ArchiveError("UNREFERENCED_PAYLOAD")
        return {"status": "verified", "contract": CONTRACT, "payloads": len(rows), "payload_bytes": total,
                "observations": len(observations), "archive_file_bytes": self.path.stat().st_size}
