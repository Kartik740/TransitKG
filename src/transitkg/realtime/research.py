"""Local corpus inventory, shape profiles, and reproducible replay statistics."""

from collections import Counter, defaultdict
from datetime import datetime

from .archive import ELIGIBLE
from .changes import ROUTES, agencies, bag, items
from .feed import CONTRACT, alert_hashes, canonical, parse_json


TRANSLATED = ("HeaderText", "DescriptionText", "TtsHeaderText", "TtsDescriptionText", "Url",
              "CauseDetail", "EffectDetail")
SELECTOR = ("AgencyId", "RouteId", "StopId", "RouteType", "Trip", "DirectionId")
TRIP = ("TripId", "RouteId", "StartTime", "StartDate", "ScheduleRelationship", "DirectionId")
ENUMS = {"Cause": set(range(1, 13)), "Effect": set(range(1, 12)), "SeverityLevel": set(range(1, 5))}


def structure(alerts):
    counters = defaultdict(Counter)
    duplicate_selectors, empty_descriptions, selector_max = {}, [], 0
    nested_trips, missing_both_by_agency = [], Counter()
    for key, alert in alerts.items():
        counters["field_presence"].update(alert.keys())
        for field, value in alert.items():
            counters["field_types"][f"{field}:{type(value).__name__}"] += 1
        counters["unprofiled_alert_fields"].update(set(alert) - ROUTES.keys())
        alarm_agencies = sorted(agencies(alert))
        counters["agency_alerts"].update(alarm_agencies)
        if "Cause" not in alert and "Effect" not in alert:
            counters["missing_metadata"]["Cause and Effect"] += 1
            missing_both_by_agency.update(alarm_agencies)
        for field in ("Cause", "Effect", "SeverityLevel", "ActivePeriod"):
            if field not in alert:
                counters["missing_metadata"][field] += 1
        for field, known in ENUMS.items():
            if field in alert:
                val = alert[field]
                counters[f"enum_{field}"][canonical(val)] += 1
                if type(val) is not int or val not in known:
                    counters["unknown_or_invalid_enumerations"][f"{field}:{canonical(val)}"] += 1
        selectors = items(alert, "InformedEntity")
        selector_max = max(selector_max, len(selectors))
        duplicate_count = len(selectors) - len(bag(alert, "InformedEntity"))
        if duplicate_count:
            duplicate_selectors[key] = duplicate_count
        counters["selectors_per_alert"][str(len(selectors))] += 1
        if "InformedEntity" in alert and not isinstance(alert["InformedEntity"], list):
            counters["shape_anomalies"]["InformedEntity:not-array"] += 1
        for selector in selectors:
            if not isinstance(selector, dict):
                counters["selector_structures"][f"non-object:{type(selector).__name__}"] += 1
                continue
            counters["selector_structures"]["+".join(sorted(selector)) or "empty object"] += 1
            counters["unprofiled_selector_fields"].update(set(selector) - set(SELECTOR))
            identifier_profile(counters, selector, ("AgencyId", "StopId", "RouteId"))
            agency = selector.get("AgencyId")
            counters["agency_selectors"][agency if isinstance(agency, str) else "<missing or nonstring>"] += 1
            if "Trip" in selector:
                trip = selector["Trip"]
                nested_trips.append({"alert_id": key, "selector": selector})
                if isinstance(trip, dict):
                    counters["unprofiled_trip_fields"].update(set(trip) - set(TRIP))
                    identifier_profile(counters, trip, ("TripId", "RouteId"), "Trip.")
                    if "ScheduleRelationship" in trip:
                        value = trip["ScheduleRelationship"]
                        counters["enum_Trip.ScheduleRelationship"][canonical(value)] += 1
                        if type(value) is not int or value not in {0, 1, 2, 3, 5, 6, 7}:
                            counters["unknown_or_invalid_enumerations"][f"Trip.ScheduleRelationship:{canonical(value)}"] += 1
                    else:
                        counters["missing_metadata"]["Trip.ScheduleRelationship"] += 1
                else:
                    counters["shape_anomalies"]["Trip:not-object"] += 1
        periods = items(alert, "ActivePeriod")
        counters["periods_per_alert"][str(len(periods))] += 1
        if "ActivePeriod" in alert and not isinstance(alert["ActivePeriod"], list):
            counters["shape_anomalies"]["ActivePeriod:not-array"] += 1
        for period in periods:
            if isinstance(period, dict):
                counters["period_structures"]["+".join(sorted(period)) or "empty object"] += 1
            else:
                counters["shape_anomalies"]["ActivePeriod item:not-object"] += 1
        for field in TRANSLATED:
            if field not in alert:
                continue
            obj = alert[field]
            if not isinstance(obj, dict) or not isinstance(obj.get("Translation"), list):
                counters["shape_anomalies"][f"{field}:malformed translated string"] += 1
                continue
            translations = obj["Translation"]
            counters["unprofiled_translated_string_fields"].update(set(obj) - {"Translation"})
            counters[f"translation_count_{field}"][str(len(translations))] += 1
            strings = []
            for entry in translations:
                if not isinstance(entry, dict):
                    counters["shape_anomalies"][f"{field}:nonobject translation"] += 1
                    continue
                counters["unprofiled_translation_fields"].update(set(entry) - {"Language", "Text"})
                counters["languages"][canonical(entry["Language"]) if "Language" in entry else "<missing>"] += 1
                value = entry.get("Text")
                if isinstance(value, str):
                    strings.append(value)
                    if value == "":
                        counters["empty_text_entries"][field] += 1
                else:
                    counters["shape_anomalies"][f"{field}:nonstring or missing Text"] += 1
            counters["duplicate_text_entries_within_field"][field] += len(strings) - len(set(strings))
            if any(value.strip() for value in strings):
                counters["fields_with_nonblank_translation_text"][field] += 1
            if field == "DescriptionText" and strings and len(strings) == len(translations) and not any(v.strip() for v in strings):
                empty_descriptions.append(key)
    return {**{name: dict(counter) for name, counter in counters.items()},
            "alerts": len(alerts), "max_selectors": selector_max,
            "selector_occurrences": sum(len(items(alert, "InformedEntity")) for alert in alerts.values()),
            "redundant_selectors": duplicate_selectors, "nested_trip_selectors": nested_trips,
            "entirely_blank_description_alert_ids": sorted(empty_descriptions),
            "unknown_or_invalid_enumerations": dict(counters["unknown_or_invalid_enumerations"]),
            "missing_cause_and_effect_by_agency": dict(missing_both_by_agency)}


