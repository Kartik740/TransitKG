"""511 JSON envelope validation and Phase 9 logical identity contract."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json


ENDPOINT = "https://api.511.org/transit/servicealerts"
PUBLIC_URL = ENDPOINT + "?agency=RG&format=json"
SOURCE = "511-sf-bay:servicealerts:RG:json"
CONTRACT = "transitkg-realtime-v1"
TEXT = ("HeaderText", "DescriptionText")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def utc(seconds):
    return (EPOCH + timedelta(seconds=seconds)).isoformat()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    """Compact sorted JSON. Decimal avoids binary rounding of provider numbers."""
    if isinstance(value, dict):
        return "{" + ",".join(canonical(k) + ":" + canonical(value[k]) for k in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(canonical, value)) + "]"
    if isinstance(value, Decimal):
        sign, digits, exponent = value.as_tuple()
        coefficient = "".join(map(str, digits)).rstrip("0")
        if not coefficient:
            return "-0e0" if sign else "0e0"
        exponent += len(digits) - len(coefficient)
        return ("-" if sign else "") + coefficient + "e" + str(exponent)
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def digest(domain, value):
    return sha(canonical([CONTRACT, domain, value]).encode("ascii"))


def select(obj, fields):
    return {key: obj[key] for key in fields if key in obj}


def alert_hashes(source, alert_id, alert):
    body = digest("body", alert)
    return {
        "identity": digest("alert-identity", [source, alert_id]),
        "version": digest("alert-version", [source, alert_id, body]),
        "body": body,
        "text": digest("header-description", select(alert, TEXT)),
        "selectors": digest("selectors", select(alert, ("InformedEntity",))),
        "active_period": digest("active-period", select(alert, ("ActivePeriod",))),
    }


class FeedError(ValueError):
    """Machine-readable failure with no input fragments."""


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise FeedError("DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def reject_constant(_):
    raise FeedError("NON_JSON_NUMBER")


def parse_json(data):
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_object,
                          parse_float=Decimal, parse_constant=reject_constant)
    except FeedError:
        raise
    except (UnicodeError, ValueError, ArithmeticError, RecursionError):
        raise FeedError("INVALID_JSON") from None


@dataclass(frozen=True)
class Feed:
    version: str
    schedule_version: str | None
    timestamp: int
    alerts: dict
    feed_digest: str

    @property
    def semantics(self):
        return [self.version, self.schedule_version, "FULL_DATASET"]


OTHER_ENTITY = {"TripUpdate", "Vehicle", "VehiclePosition", "Shape", "Stop",
                "TripModification", "TripModifications", "trip_update", "vehicle",
                "shape", "stop", "trip_modifications", "alert", "is_deleted"}


def validate(data):
    obj = parse_json(data)
    if not isinstance(obj, dict) or not isinstance(obj.get("Header"), dict):
        raise FeedError("INVALID_HEADER")
    header = obj["Header"]
    version = header.get("GtfsRealtimeVersion")
    if version not in ("1.0", "2.0"):
        raise FeedError("UNSUPPORTED_FEED_VERSION")
    mode = header.get("Incrementality")
    if type(mode) is int and mode == 1:
        raise FeedError("UNSUPPORTED_DIFFERENTIAL")
    if type(mode) is not int or mode != 0:
        raise FeedError("UNSUPPORTED_INCREMENTALITY")
    stamp = header.get("Timestamp")
    if type(stamp) is not int or not 0 < stamp <= 253402300799:
        raise FeedError("INVALID_FEED_TIMESTAMP")
    if "FeedVersion" in header and not isinstance(header["FeedVersion"], str):
        raise FeedError("INVALID_SCHEDULE_VERSION")
    if not isinstance(obj.get("Entity"), list):
        raise FeedError("INVALID_ENTITY_COLLECTION")

    alerts = {}
    for entity in obj["Entity"]:
        if not isinstance(entity, dict):
            raise FeedError("INVALID_ENTITY")
        if OTHER_ENTITY.intersection(entity) or ("IsDeleted" in entity and entity["IsDeleted"] is not False):
            raise FeedError("UNEXPECTED_ENTITY_TYPE")
        alert_id = entity.get("Id")
        if not isinstance(alert_id, str) or not alert_id:
            raise FeedError("INVALID_ALERT_ID")
        try:
            alert_id.encode("utf-8")
        except UnicodeError:
            raise FeedError("INVALID_ALERT_ID") from None
        if alert_id in alerts:
            raise FeedError("DUPLICATE_ALERT_ID")
        if not isinstance(entity.get("Alert"), dict):
            raise FeedError("INVALID_ALERT_BODY")
        alerts[alert_id] = entity["Alert"]

    content = {**obj, "Header": {k: v for k, v in header.items() if k != "Timestamp"}}
    try:
        feed_digest = digest("envelope-without-timestamp", content)
    except RecursionError:
        raise FeedError("EXCESSIVE_JSON_NESTING") from None
    return Feed(version, header.get("FeedVersion"), stamp, alerts, feed_digest)
