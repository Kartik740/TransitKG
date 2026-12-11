"""Read one consistent archive selection and build linked normalized tables."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from ..archive import Archive, ArchiveError, transaction
from ..changes import agencies, compare
from ..feed import alert_hashes
from ..research import structure
from .records import classify, fingerprint, normalize, prepare
from .text import translation_counts


KINDS = ("historical", "live")


@dataclass(frozen=True)
class Inputs:
    observations: tuple
    snapshots: tuple
    archive_observation_count: int


def read_inputs(path, selection=None, pins=None):
    """Use SQLite's read-only mode and one read transaction for selection and bytes."""
    with Archive(path, read_only=True) as archive, transaction(archive.db, read_only=True):
        all_rows = [row for kind in KINDS for row in archive.observations(kind)]
        wanted = set(selection) if selection is not None else {row["id"] for row in all_rows}
        selected = [row for row in all_rows if row["id"] in wanted]
        if wanted != {row["id"] for row in selected}:
            raise ArchiveError("SELECTED_OBSERVATION_NOT_FOUND")
        groups, excluded = [], {}
        for kind in KINDS:
            streams, conflicts = archive.ordered_history(kind, selected)
            groups.extend(streams)
            excluded.update((item["id"], item["reason"]) for item in conflicts)
        accepted = {row["id"] for group in groups for row in group}
        snapshots = []
        for row in selected:
            obs_id = row["id"]
            eligible = obs_id in accepted
            # Verify bytes even when a snapshot is excluded.
            raw_length = len(archive.payload(row["payload_sha"]))
            if pins and obs_id in pins:
                reference = pins[obs_id]
                if (reference["payload_sha"], reference["bytes"], reference["kind"]) != (row["payload_sha"], raw_length, row["kind"]):
                    raise ArchiveError("PINNED_OBSERVATION_CHANGED")
            row["bytes"] = raw_length
            row["processing_eligibility"] = "ELIGIBLE" if eligible else excluded.get(obs_id, row["status"])
            if row["request_id"]:
                request = archive.db.execute("SELECT * FROM request WHERE id=?", (row["request_id"],)).fetchone()
                if request is None or request["outcome"] != row["status"] or request["received_at"] != row["acquisition"]["response_received_at"]:
                    raise ArchiveError("OBSERVATION_REQUEST_MISMATCH")
                row["request"] = dict(request)
        for group in groups:
            snapshots.append(tuple((row, archive.checked_feed(row).alerts) for row in group))
        return Inputs(tuple(sorted(selected, key=lambda row: row["id"])), tuple(snapshots), len(all_rows))


def _get_revision(obs, alert_id, raw, versions, records, reuse):
    hashes = alert_hashes(obs["source"], alert_id, raw)
    key = hashes["version"]
    if key in versions:
        return versions[key]
    if key in reuse["versions"]:
        row = reuse["versions"][key]
        records[row["content_id"]] = reuse["records"][row["content_id"]]
    else:
        content, plans = prepare(raw)
        if content not in records:
            records[content] = reuse["records"].get(content) or normalize(raw, content, plans)
        row = {"structural_version": key, "source": obs["source"], "alert_id": alert_id,
               "phase9": hashes, "content_id": content,
               "normalized_version": fingerprint("identity-content", [hashes["identity"], content]),
               "source_array_positions": {field: plan[2] for field, plan in plans.items()}}
    versions[key] = row
    return row


def prepare_corpus(inputs, reuse=None):
    reuse = reuse if reuse is not None else {"records": {}, "versions": {}}
    records, versions = {}, {}
    occurrences, comparisons, profiles = [], [], {}
    for stream in inputs.snapshots:
        previous, old, previous_versions = None, {}, {}
        seen = set()
        for obs, alerts in stream:
            current = {}
            for entity_index, (alert_id, raw) in enumerate(alerts.items()):
                version = _get_revision(obs, alert_id, raw, versions, records, reuse)
                current[alert_id] = version
                occurrences.append({"observation_id": obs["id"], "entity_index": entity_index,
                                    "structural_version": version["structural_version"]})
            result = compare(previous, obs, old, alerts, seen)
            for event in result["ledger"]:
                key = event["alert_id"]
                a, b = previous_versions.get(key), current.get(key)
                status, tags, hints = classify(event, records[a["content_id"]] if a else None,
                                               records[b["content_id"]] if b else None, previous, obs)
                event.update(normalized_classification=status, signals=tags, processing_hints=hints,
                             previous_normalized_version=a["normalized_version"] if a else None,
                             current_normalized_version=b["normalized_version"] if b else None)
            comparisons.append(result)
            profiles[obs["id"]] = observation_statistics(alerts, current, records)
            previous, old, previous_versions = obs, alerts, current
            seen.update(alerts)

    tables = {"observations": list(inputs.observations), "records": list_by_key(records),
              "versions": list_by_key(versions), "occurrences": sorted(
                  occurrences, key=lambda item: (item["observation_id"], item["entity_index"])),
              "comparisons": comparisons}
    tables["leakage_groups"] = leakage_groups(versions, records, comparisons)
    reused_versions = versions.keys() & reuse["versions"].keys()
    reused_records = records.keys() & reuse["records"].keys()
    work = {"reused_structural_versions": len(reused_versions), "new_structural_versions": len(versions) - len(reused_versions),
            "reused_normalized_records": len(reused_records), "new_normalized_records": len(records) - len(reused_records)}
    return tables, statistics(tables, profiles), work


