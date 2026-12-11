"""Pinned Phase 10 text with an independent path to each original occurrence."""

from collections import defaultdict
from dataclasses import dataclass, field

from ..archive import Archive, transaction
from ..feed import alert_hashes, canonical
from ..preprocessing.records import DEFAULT_TEXT_POLICY, TTS_POLICY, fingerprint
from ..preprocessing.storage import load
from ..preprocessing.text import PRIMARY, TTS, model_view
from .evidence import raw_span


@dataclass
class Sample:
    text_id: str
    sections: dict
    sources: list = field(default_factory=list)


class Corpus:
    def __init__(self, build, archive_path, with_tts=False):
        self.manifest, self.tables = load(build)
        self.samples = {}
        records = {row["content_id"]: row for row in self.tables["records"]}
        versions = {row["structural_version"]: row for row in self.tables["versions"]}
        observations = {row["id"]: row for row in self.tables["observations"]}
        groups = {item: group["group_id"] for group in self.tables["leakage_groups"] for item in group["members"]}
        with Archive(archive_path, read_only=True) as archive, transaction(archive.db, read_only=True):
            alerts = {}
            for row in self.tables["occurrences"]:
                obs_id = row["observation_id"]
                v = versions[row["structural_version"]]
                n = records[v["content_id"]]
                view = model_view(n["text_sections"], with_tts=with_tts)
                if not any(view.values()):
                    continue
                if obs_id not in alerts:
                    saved = archive.observation(obs_id)
                    if saved["payload_sha"] != observations[obs_id]["payload_sha"]:
                        raise ValueError("BUILD_ARCHIVE_PAYLOAD_MISMATCH")
                    alerts[obs_id] = list(archive.checked_feed(saved).alerts.items())
                alert_id, body = alerts[obs_id][row["entity_index"]]
                if canonical(alert_hashes(v["source"], alert_id, body)) != canonical(v["phase9"]) or v["alert_id"] != alert_id:
                    raise ValueError("BUILD_ARCHIVE_ALERT_MISMATCH")
                key = n["fingerprints"]["text_with_tts" if with_tts else "text"]
                if key != fingerprint(TTS_POLICY if with_tts else DEFAULT_TEXT_POLICY, view):
                    raise ValueError("PHASE10_TEXT_DIGEST_MISMATCH")
                sample = self.samples.setdefault(key, Sample(key, n["text_sections"]))
                if model_view(sample.sections, with_tts=with_tts) != view:
                    raise ValueError("TEXT_FINGERPRINT_COLLISION")
                sample.sources.append({"build": self.manifest["build_id"], "observation_id": obs_id,
                                       "payload_sha": observations[obs_id]["payload_sha"], "entity_index": row["entity_index"],
                                       "alert_id": alert_id, "alert_identity": v["phase9"]["identity"],
                                       "source": v["source"], "structural_version": v["structural_version"],
                                       "normalized_version": v["normalized_version"], "content_id": n["content_id"],
                                       "leakage_group": groups[v["phase9"]["identity"]],
                                       "translations": _translations(body, n, view, with_tts)})

    def select(self, ids=None):
        if ids is None:
            return [self.samples[key] for key in sorted(self.samples)]
        if set(ids) - self.samples.keys():
            raise ValueError("UNKNOWN_TEXT_INPUT")
        return [self.samples[key] for key in dict.fromkeys(ids)]


def _translations(body, record, view, with_tts):
    fields = PRIMARY | TTS if with_tts else PRIMARY
    result = {}
    for field, label in fields.items():
        entries = record["translated_evidence"]["fields"].get(field, {}).get("translations", [])
        by_primary = defaultdict(list)
        roots = []
        for item in entries:
            if item["blank"]:
                continue
            current = item["index"]
            if item["duplicate_of"] is None:
                roots.append(current)
                root = current
            else:
                root = item["duplicate_of"]
            raw = body[field]["Translation"][current]
            if raw["Text"].replace("\r\n", "\n").replace("\r", "\n").strip() != item["derived"]:
                raise ValueError("PHASE10_TRANSLATION_TEXT_MISMATCH")
            by_primary[root].append({"path": [field, "Translation", current, "Text"], "raw": raw["Text"],
                                     "language": raw.get("Language"), "language_present": "Language" in raw})
        result[label] = [by_primary[key] for key in roots]
        if len(result[label]) != len(view[label]):
            raise ValueError("MODEL_VIEW_TRANSLATION_MISMATCH")
    return result


def associate(sample, view, locations):
    """Map model-view positions anew for every lineage association."""
    output = []
    for source in sample.sources:
        result = {k: v for k, v in source.items() if k != "translations"}
        result["evidence"] = []
        for item in locations:
            label, entry = item["section"], item["entry_index"]
            for original in source["translations"][label][entry]:
                span = raw_span(original["raw"], view[label][entry], item["derived_span"])
                result["evidence"].append({**item, "raw_path": ["Entity", source["entity_index"], "Alert", *original["path"]],
                                           "raw_span": span, "raw_status": "LOCATED" if span else "UNRESOLVED",
                                           "language": original["language"], "language_present": original["language_present"]})
        output.append(result)
    return output