def identifier_profile(counters, data, fields, prefix=""):
    for field in fields:
        name = prefix + field
        if field not in data:
            counters["missing_identifiers"][name] += 1
        else:
            val = data[field]
            counters["identifier_types"][f"{name}:{type(val).__name__}"] += 1
            if val == "":
                counters["empty_identifiers"][name] += 1


def profile(archive, obs):
    data = parse_json(archive.payload(obs["payload_sha"]))
    result = structure(archive.checked_feed(obs).alerts)
    result.update(observation=obs["id"], root_fields=sorted(data), header_fields=sorted(data["Header"]),
                  entity_fields=dict(Counter(key for entity in data["Entity"] for key in entity)))
    return result


def timeline(archive, kind):
    groups, excluded = archive.history(kind)
    histories = []
    for rows in groups:
        alerts = {}
        for comp in archive.comparisons(rows):
            obs = comp["current_observation"]
            for event in comp["ledger"]:
                key = event["alert_id"]
                if event["current_hashes"] is None:
                    if alerts[key]["first_absence_after_presence"] is None:
                        alerts[key]["first_absence_after_presence"] = obs
                    alerts[key]["previous_version"] = alerts[key]["current_version"]
                    alerts[key]["current_version"] = None
                    continue
                versions = event["current_hashes"]
                a = alerts.setdefault(key, {"identity": versions["identity"], "first_observation": obs,
                                            "first_absence_after_presence": None, "observations": 0, "versions": {}})
                a["previous_version"] = a.get("current_version")
                a["latest_observed_version"] = a["current_version"] = versions["version"]
                a["latest_observation"] = obs
                a["observations"] += 1
                version = a["versions"].setdefault(versions["version"], {"first_observation": obs, "observations": 0})
                version["latest_observation"] = obs
                version["observations"] += 1
        if rows:
            histories.append({"source": rows[0]["source"], "semantics": rows[0]["semantics"], "alerts": alerts})
    return {"kind": kind, "contract": CONTRACT, "excluded": excluded, "histories": histories}