def list_by_key(mapping):
    return [mapping[key] for key in sorted(mapping)]


def observation_statistics(alerts, versions, records):
    profile = structure(alerts)
    quality, text, coverage, statuses = Counter(), Counter(), defaultdict(Counter), Counter()
    for key, raw in alerts.items():
        record = records[versions[key]["content_id"]]
        quality.update(finding["code"] for finding in record["quality"])
        text.update(translation_counts(record))
        statuses[record["status"]] += 1
        for agency in agencies(raw):
            counts = coverage[agency]
            counts["alerts"] += 1
            for field in ("Cause", "Effect", "SeverityLevel", "ActivePeriod", "DescriptionText"):
                counts[field + "_present"] += field in raw
            counts["cause_and_effect_missing"] += not {"Cause", "Effect"}.intersection(raw)
    return {"phase9_structure": profile, "quality_findings": dict(quality), "text_counts": dict(text),
            "agency_field_coverage": dict(coverage), "statuses": dict(statuses)}


def statistics(tables, profiles):
    versions = {row["structural_version"]: row for row in tables["versions"]}
    records = {row["content_id"]: row for row in tables["records"]}
    kinds = {row["id"]: row["kind"] for row in tables["observations"]}
    metrics = {key: defaultdict(set) for key in (*KINDS, "combined")}
    totals, changes, workload = Counter(), defaultdict(Counter), defaultdict(Counter)
    for row in tables["occurrences"]:
        version = versions[row["structural_version"]]
        kind = kinds[row["observation_id"]]
        record = records[version["content_id"]]
        for group in (kind, "combined"):
            totals[group] += 1
            for label, value in (("identity", version["phase9"]["identity"]), ("structural_version", version["structural_version"]),
                                 ("body", version["phase9"]["body"]), ("normalized_content", version["content_id"]),
                                 ("normalized_version", version["normalized_version"]), ("text", record["fingerprints"]["text"])):
                metrics[group][label].add(value)
            if record["usability"]["text_only"]:
                metrics[group]["nonblank_text"].add(record["fingerprints"]["text"])
    for result in tables["comparisons"]:
        kind = result["kind"]
        for row in result["ledger"]:
            status = row["classification"]
            classification = row["normalized_classification"]
            if result["previous_observation"] is not None:
                changes[kind][classification or status] += 1
            workload[kind]["every_occurrence"] += row["current_hashes"] is not None
            include = status in {"NEWLY_OBSERVED", "REAPPEARED", "MODIFIED"}
            workload[kind]["initial_new_reappeared_or_structurally_modified"] += include
            workload[kind]["initial_new_reappeared_or_normalized_modified"] += include and classification != "ORDERING_ONLY"
    labels = ("identity", "structural_version", "body", "normalized_content", "normalized_version", "text", "nonblank_text")
    return {"streams": {group: {"occurrences": totals[group],
                                  **{key: len(metrics[group][key]) for key in labels}} for group in metrics},
            "cross_stream_overlap": {key: len(metrics["historical"][key] & metrics["live"][key]) for key in labels},
            "counts": {name: len(rows) for name, rows in tables.items()},
            "source_payload_bytes": sum({row["payload_sha"]: row["bytes"] for row in tables["observations"]}.values()),
            "eligibility": dict(Counter(row["processing_eligibility"] for row in tables["observations"])),
            "subsequent_change_counts": dict(changes), "workload": dict(workload), "profiles": profiles,
            "possible_reissues": sum(len(row["possible_reissues"]["candidates"]) for row in tables["comparisons"])}


def leakage_groups(versions, records, comparisons):
    """Union identities through shared evidence while keeping all source identities."""
    identities, buckets, edges = {}, defaultdict(set), []
    for row in versions.values():
        identity = row["phase9"]["identity"]
        identities[identity] = (row["source"], row["alert_id"])
        buckets["identical_body", row["phase9"]["body"]].add(identity)
        text = records[row["content_id"]]
        if text["usability"]["text_only"]:
            buckets["identical_model_text", text["fingerprints"]["text"]].add(identity)
    for (reason, evidence), ids in sorted(buckets.items()):
        chain = sorted(ids)
        edges.extend({"identities": [chain[0], key], "reason": reason, "evidence": evidence} for key in chain[1:])
    by_provider_id = {key: identity for identity, key in identities.items()}
    for row in comparisons:
        for candidate in row["possible_reissues"]["candidates"]:
            pair = [by_provider_id[row["source"], candidate[key]] for key in ("previous_id", "later_id")]
            edges.append({"identities": sorted(pair), "reason": "possible_reissue",
                          "evidence": [row["previous_observation"], row["current_observation"]]})
    parent = {identity: identity for identity in identities}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for edge in edges:
        a, b = sorted(map(root, edge["identities"]))
        parent[b] = a
    members, evidence = defaultdict(list), defaultdict(list)
    for identity in sorted(identities):
        members[root(identity)].append(identity)
    for edge in edges:
        evidence[root(edge["identities"][0])].append(edge)
    return [{"group_id": fingerprint("leakage-group", ids), "members": ids, "evidence_edges": evidence[key]}
            for key, ids in sorted(members.items())]
