"""Validate candidate structure and locate cited text independently of the model."""

from functools import lru_cache
import re

from jsonschema import Draft202012Validator

from ..feed import FeedError, parse_json
from .contract import schema


@lru_cache(maxsize=1)
def _validator():
    Draft202012Validator.check_schema(schema())
    return Draft202012Validator(schema())


def quote_span(text, quote, occurrence=None):
    if not quote.strip():
        return None, "BLANK_QUOTE"
    matches, cursor = [], 0
    while (start := text.find(quote, cursor)) >= 0:
        matches.append(start)
        cursor = start + 1
    if not matches:
        return None, "QUOTE_NOT_FOUND"
    if len(matches) != 1 and occurrence is None:
        return None, "QUOTE_AMBIGUOUS"
    index = 0 if occurrence is None else occurrence
    if index >= len(matches):
        return None, "INVALID_QUOTE_OCCURRENCE"
    return [matches[index], matches[index] + len(quote)], None


def raw_span(raw, expected, span):
    """Undo newline conversion and edge stripping for a verified Unicode span."""
    starts, ends, chars = [], [], []
    index = 0
    while index < len(raw):
        starts.append(index)
        ch = raw[index]
        index += 1
        if ch == "\r":
            if index < len(raw) and raw[index] == "\n":
                index += 1
            ch = "\n"
        chars.append(ch)
        ends.append(index)
    joined = "".join(chars)
    if joined.strip() != expected:
        return None
    offset = len(joined) - len(joined.lstrip())
    return [starts[offset + span[0]], ends[offset + span[1] - 1]]


def validate_response(response, view):
    """Return a preliminary status, decoded value, and candidate-side evidence locations."""
    if response.outcome != "COMPLETED":
        return {"status": response.outcome, "findings": []}
    if not response.text or not response.text.strip():
        return {"status": "EMPTY_RESPONSE", "findings": []}
    if len(response.text.encode("utf-8")) > 1_000_000:
        return {"status": "RESPONSE_TOO_LARGE", "findings": []}
    try:
        value = parse_json(response.text.encode("utf-8"))
    except FeedError as exc:
        return {"status": str(exc), "findings": []}
    errors = [{"path": list(err.absolute_path), "code": str(err.validator).upper()}
              for err in _validator().iter_errors(value)]
    if errors:
        return {"status": "SCHEMA_INVALID", "json_valid": True, "findings": errors}
    findings, locations = [], []

    def note(code, path):
        findings.append({"code": code, "path": list(path)})

    if bool(value["events"]) == (value["no_event_reason"] is not None):
        note("INCONSISTENT_EVENT_STATUS", ())
    event_ids, all_mention_ids = set(), set()
    for i, event in enumerate(value["events"]):
        path = ("events", i)
        if not event["id"].strip() or event["id"] in event_ids:
            note("DUPLICATE_OR_EMPTY_EVENT_ID", path)
        event_ids.add(event["id"])
        mentions = set()
        for j, mention in enumerate(event["mentions"]):
            loc = (*path, "mentions", j)
            if not mention["id"].strip() or mention["id"] in all_mention_ids:
                note("DUPLICATE_OR_EMPTY_MENTION_ID", loc)
            mentions.add(mention["id"])
            all_mention_ids.add(mention["id"])
            if not any(mention["surface"] in evidence["quote"] for evidence in mention["evidence"]):
                note("MENTION_SURFACE_NOT_QUOTED", loc)
            identifier = mention.get("reported_identifier")
            identifier_evidence = mention.get("identifier_evidence", [])
            if identifier is None and (identifier_evidence or "identifier_type" in mention):
                note("ORPHAN_IDENTIFIER_METADATA", loc)
            if identifier is not None:
                token = re.escape(identifier)
                before = r"(?<!\w)" if identifier[0].isalnum() else ""
                after = r"(?!\w)" if identifier[-1].isalnum() else ""
                if not any(re.search(before + token + after, e["quote"]) for e in identifier_evidence):
                    note("IDENTIFIER_NOT_QUOTED", loc)
        for j, impact in enumerate(event["impacts"]):
            if len(set(impact["mentions"])) != len(impact["mentions"]) or set(impact["mentions"]) - mentions:
                note("INVALID_IMPACT_MENTIONS", (*path, "impacts", j))
            if not any(impact[key] for key in ("mentions", "claims", "temporal")):
                note("EMPTY_IMPACT", (*path, "impacts", j))
        for j, item in enumerate(event["uncertainty"]):
            quotes = {(e["section"], e["entry_index"], e["quote"]) for e in item["evidence"]}
            needed = {"CONFLICTING": 2, "AMBIGUOUS": 1, "EXPLICITLY_UNKNOWN": 1}.get(item["state"], 0)
            if len(quotes) < needed:
                note("MISSING_UNCERTAINTY_EVIDENCE", (*path, "uncertainty", j))

    def walk(item, path=()):
        if isinstance(item, list):
            for i, child in enumerate(item):
                walk(child, (*path, i))
        elif isinstance(item, dict):
            if "expression" in item and not any(item["expression"] in e["quote"] for e in item["evidence"]):
                note("TEMPORAL_EXPRESSION_NOT_QUOTED", path)
            if "quote" in item:
                section, index = item["section"], item["entry_index"]
                if section not in view or index >= len(view[section]):
                    note("INVALID_EVIDENCE_ENTRY", path)
                else:
                    span, error = quote_span(view[section][index], item["quote"], item.get("match_index"))
                    if error:
                        note(error, path)
                    else:
                        locations.append({"claim_path": list(path[:-2]), "citation_path": list(path),
                                          "section": section, "entry_index": index, "derived_span": span})
            for key, child in item.items():
                walk(child, (*path, key))
    walk(value)
    return {"status": "CANDIDATE" if not findings else "EVIDENCE_OR_ASSERTION_INVALID",
            "json_valid": True, "schema_valid": True, "candidate": value,
            "locations": locations, "findings": findings}
