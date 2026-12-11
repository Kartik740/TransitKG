"""Translated evidence and tightly scoped model-facing text views."""

from collections import Counter
import re

from .fields import note, presence


PRIMARY = {"HeaderText": "header", "DescriptionText": "description"}
TTS = {"TtsHeaderText": "tts_header", "TtsDescriptionText": "tts_description"}
TRANSLATED = (*PRIMARY, *TTS, "Url", "CauseDetail", "EffectDetail", "ImageAlternativeText")
KNOWN_LANGUAGES = {"en", "es", "vi", "zh"}
URL = re.compile(r'https?://[^\s<>"\']+', re.IGNORECASE)
TEMPORAL = {
    "immediate": r"\bimmediately\b",
    "open_ended": r"\buntil further notice\b|hasta nuevo aviso|另行通知",
    "as_of": r"\bas of\b|a partir del|开始日期",
    "recurrence": r"\b(?:weekdays?|weekends?|daily|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|saturdays?|sundays?)\b|entre semana|工作日",
    "permanence": r"\bpermanent(?:ly)?\b|\bpermanente\b|永久",
    "clock_time": r"\b(?:\d{1,2}:\d{2}(?:\s*[ap]\.?\s*m\.?)?|\d{1,2}\s*[ap]\.?\s*m\.?)",
    "date_text": (r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
                  r"\s+\d{1,2}\b(?:\s*,\s*\d{1,2}(?=\s*[,;&]|\s+and\s|\s*$))*"
                  r"(?:\s*,?\s*\d{4}\b)?|\b\d{1,2}/\d{1,2}/(?:\d{4}|\d{2})\b"
                  r"|\b\d{1,2}\s+de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)\b"
                  r"|\d{1,2}\s*月\s*\d{1,2}\s*日"),
}
PATTERNS = {label: re.compile(pattern, re.IGNORECASE) for label, pattern in TEMPORAL.items()}


def _matches(raw, path, pattern, label):
    return [{"type": label, "path": list(path), "span": [m.start(), m.end()], "text": m.group()}
            for m in pattern.finditer(raw)]


def text_evidence(body, findings):
    fields, urls, temporal = {}, [], []
    model = {label: [] for label in (*PRIMARY.values(), *TTS.values())}
    for key in TRANSLATED:
        if key not in body:
            if key in PRIMARY:
                note(findings, "MISSING_TRANSLATED_FIELD", (key,))
            continue
        value = body[key]
        view = {**presence(body, key), "translations": []}
        fields[key] = view
        if not isinstance(value, dict) or not isinstance(value.get("Translation"), list):
            note(findings, "MALFORMED_TRANSLATED_FIELD", (key,))
            continue
        for extension in sorted(value.keys() - {"Translation"}):
            note(findings, "UNKNOWN_FIELD", (key, extension))
        seen = {}
        for index, entry in enumerate(value["Translation"]):
            path = (key, "Translation", index)
            if not isinstance(entry, dict):
                note(findings, "MALFORMED_TRANSLATION", path)
                continue
            for extension in sorted(entry.keys() - {"Text", "Language"}):
                note(findings, "UNKNOWN_FIELD", (*path, extension))
            language = entry.get("Language")
            if not isinstance(language, str) or not language:
                note(findings, "MISSING_OR_INVALID_LANGUAGE", (*path, "Language"))
            elif language.split("-")[0].lower() not in KNOWN_LANGUAGES:
                note(findings, "UNPROFILED_LANGUAGE", (*path, "Language"))
            raw = entry.get("Text")
            if not isinstance(raw, str):
                note(findings, "MISSING_OR_INVALID_TEXT", (*path, "Text"))
                continue
            derived = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
            ref = {"index": index, "path": [*path, "Text"], "language": presence(entry, "Language"),
                    "derived": derived, "blank": not derived,
                    "derived_source_span": [len(raw) - len(raw.lstrip()), len(raw.rstrip())] if derived else None,
                    "duplicate_of": seen.get(raw)}
            if raw in seen:
                note(findings, "DUPLICATE_TRANSLATION_TEXT", (*path, "Text"))
            else:
                seen[raw] = index
                if derived and (key in PRIMARY or key in TTS):
                    model[(PRIMARY | TTS)[key]].append(derived)
            if not derived:
                note(findings, "BLANK_TRANSLATION_TEXT", (*path, "Text"))
            if re.search(r"[\u3400-\u9fff]", raw) and re.search(r"[A-Za-z]{3}", raw):
                note(findings, "POTENTIALLY_EMBEDDED_MULTILINGUAL", (*path, "Text"))
            view["translations"].append(ref)
            urls.extend(_matches(raw, (*path, "Text"), URL, "source_url"))
            if key != "Url":
                for label, pattern in PATTERNS.items():
                    temporal.extend(_matches(raw, (*path, "Text"), pattern, label))
        if key == "DescriptionText" and not model["description"]:
            note(findings, "EMPTY_DESCRIPTION", (key,))
    if not (model["header"] or model["description"]):
        note(findings, "NO_DEFAULT_MODEL_TEXT", ())
    return {"fields": fields, "urls": urls, "temporal_candidates": temporal}, model


def model_view(sections, *, with_tts=False):
    """Return only whitelisted natural language under fixed section labels."""
    keys = (*PRIMARY.values(), *TTS.values()) if with_tts else tuple(PRIMARY.values())
    return {key: sections[key] for key in keys}


def translated_extensions(fields):
    """Fingerprint unfamiliar translated content, including complete malformed entries."""
    result = {}
    for key, field in fields.items():
        raw = field["raw"]
        if not isinstance(raw, dict) or not isinstance(raw.get("Translation"), list):
            result[key] = raw
            continue
        unknown = {k: v for k, v in raw.items() if k != "Translation"}
        entries = []
        for index, entry in enumerate(raw["Translation"]):
            if not isinstance(entry, dict):
                entries.append([index, entry])
            elif entry.keys() - {"Text", "Language"}:
                entries.append([index, {k: v for k, v in entry.items() if k not in {"Text", "Language"}}])
        if unknown or entries:
            result[key] = [unknown, entries]
    return result


def translation_counts(record):
    result = Counter()
    for field in record["translated_evidence"]["fields"].values():
        for entry in field["translations"]:
            result["translations"] += 1
            result["blank_translations"] += entry["blank"]
            result["duplicate_translation_texts"] += entry["duplicate_of"] is not None
    return result
