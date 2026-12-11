"""Durable attempt receipts, result validation, cache pointers, and source associations."""

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from uuid import uuid4

from ..archive import transaction
from ..feed import canonical, parse_json, utc
from ..polling import lock_file
from .contract import identity
from .evidence import validate_response
from .provider import ProviderResult, USAGE


SCHEMA = """
CREATE TABLE IF NOT EXISTS run (
 id TEXT PRIMARY KEY, started REAL NOT NULL, finished REAL, summary TEXT
);
CREATE TABLE IF NOT EXISTS attempt (
 id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(id), cache_key TEXT NOT NULL,
 provider TEXT NOT NULL, started REAL NOT NULL, retry INTEGER NOT NULL,
 input_reservation INTEGER NOT NULL, token_reservation INTEGER NOT NULL,
 request TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'PENDING', result TEXT, result_hash TEXT, retry_until REAL
);
CREATE INDEX IF NOT EXISTS attempt_rate ON attempt(provider,started);
CREATE TABLE IF NOT EXISTS allocation(
 attempt_id INTEGER PRIMARY KEY REFERENCES attempt(id), slot INTEGER NOT NULL, project TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auxiliary_attempt(
 attempt_id INTEGER PRIMARY KEY REFERENCES allocation(attempt_id)
);
CREATE TABLE IF NOT EXISTS cache (
 cache_key TEXT PRIMARY KEY, attempt_id INTEGER UNIQUE NOT NULL REFERENCES attempt(id)
);
CREATE TABLE IF NOT EXISTS association (
 attempt_id INTEGER NOT NULL REFERENCES attempt(id), source_key TEXT NOT NULL,
 source TEXT NOT NULL, source_hash TEXT NOT NULL, PRIMARY KEY(attempt_id, source_key)
);
"""


def unpack(value):
    return parse_json(value.encode("utf-8"))