def corpus_statistics(archive, kind, *, include_profiles=True):
    all_obs = archive.observations(kind)
    groups, conflicts = archive.history(kind)
    distinct = defaultdict(set)
    statuses, changed_fields = Counter(), Counter()
    profiles, pairs, gaps, comparisons, coverage = [], [], [], 0, []
    for rows in groups:
        for obs in rows:
            feed = archive.checked_feed(obs)
            for alert_id, body in feed.alerts.items():
                for name, value in alert_hashes(obs["source"], alert_id, body).items():
                    distinct[name].add(value)
            if include_profiles:
                profiles.append(profile(archive, obs))
        if rows:
            coverage.append({"semantics": rows[0]["semantics"], "first_feed_generated_at": rows[0]["feed_generated_at"],
                             "last_feed_generated_at": rows[-1]["feed_generated_at"], "observations": len(rows)})
        for result in archive.comparisons(rows):
            if result["previous_observation"] is None:
                continue
            comparisons += 1
            statuses.update(result["counts"])
            gaps.append(result["feed_gap_seconds"])
            pairs.extend(result["possible_reissues"]["candidates"])
            for entry in result["ledger"]:
                changed_fields.update(entry.get("changed_fields", ()))
    requests = [dict(row) for row in archive.db.execute("SELECT * FROM request ORDER BY rowid")] if kind == "live" else []
    runs = [dict(row) for row in archive.db.execute("SELECT * FROM run ORDER BY rowid")] if kind == "live" else []
    for run in runs:
        run["settings"] = parse_json(run["settings"].encode("ascii"))
    accepted = sum(map(len, groups))
    receipts = [datetime.fromisoformat(req["received_at"]) for req in requests if req["received_at"]]
    sizes = {row["sha"]: row["bytes"] for row in archive.db.execute("SELECT sha,bytes FROM payload")}
    objects = {obs["payload_sha"] for obs in all_obs}
    return {"kind": kind, "scheduled_requests": sum(run["scheduled"] for run in runs),
            "network_attempt_receipts": len(requests),
            "interrupted_or_unconfirmed_attempts": sum(req["outcome"] in {"STARTED", "INTERRUPTED"} for req in requests),
            "successful_http_responses": sum(req["http_status"] == 200 for req in requests),
            "failed_requests": sum(req["outcome"] not in ELIGIBLE for req in requests),
            "archived_observations": len(all_obs), "accepted_observations": accepted,
            "excluded_or_quarantined_observations": len(all_obs) - accepted,
            "observation_statuses": dict(Counter(obs["status"] for obs in all_obs)),
            "timestamp_conflicts": conflicts, "distinct_raw_payloads": len(objects),
            "raw_storage_bytes": sum(sizes[key] for key in objects),
            "alert_occurrences": sum(obs["alerts"] for rows in groups for obs in rows),
            "distinct_alert_counts": {key: len(distinct[key]) for key in ("identity", "version", "body", "text", "selectors", "active_period")},
            "successive_comparisons": comparisons, "successive_change_counts": dict(statuses),
            "field_modification_frequencies": dict(changed_fields), "possible_reissues": len(pairs),
            "feed_gaps_seconds": gaps, "coverage": coverage,
            "http_receipt_gaps_seconds": [(b - a).total_seconds() for a, b in zip(receipts, receipts[1:])],
            "inventory": [{**obs, "bytes": sizes[obs["payload_sha"]]} for obs in all_obs],
            "profiles": profiles, "requests": requests, "runs": runs}


def workload(old, new, result, source):
    earlier_text = {alert_hashes(source, key, alert)["text"] for key, alert in old.items()}
    later_text = {alert_hashes(source, key, alert)["text"] for key, alert in new.items()}
    changed = [item for item in result["ledger"] if item["classification"] in {"NEWLY_OBSERVED", "MODIFIED", "REAPPEARED"}]
    return {"later_alert_records": len(new), "new_reappeared_or_modified_records": len(changed),
            "records_after_excluding_same_id_unchanged_text": sum(item.get("text_changed", True) for item in changed),
            "distinct_later_header_description_combinations_unseen_earlier": len(later_text - earlier_text)}
