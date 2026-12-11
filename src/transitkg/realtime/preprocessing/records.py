"""Independent normalized fingerprints and conservative change routing."""

from ..feed import canonical, select, sha
from .fields import ALERT_ENUMS, ARRAY_FIELDS, array_details, array_plan, enum, note
from .text import PRIMARY, TRANSLATED, TTS, model_view, text_evidence, translated_extensions


VERSION = "transitkg-alert-preprocessing-v1"
DEFAULT_TEXT_POLICY = "phase10-header-description-exact-text-dedup-v1"
TTS_POLICY = "phase10-header-description-plus-tts-v1"
KNOWN_ALERT_FIELDS = set((*ARRAY_FIELDS, *ALERT_ENUMS, *TRANSLATED, "Image"))


def fingerprint(domain, value):
    return sha(canonical([VERSION, domain, value]).encode("ascii"))


def prepare(body):
    plans = {field: array_plan(body, field) for field in ARRAY_FIELDS}
    raw_other = {key: value for key, value in body.items() if key not in ARRAY_FIELDS}
    # Only the two designated, fully understood arrays may change ordering.
    shape = {**raw_other, **{field: plan[0] for field, plan in plans.items()}}
    return fingerprint("content", shape), plans


def normalize(body, key, plans):
    findings = []
    enums = {field: enum(body, field, findings, ()) for field in ALERT_ENUMS}
    arrays = {field: array_details(field, plan, findings) for field, plan in plans.items()}
    unknown = {field: body[field] for field in sorted(body.keys() - KNOWN_ALERT_FIELDS)}
    for field in unknown:
        note(findings, "UNKNOWN_FIELD", (field,))
    text, sections = text_evidence(body, findings)
    hashes = {
        "content": key,
        "text": fingerprint(DEFAULT_TEXT_POLICY, model_view(sections)),
        "text_with_tts": fingerprint(TTS_POLICY, model_view(sections, with_tts=True)),
        "enums": fingerprint("enums", select(body, ALERT_ENUMS)),
        "evidence": fingerprint("other-evidence", select(body, ("Url", "Image", "ImageAlternativeText",
                                                                 "CauseDetail", "EffectDetail"))),
        "unknown": fingerprint("unknown", unknown),
        "translation_extensions": fingerprint("translation-extensions", translated_extensions(text["fields"])),
    }
    for field, (shape, groups, _) in plans.items():
        ordered_keys = sorted(groups, key=lambda item: canonical(item["raw"]))
        hashes[field] = fingerprint(field, shape)
        hashes[field + "_multiset"] = fingerprint(field + "-multiset",
                                                   ordered_keys if "items" in shape else shape)
        hashes[field + "_distinct"] = fingerprint(field + "-distinct",
                                                   [item["raw"] for item in ordered_keys] if "items" in shape else shape)
    usage = {"text_only": bool(sections["header"] or sections["description"]),
              "scope_needs_review": arrays["InformedEntity"]["mode"] != "MULTISET" or not arrays["InformedEntity"]["groups"],
              "structured_time_needs_review": arrays["ActivePeriod"]["mode"] != "MULTISET" or not arrays["ActivePeriod"]["groups"]}
    return {"content_id": key, "preprocessing_version": VERSION, "fingerprints": hashes,
            "structured_metadata": enums, "selectors": arrays["InformedEntity"],
            "communication_periods": arrays["ActivePeriod"], "translated_evidence": text,
            "text_sections": sections, "other_structured_evidence": select(body, ("Image",)),
            "unknown_fields": unknown, "usability": usage, "quality": findings,
            "status": ("UNSUPPORTED_STRUCTURE" if any(array["mode"] in {"INVALID", "ORDERED_UNSUPPORTED"} for array in arrays.values())
                       else "PREPROCESSED_WITH_WARNINGS" if findings else "PREPROCESSED")}


def classify(event, old, new, before, after):
    lifecycle = event["classification"]
    hints = ["reevaluate_time_dependent_applicability"]
    if before and before["acquisition"].get("static_release_context") != after["acquisition"].get("static_release_context"):
        hints.append("review_static_release_context")
    if lifecycle == "UNCHANGED":
        return "STRUCTURALLY_UNCHANGED", [], hints + ["reuse_content_if_dependencies_match"]
    if lifecycle != "MODIFIED":
        return None, [], hints + ["review_future_publication_lifecycle"]

    fields = set(event["changed_fields"])
    a, b = old["fingerprints"], new["fingerprints"]
    tags = []
    for field, reason, hint, array in (("InformedEntity", "SELECTOR_MEMBERSHIP", "review_grounding_and_scope", "selectors"),
                                       ("ActivePeriod", "STRUCTURED_TIME", "review_structured_time", "communication_periods")):
        if field not in fields:
            continue
        if a[field] == b[field]:
            tags.append("ORDERING_ONLY")
        elif any(row[array]["mode"] in {"ORDERED_UNSUPPORTED", "INVALID"} for row in (old, new)):
            tags.append("UNKNOWN_OR_UNSUPPORTED")
            hints.extend((hint, "review_retained_unsupported_fields"))
        elif a[field + "_distinct"] == b[field + "_distinct"]:
            tags.append("DUPLICATE_MULTIPLICITY_ONLY")
            hints.append("review_duplicate_multiplicity")
        else:
            tags.append(reason)
            hints.append(hint)
    if fields.intersection((*PRIMARY, *TTS)):
        if a["text"] != b["text"] or a["text_with_tts"] != b["text_with_tts"]:
            tags.append("TEXT")
            hints.append("review_extraction_input" if a["text"] != b["text"] else "review_optional_tts_input")
        else:
            tags.append("EVIDENCE")
            hints.append("review_original_text_evidence")
    if fields.intersection(ALERT_ENUMS):
        tags.append("STRUCTURED_ENUM")
        if fields.intersection(("Cause", "Effect")):
            hints.append("review_structured_semantics")
        if "SeverityLevel" in fields:
            hints.append("review_severity")
    if a["evidence"] != b["evidence"]:
        tags.append("EVIDENCE")
        hints.append("review_evidence_and_provenance")
    if a["unknown"] != b["unknown"] or a["translation_extensions"] != b["translation_extensions"]:
        tags.append("UNKNOWN_OR_UNSUPPORTED")
        hints.append("review_retained_unsupported_fields")
    unique = sorted(set(tags))
    meaningful = set(unique) - {"ORDERING_ONLY"}
    if not meaningful and a["content"] == b["content"]:
        return "ORDERING_ONLY", unique, hints + ["reuse_content_if_dependencies_match"]
    if not meaningful:
        return "UNKNOWN_OR_UNSUPPORTED", unique, hints + ["review_retained_unsupported_fields"]
    return (next(iter(meaningful)) if len(meaningful) == 1 else "MULTIPLE_RELEVANT_FIELDS",
            unique, sorted(set(hints)))