class Store:
    def __init__(self, path, *, create=True):
        self.path = Path(path)
        if not create and not self.path.is_file():
            raise ValueError("EXTRACTION_STORE_NOT_FOUND")
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        target = self.path if create else self.path.resolve().as_uri() + "?mode=ro"
        self.db = sqlite3.connect(target, isolation_level=None, timeout=5, uri=not create)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        if create:
            self.db.executescript(SCHEMA)
            self.db.execute("PRAGMA synchronous=FULL")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    @contextmanager
    def run_lock(self):
        with self.path.with_suffix(".lock").open("a+b") as stream:
            try:
                lock_file(stream)
            except OSError:
                raise ValueError("EXTRACTION_RUN_ALREADY_ACTIVE") from None
            yield

    def start(self, wall):
        key = uuid4().hex
        with transaction(self.db):
            self.db.execute("UPDATE attempt SET outcome='INTERRUPTED' WHERE outcome='PENDING'")
            stopped = canonical({"status": "INTERRUPTED"})
            self.db.execute("UPDATE run SET finished=?,summary=? WHERE finished IS NULL", (wall, stopped))
            self.db.execute("INSERT INTO run(id,started) VALUES(?,?)", (key, wall))
        return key

    def reserve(self, run_id, request, timestamp, retry, token_reservation, slot=None, project=None, auxiliary=False):
        with transaction(self.db):
            attempt = self.db.execute("""
            INSERT INTO attempt(run_id,cache_key,provider,started,retry,input_reservation,token_reservation,request)
            VALUES(?,?,?,?,?,?,?,?) RETURNING id""",
            (run_id, request.key, request.config["provider"], timestamp, retry, request.input_reservation,
             token_reservation, canonical({"config":request.config, "sent":request.serialized()}))).fetchone()[0]
            if slot is not None:
                self.db.execute("INSERT INTO allocation VALUES(?,?,?)",(attempt,slot,project))
                if auxiliary:
                    self.db.execute("INSERT INTO auxiliary_attempt VALUES(?)",(attempt,))
        return attempt

    def campaign_full(self,key,auxiliary=False):
        count,unique,seen = self.db.execute("""SELECT count(*),
            count(DISTINCT CASE WHEN x.attempt_id IS NULL THEN cache_key END),
            count(CASE WHEN cache_key=? THEN 1 END) FROM attempt a JOIN allocation l ON l.attempt_id=a.id
            LEFT JOIN auxiliary_attempt x ON x.attempt_id=a.id""",(key,)).fetchone()
        return count>=40 or (not auxiliary and unique>=32 and not seen)

    def restriction(self,slot,project):
        row = self.db.execute("""SELECT outcome FROM allocation JOIN attempt ON attempt_id=id
            WHERE (slot=? AND outcome='AUTHENTICATION_FAILED') OR
                ((project=? OR project='shared' OR ?='shared') AND outcome IN ('PERMISSION_OR_BILLING','BILLING_REQUIRED'))
            ORDER BY (outcome='AUTHENTICATION_FAILED'),id DESC LIMIT 1""",(slot,project,project)).fetchone()
        return row[0] if row else None

    def finish_attempt(self, attempt, result, cooldown, links):
        blob = canonical(result)
        checksum = identity("stored-result", blob)
        with transaction(self.db):
            changed = self.db.execute("""
                UPDATE attempt SET outcome=?,result=?,result_hash=?,retry_until=? WHERE id=? AND outcome='PENDING'""",
                (result["validation"]["status"], blob, checksum, cooldown, attempt)).rowcount
            if changed != 1:
                raise ValueError("ATTEMPT_NOT_PENDING")
            if result["validation"]["status"] == "CANDIDATE":
                self.db.execute("""
                    INSERT INTO cache SELECT cache_key,id FROM attempt WHERE id=?
                    ON CONFLICT(cache_key) DO UPDATE SET attempt_id=excluded.attempt_id""", (attempt,))
                self._associate(attempt, links)

    def _result(self, row):
        raw = row["result"]
        if raw is None or identity("stored-result", raw) != row["result_hash"]:
            raise ValueError("CORRUPT_RESULT")
        value = unpack(raw)
        if value["validation"]["status"] != row["outcome"]:
            raise ValueError("RESULT_STATUS_MISMATCH")
        return value

    def cache(self, key):
        row = self.db.execute("""
            SELECT a.* FROM cache c JOIN attempt a ON a.id=c.attempt_id WHERE c.cache_key=?""", (key,)).fetchone()
        if row:
            if row["outcome"] != "CANDIDATE" or row["cache_key"] != key:
                raise ValueError("CORRUPT_CACHE")
            return row["id"], self._result(row)
        return None

    def _associate(self, attempt, links):
        for link in links:
            key = identity("source-link", [link["build"], link["observation_id"], link["entity_index"]])
            blob = canonical(link)
            checksum = identity("stored-source-link", blob)
            prior = self.db.execute("SELECT source_hash FROM association WHERE attempt_id=? AND source_key=?",
                                    (attempt,key)).fetchone()
            if prior and prior[0] != checksum:
                raise ValueError("SOURCE_ASSOCIATION_CONFLICT")
            self.db.execute("INSERT OR IGNORE INTO association VALUES(?,?,?,?)", (attempt, key, blob, checksum))

    def associate(self, attempt, links):
        with transaction(self.db):
            self._associate(attempt, links)

    def final_run(self, run_id, wall, result):
        self.db.execute("UPDATE run SET finished=?,summary=? WHERE id=?", (wall, canonical(result), run_id))

    def rate_delay(self, provider, now, rpm, tpm, rpd, input_estimate, project=None):
        if input_estimate > tpm:
            return None
        rows = self.db.execute(
            """SELECT started,input_reservation,retry_until FROM attempt LEFT JOIN allocation ON attempt_id=id
               WHERE provider=? AND (started>? OR retry_until>?)
               AND (? IS NULL OR project IS NULL OR project='shared' OR project=? OR ?='shared') ORDER BY started""",
            (provider, now - 86400, now,project,project,project)).fetchall()
        if sum(row["started"] > now - 86400 for row in rows) >= rpd:
            return None
        minute = [row for row in rows if row["started"] > now - 60]
        cooldown = max([0, *(row["retry_until"] or 0 for row in rows)])
        reserved = sum(row["input_reservation"] for row in minute)
        earliest = cooldown
        for index, row in enumerate(minute):
            if len(minute) - index < rpm and reserved + input_estimate <= tpm:
                break
            earliest = max(earliest, row["started"] + 60)
            reserved -= row["input_reservation"]
        return max(0.0, earliest - now)

    def results(self, run_id=None):
        query = "SELECT * FROM attempt" + (" WHERE run_id=?" if run_id else "") + " ORDER BY id"
        for row in self.db.execute(query, (run_id,) if run_id else ()):
            yield {"attempt_id": row["id"], "run_id": row["run_id"], "cache_key": row["cache_key"],
                   "started_at": utc(row["started"]), "retry": row["retry"], "outcome": row["outcome"],
                   "request": unpack(row["request"]), "result": self._result(row) if row["result"] else None}

    def statistics(self, run_id=None):
        rows = list(self.results(run_id))
        usages, missing, retry_usage = Counter(), Counter(), Counter()
        provider_responses = first_json = first_schema = evidence = 0
        latencies = []
        for row in rows:
            result = row["result"] or {}
            response = result.get("response", {})
            validation = result.get("validation", {})
            provider_responses += response.get("metadata", {}).get("http_status") == 200
            first_json += row["retry"] == 0 and validation.get("json_valid", False)
            first_schema += row["retry"] == 0 and validation.get("schema_valid", False)
            evidence += row["outcome"] == "CANDIDATE"
            for key in USAGE:
                value = response.get("usage", {}).get(key)
                if value is None:
                    missing[key] += 1
                else:
                    usages[key] += value
                    if row["retry"]:
                        retry_usage[key] += value
            if "latency_seconds" in result:
                latencies.append({"attempt": row["attempt_id"], "provider": result["latency_seconds"],
                                  "validation": result["validation_seconds"], "end_to_end": result["end_to_end_seconds"]})
        return {"attempts":len(rows), "provider_http_200":provider_responses, "first_attempt_json_valid":first_json,
                "first_attempt_schema_valid":first_schema, "evidence_locatable_candidates":evidence,
                "retry_attempts":sum(bool(row["retry"]) for row in rows),
                "outcomes":dict(Counter(row["outcome"] for row in rows)), "usage_totals":dict(usages),
                "usage_missing_attempts":dict(missing), "retry_usage_totals":dict(retry_usage),
                "latencies":latencies, "store_bytes":self.path.stat().st_size}

    def verify(self):
        with transaction(self.db, read_only=True):
            if self.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or self.db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("EXTRACTION_STORE_INTEGRITY_FAILURE")
            for row in self.results():
                req = row["request"]
                reconstructed = {"config": req["config"], "system": req["sent"]["system_instruction"],
                                 "input": req["sent"]["contents"], "response_schema": req["sent"]["response_json_schema"]}
                if identity("request", reconstructed) != row["cache_key"]:
                    raise ValueError("CORRUPT_REQUEST_ID")
                if row["result"]:
                    view = unpack(req["sent"]["contents"])
                    if req["config"]["grounding_context"] is not None:
                        view = view["alert_text"]
                    checked = validate_response(ProviderResult(**row["result"]["response"]), view)
                    if canonical(checked) != canonical(row["result"]["validation"]):
                        raise ValueError("RESULT_REVALIDATION_MISMATCH")
            for row in self.db.execute("SELECT cache_key FROM cache").fetchall():
                self.cache(row[0])
            for row in self.db.execute("SELECT * FROM association"):
                if identity("stored-source-link", row["source"]) != row["source_hash"]:
                    raise ValueError("CORRUPT_ASSOCIATION")
