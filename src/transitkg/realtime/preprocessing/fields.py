"""Structured selectors, enum evidence and communication time ranges."""

from collections import Counter
from datetime import date
import re

from ..feed import canonical, utc


MAPPING = "gtfs-rt-proto-2026-12-11-v1"
ENUMS = {
    "Cause": dict(enumerate(("UNKNOWN_CAUSE", "OTHER_CAUSE", "TECHNICAL_PROBLEM", "STRIKE",
                            "DEMONSTRATION", "ACCIDENT", "HOLIDAY", "WEATHER", "MAINTENANCE",
                            "CONSTRUCTION", "POLICE_ACTIVITY", "MEDICAL_EMERGENCY"), 1)),
    "Effect": dict(enumerate(("NO_SERVICE", "REDUCED_SERVICE", "SIGNIFICANT_DELAYS", "DETOUR",
                             "ADDITIONAL_SERVICE", "MODIFIED_SERVICE", "OTHER_EFFECT",
                             "UNKNOWN_EFFECT", "STOP_MOVED", "NO_EFFECT", "ACCESSIBILITY_ISSUE"), 1)),
    "SeverityLevel": dict(enumerate(("UNKNOWN_SEVERITY", "INFO", "WARNING", "SEVERE"), 1)),
    "ScheduleRelationship": {0: "SCHEDULED", 1: "ADDED", 2: "UNSCHEDULED", 3: "CANCELED",
                             5: "REPLACEMENT", 6: "DUPLICATED", 7: "DELETED", 8: "NEW"},
    "RouteType": {0: "TRAM", 1: "SUBWAY", 2: "RAIL", 3: "BUS", 4: "FERRY", 5: "CABLE_TRAM",
                  6: "AERIAL_LIFT", 7: "FUNICULAR", 11: "TROLLEYBUS", 12: "MONORAIL"},
    "DirectionId": {0: "DIRECTION_0", 1: "DIRECTION_1"},
}
DEFAULTS = {"Cause": 1, "Effect": 8, "SeverityLevel": 1, "ScheduleRelationship": 0}
ALERT_ENUMS = ("Cause", "Effect", "SeverityLevel")
SELECTOR_FIELDS = ("AgencyId", "RouteId", "RouteType", "StopId", "DirectionId", "Trip")
TRIP_FIELDS = ("TripId", "RouteId", "StartDate", "StartTime", "DirectionId", "ScheduleRelationship")
ARRAY_FIELDS = ("InformedEntity", "ActivePeriod")


def note(findings, code, path):
    findings.append({"code": code, "path": list(path)})


def presence(obj, key):
    return {"present": True, "raw": obj[key]} if key in obj else {"present": False}


def enum(obj, key, findings, path):
    value = obj.get(key)
    known = ENUMS[key]
    default = DEFAULTS.get(key)
    supplied = None
    if key not in obj:
        status = "ABSENT"
    elif value is None:
        status = "EXPLICIT_NULL"
    elif type(value) is not int:
        status = "INVALID_TYPE"
    elif value not in known:
        status = "UNKNOWN_CODE"
    else:
        supplied = known[value]
        status = "EXPLICIT_DEFAULT" if value == default else "DECODED"
    if status not in {"DECODED", "EXPLICIT_DEFAULT"}:
        note(findings, "ENUM_" + status, (*path, key))
    return {**presence(obj, key), "status": status, "symbol": supplied, "mapping": MAPPING,
            "specification_default": {"code": default, "symbol": known[default]} if default is not None else None}


def _identifier_value(value):
    return isinstance(value, str) and bool(value.strip())


def _trip_context_valid(trip):
    if "StartDate" in trip:
        day = trip["StartDate"]
        if not isinstance(day, str) or not re.fullmatch(r"[0-9]{8}", day):
            return False
        try:
            date.fromisoformat(day)
        except ValueError:
            return False
    if "StartTime" in trip:
        clock = trip["StartTime"]
        if not isinstance(clock, str) or not re.fullmatch(r"[0-9]+:[0-5][0-9]:[0-5][0-9]", clock):
            return False
    return True


def selector_sortable(value):
    if not isinstance(value, dict) or not value or value.keys() - set(SELECTOR_FIELDS):
        return False
    if any(not _identifier_value(value[k]) for k in ("AgencyId", "RouteId", "StopId") if k in value):
        return False
    if any(type(value[k]) is not int or value[k] not in ENUMS[k] for k in ("RouteType", "DirectionId") if k in value):
        return False
    if "DirectionId" in value and "RouteId" not in value:
        return False
    if "Trip" not in value:
        return True
    trip = value["Trip"]
    return (isinstance(trip, dict) and bool({"TripId", "RouteId"} & trip.keys())
            and not trip.keys() - set(TRIP_FIELDS)
            and all(_identifier_value(trip[k]) for k in ("TripId", "RouteId") if k in trip)
            and _trip_context_valid(trip)
            and all(type(trip[k]) is int and trip[k] in ENUMS[k] for k in ("DirectionId", "ScheduleRelationship") if k in trip))


def _identifier_notes(obj, names, findings, path):
    for key in names:
        if key not in obj:
            continue
        if not isinstance(obj[key], str):
            note(findings, "INVALID_IDENTIFIER_TYPE", (*path, key))
        elif not obj[key].strip():
            note(findings, "EMPTY_IDENTIFIER", (*path, key))


