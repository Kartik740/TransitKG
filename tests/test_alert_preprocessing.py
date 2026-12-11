"""Phase 10 synthetic cases and archived real-observation regressions."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from transitkg._workspace import ROOT
from transitkg.realtime.archive import Archive, ArchiveError
from transitkg.realtime.changes import compare
from transitkg.realtime.collector import DEFAULT_ARCHIVE
from transitkg.realtime.feed import alert_hashes, canonical, sha
from transitkg.realtime.preprocess import BASELINE, _corpus, main
from transitkg.realtime.preprocessing.corpus import prepare_corpus, read_inputs
from transitkg.realtime.preprocessing.fields import enum
from transitkg.realtime.preprocessing.records import classify, normalize, prepare
from transitkg.realtime.preprocessing.storage import load, publish
from transitkg.realtime.preprocessing.text import model_view
from transitkg.validation.static_readiness import index_counts


def translated(*entries):
    return {"Translation": [{"Language": lang, "Text": text} for lang, text in entries]}


def record(body):
    return normalize(body, *prepare(body))


def classify_pair(a, b):
    obs = {"id": "x", "kind": "historical", "source": "fixture",
           "semantics": ["1.0", None, "FULL_DATASET"], "acquisition": {}, "stamp": 10}
    later = {**obs, "id": "y", "stamp": 11}
    event, = compare(obs, later, {"exact ": a}, {"exact ": b})["ledger"]
    return classify(event, record(a), record(b), obs, later)


class FieldTests(unittest.TestCase):
    def test_numeric_enums_with_default_and_presence(self):
        fixtures = [
            ({}, "Cause", "ABSENT", None), ({"Cause": None}, "Cause", "EXPLICIT_NULL", None),
            ({"Cause": 1}, "Cause", "EXPLICIT_DEFAULT", "UNKNOWN_CAUSE"),
            ({"Cause": 9}, "Cause", "DECODED", "MAINTENANCE"),
            ({"Cause": False}, "Cause", "INVALID_TYPE", None),
            ({"Cause": 999}, "Cause", "UNKNOWN_CODE", None),
            ({"Effect": 9}, "Effect", "DECODED", "STOP_MOVED"),
            ({"SeverityLevel": 4}, "SeverityLevel", "DECODED", "SEVERE"),
            ({"ScheduleRelationship": 0}, "ScheduleRelationship", "EXPLICIT_DEFAULT", "SCHEDULED"),
            ({"ScheduleRelationship": 8}, "ScheduleRelationship", "DECODED", "NEW"),
        ]
        for obj, key, status, symbol in fixtures:
            with self.subTest(status=status, key=key):
                result = enum(obj, key, [], ())
                self.assertEqual((result["status"], result["symbol"], result["present"]), (status, symbol, key in obj))
                self.assertEqual("raw" in result, key in obj)
        self.assertEqual(record({})["structured_metadata"]["Effect"]["specification_default"]["code"], 8)

    def test_selector_alternatives_and_occurrence_positions(self):
        selectors = [
            {"AgencyId": "AC"}, {"AgencyId": "AC", "RouteId": "AC:9"},
            {"AgencyId": "AC", "StopId": "50595"}, {"AgencyId": "AC", "RouteId": "AC:9", "StopId": "50595"},
            {"AgencyId": "AC", "StopId": "50595", "Trip": {"TripId": "AC:15", "ScheduleRelationship": 0,
                                                        "StartDate": "20261207", "StartTime": "25:31:00"}},
        ]
        selectors = [selectors[-1], *selectors, selectors[-1]]
        body = {"InformedEntity": selectors}
        key, plans = prepare(body)
        groups = normalize(body, key, plans)["selectors"]["groups"]
        self.assertEqual([groups[i]["raw"] for i in plans["InformedEntity"][2]], selectors)
        trip = next(g for g in groups if "trip" in g)
        self.assertEqual(trip["multiplicity"], 3)
        self.assertEqual(trip["trip"]["fields"]["StartTime"]["raw"], "25:31:00")
        self.assertEqual(trip["trip"]["schedule_relationship"]["symbol"], "SCHEDULED")
        self.assertEqual(len(groups), 5)

    def test_selector_malformed_empty_and_extensions(self):
        a = {"InformedEntity": [{"AgencyId": "AC", "RouteId": "", "StopId": 9, "Trip": [],
                                 "Unsupported": ["a", "b"]}], "ProviderExtension": {"Z": True}}
        processed = record(a)
        self.assertEqual(processed["status"], "UNSUPPORTED_STRUCTURE")
        self.assertEqual(processed["selectors"]["groups"][0]["raw"], a["InformedEntity"][0])
        self.assertEqual(processed["unknown_fields"], {"ProviderExtension": {"Z": True}})
        codes = {x["code"] for x in processed["quality"]}
        self.assertTrue({"EMPTY_IDENTIFIER", "INVALID_IDENTIFIER_TYPE", "MALFORMED_TRIP", "UNKNOWN_FIELD"} <= codes)
        self.assertNotEqual(record({"InformedEntity": []})["content_id"], record({})["content_id"])
        self.assertNotEqual(record({"InformedEntity": None})["content_id"], record({"InformedEntity": []})["content_id"])

    def test_communication_periods_and_raw_temporal_spans(self):
        original = [{"Start": 0, "End": 900}, {"Start": 901}, {"End": 300},
                    {}, {"Start": 10, "End": 10}, {"Start": "1"}, {"Start": 901}]
        wording = "Weekdays 8:00 a.m. until further notice."
        result = record({"ActivePeriod": original, "DescriptionText": translated(("en", wording))})
        facts = result["communication_periods"]
        self.assertEqual((facts["occurrences"], len(facts["groups"])), (7, 6))
        first, start_only, end_only, open_both, equal, bad = facts["groups"]
        self.assertEqual(first["start"]["utc"], "1970-01-01T00:00:00+00:00")
        self.assertEqual(first["evidence_source"], "provider_communication_period")
        self.assertEqual(start_only["end"], {"present": False, "type": "OPEN", "utc": None})
        self.assertEqual((end_only["start"]["type"], open_both["end"]["type"]), ("OPEN", "OPEN"))
        self.assertEqual((equal["status"], bad["status"]), ("INVALID", "INVALID"))
        self.assertEqual(start_only["multiplicity"], 2)
        candidates = result["translated_evidence"]["temporal_candidates"]
        self.assertTrue({"recurrence", "clock_time", "open_ended"} <= {row["type"] for row in candidates})
        self.assertTrue(all(wording[slice(*x["span"])] == x["text"] for x in candidates))

    def test_translated_raw_and_model_boundaries(self):
        raw = "  Affected route 27\r\nNovember 20\r\n10 月 20 日 "
        data = {"HeaderText": translated(("en", raw), ("es", raw)), "DescriptionText": translated(("en", "")),
                "TtsHeaderText": translated(("en", "spoken")), "Cause": 9,
                "Url": translated(("en", "https://example.org/hidden"))}
        result = record(data)
        evidence = result["translated_evidence"]["fields"]
        self.assertEqual(evidence["HeaderText"]["raw"], data["HeaderText"])
        self.assertEqual(evidence["HeaderText"]["translations"][1]["duplicate_of"], 0)
        view = model_view(result["text_sections"])
        self.assertEqual(view, {"header": ["Affected route 27\nNovember 20\n10 月 20 日"], "description": []})
        self.assertTrue(result["usability"]["text_only"])
        self.assertNotEqual(result["fingerprints"]["text"], result["fingerprints"]["text_with_tts"])
        self.assertEqual(model_view(result["text_sections"], with_tts=True)["tts_header"], ["spoken"])
        codes = {row["code"] for row in result["quality"]}
        self.assertTrue({"DUPLICATE_TRANSLATION_TEXT", "POTENTIALLY_EMBEDDED_MULTILINGUAL", "EMPTY_DESCRIPTION"} <= codes)

    def test_ordering_multiplicity_and_meaningful_change(self):
        a, b = {"AgencyId": "AC", "RouteId": "A"}, {"AgencyId": "AC", "RouteId": "B"}
        one = {"InformedEntity": [a, b], "ActivePeriod": [{"Start": 10}, {"End": 30}]}
        order = {key: value[::-1] for key, value in one.items()}
        self.assertNotEqual(alert_hashes("s", "p", one)["body"], alert_hashes("s", "p", order)["body"])
        self.assertEqual(record(one)["content_id"], record(order)["content_id"])
        label, _, hints = classify_pair(one, order)
        self.assertEqual(label, "ORDERING_ONLY")
        self.assertNotIn("review_grounding_and_scope", hints)
        self.assertNotIn("review_structured_time", hints)
        dup = {**one, "InformedEntity": [a, a, b]}
        self.assertEqual(classify_pair(one, dup)[0], "DUPLICATE_MULTIPLICITY_ONLY")
        self.assertNotEqual(record(one)["content_id"], record(dup)["content_id"])
        self.assertEqual(classify_pair(one, {**one, "InformedEntity": [b]})[0], "SELECTOR_MEMBERSHIP")
        self.assertEqual(classify_pair(one, {**one, "ActivePeriod": [{"Start": 11}, {"End": 30}]})[0], "STRUCTURED_TIME")
        self.assertEqual(classify_pair(one, {**one, "Effect": 9})[0], "STRUCTURED_ENUM")
        self.assertEqual(classify_pair(one, {**one, "Url": translated(("en", "https://example.org/"))})[0], "EVIDENCE")

    def test_unfamiliar_arrays_and_translation_order_remain_significant(self):
        structure = {"InformedEntity": [{"AgencyId": "AC", "Other": [1, 2]}, {"AgencyId": "SC"}]}
        moved = {"InformedEntity": structure["InformedEntity"][::-1]}
        self.assertEqual(classify_pair(structure, moved)[0], "UNKNOWN_OR_UNSUPPORTED")
        a = {"HeaderText": translated(("en", "first"), ("vi", "second"))}
        b = {"HeaderText": translated(("vi", "second"), ("en", "first"))}
        self.assertEqual(classify_pair(a, b)[0], "TEXT")
        b["HeaderText"]["Translation"][0]["Extension"] = [1, 2]
        self.assertIn("UNKNOWN_OR_UNSUPPORTED", classify_pair(a, b)[1])
        self.assertEqual(classify_pair({"New": [1, 2]}, {"New": [2, 1]})[0], "UNKNOWN_OR_UNSUPPORTED")


class ArchiveAndBuildTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(dir=ROOT)))
        self.source = self.folder / "source.sqlite3"

    def observation(self, stamp, evidence, *, mode=0):
        dest = self.folder / "source.json"
        dest.write_text(json.dumps({"Header": {"GtfsRealtimeVersion": "1.0", "Incrementality": mode, "Timestamp": stamp},
                                    "Entity": [{"Id": "fixture ", "Alert": evidence}]}), encoding="utf-8")
        with Archive(self.source) as archive:
            return archive.historical(dest)[0]

    def test_selected_quarantine_and_archive_checksum(self):
        a = self.observation(1795803115, {"HeaderText": translated(("en", "route"))})
        bad = self.observation(1795803116, {}, mode=1)
        old = self.observation(1795803114, {})
        selected = read_inputs(self.source, [a["id"], bad["id"]])
        self.assertEqual(selected.archive_observation_count, 3)
        self.assertEqual([row["id"] for stream in selected.snapshots for row, _ in stream], [a["id"]])
        self.assertIn("UNSUPPORTED_DIFFERENTIAL", {row["processing_eligibility"] for row in selected.observations})
        self.assertNotIn(old["id"], {row["id"] for row in selected.observations})
        with Archive(self.source, read_only=True) as archive:
            self.assertEqual(archive.verify()["payloads"], 3)
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                archive.db.execute("DELETE FROM payload")
        with Archive(self.source) as archive:
            archive.db.execute("UPDATE payload SET body=zeroblob(bytes) WHERE sha=?", (a["payload_sha"],))
        with self.assertRaisesRegex(ArchiveError, "MISSING_OR_CORRUPT"):
            read_inputs(self.source, [a["id"]])

    def test_full_incremental_and_atomic_failure(self):
        body = {"HeaderText": translated(("en", "Actual notice")), "Cause": 9, "Effect": 1,
                "InformedEntity": [{"StopId": "hidden"}, {"AgencyId": "AC"}]}
        a = self.observation(1795803115, body)
        b = self.observation(1795803116, {**body, "InformedEntity": body["InformedEntity"][::-1]})
        original = sha(self.source.read_bytes())
        baseline, payload, _, _ = _corpus(self.source, BASELINE, [a["id"]])
        target = publish(self.folder / "out", baseline, payload)
        _, tables = load(target)
        reuse = {name: {row[key]: row for row in tables[name]}
                 for name, key in (("versions", "structural_version"), ("records", "content_id"))}
        fresh, fresh_data, _, _ = _corpus(self.source, BASELINE, [a["id"], b["id"]])
        mixed, mixed_data, work, _ = _corpus(self.source, BASELINE, [b["id"], a["id"]], reuse)
        self.assertEqual((fresh, fresh_data), (mixed, mixed_data))
        self.assertEqual(work["reused_normalized_records"], 1)
        self.assertEqual(work["new_normalized_records"], 0)
        with patch("transitkg.realtime.preprocessing.storage.os.rename", side_effect=OSError):
            with self.assertRaises(OSError):
                publish(self.folder / "out", mixed, mixed_data)
        self.assertEqual(list((self.folder / "out").iterdir()), [target])
        new_path = publish(self.folder / "out", fresh, fresh_data)
        self.assertEqual(publish(self.folder / "out", fresh, fresh_data), new_path)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["export", str(new_path)]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"header": ["Actual notice"], "description": []})
        self.assertEqual(sha(self.source.read_bytes()), original)

    def test_constraint_and_token_indexes_are_counted_separately(self):
        expected = json.loads((ROOT / "schema/static_graph_schema.json").read_bytes())
        label, field = expected["indexes"][0]
        row = {"name": f"ix_{label}_{field}", "type": "RANGE", "entityType": "NODE",
               "labelsOrTypes": [label], "properties": [field], "owningConstraint": None}
        counts = index_counts([row, {**row, "name": "uq_Node", "owningConstraint": "uq_Node"},
                               {**row, "type": "LOOKUP"}, {**row, "name": "unmanaged"}], expected)
        self.assertEqual(counts, {"total": 4, "constraint_backed": 1, "explicit_lookup": 1, "token_lookup": 1, "other": 1})


@unittest.skipUnless(DEFAULT_ARCHIVE.is_file(), "Local Phase 9 archive is required for live fixture regression")
class ArchivedAlertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pin = json.loads(BASELINE.read_bytes())["observations"]
        cls.inputs = read_inputs(DEFAULT_ARCHIVE, [obs["id"] for obs in pin], {obs["id"]: obs for obs in pin})
        cls.tables, cls.stats, _ = prepare_corpus(cls.inputs)
        cls.hist, cls.live = cls.inputs.snapshots

    def test_pinned_counts_revisions_and_reissues(self):
        self.assertEqual(self.stats["workload"]["live"], {
            "every_occurrence": 360, "initial_new_reappeared_or_structurally_modified": 133,
            "initial_new_reappeared_or_normalized_modified": 120})
        self.assertEqual(self.stats["streams"]["live"]["structural_version"], 127)
        self.assertEqual(self.stats["streams"]["combined"]["occurrences"], 580)
        self.assertEqual(self.stats["cross_stream_overlap"]["identity"], 115)
        hist = self.tables["comparisons"][1]
        self.assertEqual(hist["counts"]["MODIFIED"], 8)
        self.assertEqual(hist["counts"]["NEWLY_OBSERVED"], 46)
        self.assertEqual(hist["counts"]["MISSING_FROM_LATER_SNAPSHOT"], 28)
        for result in self.tables["comparisons"][-2:]:
            for item in (event for event in result["ledger"] if event["classification"] == "MODIFIED"):
                self.assertEqual(item["normalized_classification"], "ORDERING_ONLY")
                self.assertNotEqual(item["previous_hashes"], item["current_hashes"])
                self.assertEqual(item["previous_normalized_version"], item["current_normalized_version"])
        for cmp in self.tables["comparisons"]:
            self.assertFalse(any("review_grounding_and_scope" in row["processing_hints"]
                                 or "review_structured_time" in row["processing_hints"]
                                 for row in cmp["ledger"] if row["normalized_classification"] == "ORDERING_ONLY"))
        old, new = (alerts for _, alerts in self.hist)
        self.assertEqual(canonical(old["SC_RTA:15929907"]), canonical(new["SC_RTA:15931405"]))
        candidates = hist["possible_reissues"]["candidates"]
        self.assertEqual(len(candidates), 4)
        self.assertTrue(any(edge["reason"] == "possible_reissue" for g in self.tables["leakage_groups"] for edge in g["evidence_edges"]))

    def test_real_scope_text_and_period_cases(self):
        old, new = (alerts for _, alerts in self.hist)
        ac = [("AC_San Pablo Ave. at West Grand Ave. Stop Closed", "55660", "until further notice"),
              ("AC_ San Pablo Ave. at 32nd St.", "50632", "April 5, 2027"),
              ("AC_13th St. at Dunn Ave. Stop Move", "53368", "10 月 20 日")]
        for key, stop, phrase in ac:
            item = record(old[key])
            self.assertEqual(item["selectors"]["groups"][0]["raw"]["StopId"], stop)
            self.assertIn(phrase, item["text_sections"]["description"][0])
            self.assertEqual(item["communication_periods"]["mode"], "ABSENT")
        self.assertIn("November 20", record(old[ac[-1][0]])["text_sections"]["description"][0])
        mission = record(new["AC_Mission Blvd. Stop Closures"])
        self.assertCountEqual([(g["raw"]["RouteId"], g["raw"]["StopId"]) for g in mission["selectors"]["groups"]],
                              [("AC:801", "50595"), ("AC:9", "50595")])
        for key, occurrences, distinct in (("SF_16976", 303, 301), ("SF_16815", 152, 152), ("SF_16943", 3, 2)):
            scope = record(new[key])["selectors"]
            self.assertEqual((scope["occurrences"], len(scope["groups"])), (occurrences, distinct))
        platform = record(new["CT_850e9a71-1096-461f-9b0f-20d71eda224d"])
        self.assertEqual(platform["text_sections"]["description"], [])
        self.assertIn("Platform 5", platform["text_sections"]["header"][0])
        self.assertEqual(platform["selectors"]["groups"][0]["trip"]["fields"]["TripId"]["raw"], "CT:143")
        self.assertEqual(record(new["SC_RTA:15934210"])["communication_periods"]["occurrences"], 14)
        for key, category in (("AC_Fruitvale Ave. at MacArthur Blvd. Closed", "recurrence"), ("AC_Grand St. Stops Closures (alameda)", "recurrence"),
                              ("AC_Telegraph Ave. at Haste St. Stop Closed", "date_text"), ("AC_Otis Dr. Stops Closed", "open_ended"),
                              ("AC_Paseo Grande at Paseo Largavista Stop Closed ", "permanence")):
            self.assertIn(category, {x["type"] for x in record(new[key])["translated_evidence"]["temporal_candidates"]})
        alternative = record(new["SC_RTA:15371678"])
        self.assertIn("63919", alternative["text_sections"]["description"][0])
        self.assertNotIn("63919", canonical(alternative["selectors"]))
        previous, current = (record(a["SC_RTA:15489961"]) for a in (old, new))
        self.assertIn("60601", canonical(previous["selectors"]))
        self.assertNotIn("60601", canonical(current["selectors"]))
        self.assertIn("60601", current["text_sections"]["description"][0])
        self.assertEqual(previous["fingerprints"]["text"], current["fingerprints"]["text"])
