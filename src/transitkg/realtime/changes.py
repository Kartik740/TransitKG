"""Snapshot comparison and evidence-only changed-ID candidate detection."""

from collections import Counter, defaultdict

from .feed import CONTRACT, TEXT, alert_hashes, canonical, select


ROUTES = {
    "HeaderText": "text_extraction", "DescriptionText": "text_extraction",
    "TtsHeaderText": "tts_text_review", "TtsDescriptionText": "tts_text_review",
    "InformedEntity": "grounding_and_scope", "ActivePeriod": "structured_time",
    "Cause": "structured_semantics", "Effect": "structured_semantics",
    "SeverityLevel": "severity_metadata", "Url": "evidence_and_provenance",
}
ABSENT = object()


def field_diff(old, new, path=()):
    """Yield paths with typed object keys or array indexes and explicit presence."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            yield from field_diff(old.get(key, ABSENT), new.get(key, ABSENT), (*path, key))
        return
    if isinstance(old, list) and isinstance(new, list):
        for i in range(max(len(old), len(new))):
            before = old[i] if i < len(old) else ABSENT
            after = new[i] if i < len(new) else ABSENT
            yield from field_diff(before, after, (*path, i))
        return
    if old is ABSENT or new is ABSENT or canonical(old) != canonical(new):
        record = {"path": list(path), "old_present": old is not ABSENT,
                  "new_present": new is not ABSENT}
        if old is not ABSENT:
            record["old"] = old
        if new is not ABSENT:
            record["new"] = new
        yield record


def items(obj, field):
    value = obj.get(field)
    return value if isinstance(value, list) else []


def agencies(alert):
    return {s["AgencyId"] for s in items(alert, "InformedEntity") if isinstance(s, dict)
            and isinstance(s.get("AgencyId"), str) and s["AgencyId"]}


def bag(alert, field):
    return Counter(map(canonical, items(alert, field)))


def bag_diff(before, after, field):
    old, new = bag(before, field), bag(after, field)
    original = {canonical(v): v for a in (before, after) for v in items(a, field)}
    return {"removed": [original[k] for k in (old - new).elements()],
            "added": [original[k] for k in (new - old).elements()]}


def reissues(old, new, removed, added, cap=32):
    """Exact body or exact header plus compatible agencies; index and cap fanout."""
    def keys(alert):
        yield "body", canonical(alert)
        if alert.get("HeaderText"):
            for agency in sorted(agencies(alert)):
                yield "header", agency, canonical(alert["HeaderText"])

    index = defaultdict(list)
    for alert_id in sorted(removed):
        for key in keys(old[alert_id]):
            if len(index[key]) <= cap:
                index[key].append(alert_id)
    candidates, suppressed = [], 0
    for later in sorted(added):
        b = new[later]
        matches = set()
        for key in keys(b):
            if len(index[key]) > cap:
                suppressed += 1
            else:
                matches.update(index[key])
        if len(matches) > cap:
            suppressed += 1
            continue
        for previous in sorted(matches):
            a = old[previous]
            sa, sb = bag(a, "InformedEntity"), bag(b, "InformedEntity")
            changes = list(field_diff(a, b))
            candidates.append({
                "previous_id": previous, "later_id": later, "body_equal": not changes,
                "header_equal": "HeaderText" in a and canonical(select(a, ("HeaderText",))) == canonical(select(b, ("HeaderText",))),
                "header_description_equal": canonical(select(a, TEXT)) == canonical(select(b, TEXT)),
                "shared_agencies": sorted(agencies(a) & agencies(b)),
                "selector_overlap_occurrences": sum((sa & sb).values()),
                "selector_union_occurrences": sum((sa | sb).values()),
                "selectors_equal_in_order": canonical(select(a, ("InformedEntity",))) == canonical(select(b, ("InformedEntity",))),
                "url_equal_when_present": "Url" in a and canonical(select(a, ("Url",))) == canonical(select(b, ("Url",))),
                "cause_effect_equal": canonical(select(a, ("Cause", "Effect"))) == canonical(select(b, ("Cause", "Effect"))),
                "changed_fields": sorted({record["path"][0] for record in changes}),
                "active_period_changes": bag_diff(a, b, "ActivePeriod"),
            })
    return {"candidates": candidates, "suppressed_matches": suppressed, "fanout_cap": cap}


def compare(before, after, old, new, seen=()):
    """Compare two eligible observations, or build the first observation ledger."""
    source = after["source"]
    if before and any(before[key] != after[key] for key in ("source", "kind", "semantics")):
        raise ValueError("INCOMPATIBLE_OBSERVATIONS")
    shared, added, removed = old.keys() & new.keys(), new.keys() - old.keys(), old.keys() - new.keys()
    prior = {key: alert_hashes(source, key, value) for key, value in old.items()}
    later = {key: alert_hashes(source, key, value) for key, value in new.items()}
    reappeared = added.intersection(seen)
    unchanged = {key for key in shared if prior[key]["body"] == later[key]["body"]}
    classes = {
        "NEWLY_OBSERVED": added - reappeared,
        "REAPPEARED": reappeared,
        "UNCHANGED": unchanged,
        "MODIFIED": shared - unchanged,
        "MISSING_FROM_LATER_SNAPSHOT": removed,
    }
    ledger = []
    for status, ids in classes.items():
        for alert_id in sorted(ids):
            first, second = prior.get(alert_id), later.get(alert_id)
            record = {"alert_id": alert_id, "identity": (second or first)["identity"],
                      "classification": status, "previous_hashes": first, "current_hashes": second}
            if status == "MODIFIED":
                a, b = old[alert_id], new[alert_id]
                diff = list(field_diff(a, b))
                fields = sorted({item["path"][0] for item in diff})
                record.update(changed_fields=fields, changes=diff,
                              text_changed=first["text"] != second["text"],
                              structured_or_other_changed=bool(set(fields).difference(TEXT)),
                              hints=sorted({ROUTES.get(field, "unknown_field_review") for field in fields}),
                              array_membership={field: bag_diff(a, b, field)
                                                for field in ("InformedEntity", "ActivePeriod") if field in fields})
            ledger.append(record)
    return {"contract": CONTRACT, "source": source, "kind": after["kind"],
            "previous_observation": before["id"] if before else None,
            "current_observation": after["id"],
            "feed_gap_seconds": after["stamp"] - before["stamp"] if before else None,
            "counts": {status: len(ids) for status, ids in classes.items()}, "ledger": ledger,
            "possible_reissues": reissues(old, new, removed, added)}