def _extensions(obj, known, findings, path):
    extensions = {key: obj[key] for key in sorted(obj.keys() - set(known))}
    for key in extensions:
        note(findings, "UNKNOWN_FIELD", (*path, key))
    return extensions


def selector_detail(value, findings, path):
    if not isinstance(value, dict):
        note(findings, "UNSUPPORTED_SELECTOR", path)
        return {}
    _identifier_notes(value, ("AgencyId", "RouteId", "StopId"), findings, path)
    result = {"fields": {k: presence(value, k) for k in SELECTOR_FIELDS if k != "Trip"},
              "extensions": _extensions(value, SELECTOR_FIELDS, findings, path),
              "enum_metadata": {k: enum(value, k, findings, path) for k in ("RouteType", "DirectionId") if k in value}}
    if not selector_sortable(value):
        note(findings, "UNSUPPORTED_SELECTOR", path)
    if "Trip" in value:
        trip, trip_path = value["Trip"], (*path, "Trip")
        if not isinstance(trip, dict) or not {"TripId", "RouteId"} & trip.keys() or not _trip_context_valid(trip):
            note(findings, "MALFORMED_TRIP", trip_path)
        if isinstance(trip, dict):
            _identifier_notes(trip, ("TripId", "RouteId", "StartDate", "StartTime"), findings, trip_path)
            result["trip"] = {"fields": {k: presence(trip, k) for k in TRIP_FIELDS},
                              "extensions": _extensions(trip, TRIP_FIELDS, findings, trip_path),
                              "schedule_relationship": enum(trip, "ScheduleRelationship", findings, trip_path),
                              "direction": enum(trip, "DirectionId", findings, trip_path) if "DirectionId" in trip else None,
                              "occurrence_context": "PROVIDER_DATE_OR_TIME" if any(_identifier_value(trip.get(k)) for k in ("StartDate", "StartTime"))
                              else "INSTANCE_UNRESOLVED"}
    return result


def valid_timestamp(value):
    return type(value) is int and 0 <= value <= 253402300799


def period_sortable(value):
    return (isinstance(value, dict) and not value.keys() - {"Start", "End"}
            and all(valid_timestamp(x) for x in value.values())
            and ("Start" not in value or "End" not in value or value["Start"] < value["End"]))


def period_detail(value, findings, path):
    result = {"evidence_source": "provider_communication_period",
              "boundary_convention": "start_inclusive_end_exclusive"}
    if not isinstance(value, dict):
        note(findings, "INVALID_PERIOD", path)
        return {**result, "status": "INVALID"}
    invalid = False
    for key in ("Start", "End"):
        endpoint = presence(value, key)
        if key not in value:
            kind = "OPEN"
        elif valid_timestamp(value[key]):
            kind = "EXPLICIT_UTC"
        else:
            kind = "INVALID"
            invalid = True
            note(findings, "INVALID_TIMESTAMP", (*path, key))
        result[key.lower()] = {**endpoint, "type": kind, "utc": utc(value[key]) if kind == "EXPLICIT_UTC" else None}
    if all(valid_timestamp(value.get(k)) for k in ("Start", "End")) and value["Start"] >= value["End"]:
        invalid = True
        note(findings, "INVALID_INTERVAL_ORDER", path)
    if not {"Start", "End"} & value.keys():
        note(findings, "BOTH_PERIOD_ENDPOINTS_ABSENT", path)
    result["extensions"] = _extensions(value, ("Start", "End"), findings, path)
    result["status"] = "INVALID" if invalid else "VALID_WITH_EXTENSIONS" if result["extensions"] else "VALID"
    return result


def array_plan(body, field):
    """Return comparison shape, unambiguous groups and raw-position-to-group indices."""
    if field not in body:
        return {"mode": "ABSENT"}, [], []
    raw = body[field]
    if not isinstance(raw, list):
        return {"mode": "INVALID", "raw": raw}, [], []
    sortable = selector_sortable if field == "InformedEntity" else period_sortable
    safe = all(sortable(item) for item in raw)
    keys = list(map(canonical, raw))
    counts = Counter(keys)
    by_key = dict(zip(keys, raw))
    order = sorted(by_key) if safe else list(by_key)
    groups = [{"raw": by_key[key], "multiplicity": counts[key]} for key in order]
    positions = {key: index for index, key in enumerate(order)}
    shape = {"mode": "MULTISET" if safe else "ORDERED_UNSUPPORTED", "items": groups if safe else raw}
    return shape, groups, [positions[key] for key in keys]


def array_details(field, plan, findings):
    shape, groups, positions = plan
    path = (field,)
    selector = field == "InformedEntity"
    if shape["mode"] in {"ABSENT", "INVALID"}:
        note(findings, ("MISSING_" if shape["mode"] == "ABSENT" else "INVALID_") + field.upper(), path)
    elif not groups:
        note(findings, "EMPTY_" + field.upper(), path)
    if len(positions) > len(groups):
        note(findings, "DUPLICATE_SELECTOR" if selector else "DUPLICATE_PERIOD", path)
    if not selector and len(positions) > 1:
        note(findings, "MULTIPLE_PERIODS", path)
    detail = selector_detail if selector else period_detail
    return {"mode": shape["mode"], "occurrences": len(positions),
            "groups": [{**group, **detail(group["raw"], findings, (*path, index))}
                       for index, group in enumerate(groups)],
            **({"raw": shape["raw"]} if shape["mode"] == "INVALID" else {})}
