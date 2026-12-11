"""Deterministic linked JSON Lines builds with atomic directory publication."""

from collections import Counter
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from transitkg._workspace import ROOT
from ..feed import canonical, parse_json, sha
from .records import VERSION, fingerprint


SCHEMA = ROOT / "schema/normalized_alert_v1.json"
TABLES = ("observations", "records", "versions", "occurrences", "comparisons", "leakage_groups", "statistics")


def json_line(value):
    return canonical(value).encode("ascii") + b"\n"


def schema_digest():
    return sha(json_line(parse_json(SCHEMA.read_bytes())))


def describe(tables, context):
    data = {name: b"".join(map(json_line, rows)) for name, rows in tables.items()}
    descriptor = {"preprocessing_version": VERSION, "implementation_version": VERSION,
                  "output_schema": {"id": "urn:transitkg:normalized-alert:v1", "canonical_sha256": schema_digest()},
                  "tables": {name: {"file": name + ".jsonl", "rows": len(tables[name]),
                                    "bytes": len(data[name]), "sha256": sha(data[name])} for name in TABLES},
                  "inputs": [{"id": row["id"], "payload_sha": row["payload_sha"], "kind": row["kind"],
                              "bytes": row["bytes"]} for row in tables["observations"]],
                  "schedule_context": context}
    return {**descriptor, "build_id": fingerprint("build", descriptor)}, data


def publish(root, manifest, data):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    target = root / manifest["build_id"]
    if not target.is_dir():
        with TemporaryDirectory(prefix=".phase10-", dir=root) as scratch:
            staging = Path(scratch) / "build"
            staging.mkdir()
            for name, blob in data.items():
                _write(staging / (name + ".jsonl"), blob)
            _write(staging / "manifest.json", json_line(manifest))
            try:
                os.rename(staging, target)
            except OSError:
                if not target.is_dir():
                    raise
    existing, _ = load(target)
    if existing != manifest:
        raise ValueError("PUBLISHED_BUILD_CONFLICT")
    return target


def _write(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def load(location):
    location = Path(location)
    manifest = parse_json((location / "manifest.json").read_bytes())
    descriptor = {key: value for key, value in manifest.items() if key != "build_id"}
    if (manifest["preprocessing_version"] != VERSION or manifest["output_schema"]["canonical_sha256"] != schema_digest()
            or fingerprint("build", descriptor) != manifest["build_id"] or set(manifest["tables"]) != set(TABLES)):
        raise ValueError("INVALID_BUILD_MANIFEST")
    result = {}
    for name in TABLES:
        info = manifest["tables"][name]
        blob = (location / (name + ".jsonl")).read_bytes()
        if (info["file"] != name + ".jsonl" or len(blob) != info["bytes"] or sha(blob) != info["sha256"]):
            raise ValueError("BUILD_ARTIFACT_CHECKSUM_MISMATCH")
        result[name] = [parse_json(line) for line in blob.splitlines()]
        if len(result[name]) != info["rows"]:
            raise ValueError("BUILD_ARTIFACT_ROW_COUNT_MISMATCH")
    _verify_links(result, manifest)
    return manifest, result


def _unique(rows, field):
    values = {row[field]: row for row in rows}
    if len(values) != len(rows):
        raise ValueError("DUPLICATE_BUILD_KEY")
    return values


def _verify_links(tables, manifest):
    a = _unique(tables["observations"], "id")
    rec = _unique(tables["records"], "content_id")
    ver = _unique(tables["versions"], "structural_version")
    if any(row["content_id"] not in rec or row["phase9"]["version"] != key
           or row["normalized_version"] != fingerprint("identity-content", [row["phase9"]["identity"], row["content_id"]])
           for key, row in ver.items()):
        raise ValueError("INVALID_REVISION_REFERENCE")
    seen, by_observation = set(), Counter()
    for row in tables["occurrences"]:
        key = row["observation_id"], row["entity_index"]
        if key in seen or key[0] not in a or a[key[0]]["processing_eligibility"] != "ELIGIBLE" or row["structural_version"] not in ver:
            raise ValueError("INVALID_OCCURRENCE_REFERENCE")
        seen.add(key)
        by_observation[key[0]] += 1
    for key, row in a.items():
        if row["processing_eligibility"] == "ELIGIBLE" and by_observation[key] != row["alerts"]:
            raise ValueError("INVALID_OCCURRENCE_COUNT")
    if manifest["inputs"] != [{k: row[k] for k in ("id", "payload_sha", "kind", "bytes")} for row in a.values()]:
        raise ValueError("BUILD_INPUT_MISMATCH")
