"""Phase 9 regression tests. All HTTP and scheduling behavior is controlled offline."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from transitkg._workspace import ROOT
from transitkg.realtime.archive import Archive, ArchiveError
from transitkg.realtime.changes import field_diff
from transitkg.realtime.collector import write_report
from transitkg.realtime.feed import PUBLIC_URL, FeedError, alert_hashes, sha, validate
from transitkg.realtime.http511 import KEY_NAME, CredentialError, Response, Transport, load_key, retry_delay
from transitkg.realtime.polling import Settings, collect, quota_session, reserve
from transitkg.realtime.research import corpus_statistics, structure, timeline, workload


NOW = 1796667545
TEST_KEY = 'mock-key+not-real'


def payload(stamp=NOW, alerts=None, mode=0, **header):
    if alerts is None:
        alerts = {"example ": {"HeaderText": {"Translation": [{"Text": "Example"}]}}}
    return json.dumps({"Header": {"GtfsRealtimeVersion": "1.0", "Incrementality": mode,
                                  "Timestamp": stamp, **header},
                       "Entity": [{"Id": name, "Alert": body} for name, body in alerts.items()]}).encode()


def received(body):
    return Response("RECEIVED", 200, body, len(body), "application/json", "identity")


class Clock:
    def __init__(self):
        self.elapsed = 0

    def wall(self):
        return NOW + self.elapsed

    def monotonic(self):
        return self.elapsed

    def sleep(self, delay):
        self.elapsed += delay


class ArchiveFixture(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.temp = Path(folder)
        self.clock = Clock()
        self.path = self.temp / "archive.sqlite3"
        self.archive = self.enterContext(Archive(self.path, self.clock.wall))

    def hist(self, data, name="fixture.json", day=None):
        path = self.temp / name
        path.write_bytes(data)
        return self.archive.historical(path, day)

    def poll(self, sequence, **settings):
        transport = Mock()
        transport.request.side_effect = sequence
        return collect(self.archive, transport, TEST_KEY, Settings(**settings), self.temp / "rate",
                       monotonic=self.clock.monotonic, wall=self.clock.wall, sleep=self.clock.sleep)


class ArchiveAndPollingTests(ArchiveFixture):
    def test_archive_bytes_provenance_and_reopen(self):
        data = b'\xef\xbb\xbf' + payload() + b'\r\n'
        item, created = self.hist(data, day="2026-12-07")
        self.assertTrue(created)
        self.assertIsNone(item["acquisition"]["captured_at"])
        self.assertEqual(item["acquisition"]["declared_download_date"], "2026-12-07")
        self.assertEqual(item["feed_timestamp_raw"], NOW)
        now = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
        self.assertEqual(item["feed_generated_at"], now)
        second, created = self.hist(data, "renamed.json", "2026-12-07")
        self.assertFalse(created)
        self.assertEqual(item, second)
        self.hist(data, day="2026-12-08")
        with Archive(self.path, create=False) as reopened:
            self.assertEqual(reopened.verify()["payloads"], 1)
            self.assertEqual(reopened.verify()["observations"], 2)
            self.assertEqual(reopened.payload(sha(data)), data)

    def test_quarantine_keeps_bad_bytes_and_metadata(self):
        for raw, reason in ((payload(mode=1), "UNSUPPORTED_DIFFERENTIAL"), (payload(mode=9), "UNSUPPORTED_INCREMENTALITY"),
                            (b'{', "INVALID_JSON"), (b'{"Header":{},"Header":{}}', "DUPLICATE_JSON_KEY")):
            with self.subTest(reason=reason):
                obs, _ = self.hist(raw)
                self.assertEqual(obs["status"], reason)
                self.assertEqual(self.archive.payload(obs["payload_sha"]), raw)
        self.assertFalse(self.archive.history("historical")[0])

    def test_interrupted_publication_and_retry(self):
        with patch.object(self.archive, "_publish_payload", side_effect=OSError):
            with self.assertRaises(OSError):
                self.hist(payload())
        self.archive.db.execute("CREATE TRIGGER interrupt BEFORE INSERT ON observation BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.hist(payload())
        self.assertEqual(self.archive.verify()["payloads"], 0)
        self.archive.db.execute("DROP TRIGGER interrupt")
        self.assertTrue(self.hist(payload())[1])

    def test_corrupt_or_missing_payload_is_detected(self):
        data = payload()
        self.hist(data)
        self.archive.db.execute("UPDATE payload SET body=?", (data[:-1] + b' ',))
        with self.assertRaisesRegex(ArchiveError, "MISSING_OR_CORRUPT"):
            self.archive.verify()
        with self.assertRaises(ArchiveError):
            self.hist(data)
        self.archive.db.execute("PRAGMA foreign_keys=OFF")
        self.archive.db.execute("DELETE FROM payload")
        with self.assertRaisesRegex(ArchiveError, "ARCHIVE_INTEGRITY"):
            self.archive.verify()

    def test_historical_order_compatibility_and_timestamp_conflict(self):
        late, _ = self.hist(payload(NOW + 2))
        first, _ = self.hist(payload(NOW))
        self.assertTrue(first["acquisition"]["arrived_out_of_feed_order"])
        self.assertEqual(self.archive.compare_pair(first["id"], late["id"])["counts"]["UNCHANGED"], 1)
        incompatible, _ = self.hist(payload(NOW + 1, FeedVersion="test"))
        with self.assertRaises(ArchiveError):
            self.archive.compare_pair(first["id"], incompatible["id"])
        self.hist(payload(NOW + 2, {"conflicting": {}}))
        groups, excluded = self.archive.history("historical")
        self.assertEqual(sum(map(len, groups)), 2)
        self.assertEqual(len(excluded), 2)

    def test_history_after_unsupported_empty_and_reappearance(self):
        items = [self.hist(raw)[0] for raw in (payload(), payload(NOW + 1, {}, mode=1),
                  payload(NOW + 2, {}), payload(NOW + 3))]
        rows = self.archive.history("historical")[0][0]
        comparisons = list(self.archive.comparisons(rows))
        self.assertEqual(comparisons[1]["counts"]["MISSING_FROM_LATER_SNAPSHOT"], 1)
        self.assertEqual(comparisons[2]["counts"]["REAPPEARED"], 1)
        history = timeline(self.archive, "historical")["histories"][0]["alerts"]["example "]
        self.assertEqual(history["first_observation"], items[0]["id"])
        self.assertEqual(history["latest_observation"], items[3]["id"])
        self.assertEqual(history["first_absence_after_presence"], items[2]["id"])
        self.assertEqual(history["observations"], 2)
        self.assertEqual(len(history["versions"]), 1)

    def test_live_retry_failure_does_not_advance_baseline(self):
        result = self.poll([received(payload()), Response("SERVER_ERROR", 503, transient=True),
                            received(payload(NOW + 60))], interval=60, max_requests=3, max_duration_seconds=100)
        self.assertEqual((result["scheduled_requests"], result["network_attempts"], result["accepted_observations"]), (2, 3, 2))
        self.assertEqual(self.clock.elapsed, 62)
        self.assertEqual(corpus_statistics(self.archive, "live")["successive_change_counts"]["UNCHANGED"], 1)

    def test_order_stale_future_and_count_policy(self):
        events = [payload(NOW, {str(i): {} for i in range(20)}), payload(NOW, {"different": {}}),
                  payload(NOW - 1), payload(NOW - 600), payload(NOW + 1000), payload(NOW + 299, {})]
        result = self.poll(list(map(received, events)), interval=60, max_requests=6, max_duration_seconds=340)
        self.assertEqual([row["outcome"] for row in result["outcomes"]], ["ACCEPTED", "CONFLICTING_TIMESTAMP",
                         "OUT_OF_ORDER", "STALE_FEED", "FUTURE_FEED_TIMESTAMP", "QUESTIONABLE_COUNT_DECREASE"])
        self.assertEqual(self.archive.verify()["payloads"], 6)

    def test_live_repeated_body_has_separate_receipts(self):
        raw = payload()
        result = self.poll([received(raw), received(raw)], interval=60, max_requests=2, max_duration_seconds=100)
        self.assertEqual([item["outcome"] for item in result["outcomes"]], ["ACCEPTED", "REPEATED"])
        observations = self.archive.observations("live")
        self.assertEqual(len({x["id"] for x in observations}), 2)
        self.assertEqual(len({x["payload_sha"] for x in observations}), 1)
        self.assertTrue(all(x["request_id"] and x["acquisition"]["response_received_at"] for x in observations))
        urls = {row[0] for row in self.archive.db.execute("SELECT url FROM request")}
        self.assertEqual(urls, {PUBLIC_URL})

    def test_formatting_change_and_default_cadence_survive_restart(self):
        raw = payload()
        self.poll([received(raw)])
        formatted = json.dumps(json.loads(raw), ensure_ascii=False, indent=2, sort_keys=True).encode()
        result = self.poll([received(formatted)], max_duration_seconds=400)
        self.assertEqual(self.clock.elapsed, 300)
        self.assertEqual(result["outcomes"][0]["outcome"], "REPEATED")
        self.assertEqual(self.archive.verify()["payloads"], 2)

    def test_interrupted_comparison_and_report_keep_prior_evidence(self):
        for stamp in (NOW, NOW + 1):
            self.hist(payload(stamp))
        rows = self.archive.history("historical")[0][0]
        before = list(self.archive.comparisons(rows))
        with patch.object(self.archive, "checked_feed", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                list(self.archive.comparisons(rows))
        self.assertEqual(list(self.archive.comparisons(rows)), before)
        # The Windows sandbox temp redirector does not support atomic replace.
        report_dir = Path(self.enterContext(TemporaryDirectory(dir=ROOT)))
        output = report_dir / "report.json"
        write_report(output, {"original": True})
        with patch("transitkg.realtime.collector.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                write_report(output, {"original": False})
        self.assertTrue(json.loads(output.read_bytes())["original"])
        self.assertEqual(list(report_dir.glob(".phase9-*.tmp")), [])

    def test_polling_duration_defaults_and_cancellation(self):
        self.assertEqual(Settings().interval, 300)
        with self.assertRaises(ValueError):
            Settings(interval=59)
        with self.assertRaises(ValueError):
            Settings(max_requests=0)
        with self.assertRaises(ValueError):
            Settings(response_timeout=float("nan"))
        result = self.poll([received(payload())], max_requests=5)
        self.assertEqual((result["status"], result["network_attempts"]), ("DURATION_LIMIT", 1))
        self.clock.sleep(300)
        result = self.poll([KeyboardInterrupt()], max_requests=2)
        self.assertEqual(result["status"], "CANCELLED")
        self.assertEqual(corpus_statistics(self.archive, "live")["interrupted_or_unconfirmed_attempts"], 1)

    def test_live_empty_and_cross_context_isolation(self):
        historical, _ = self.hist(payload(NOW + 1000))
        result = self.poll([received(payload()), received(payload(NOW + 60, {}))], interval=60,
                           max_requests=2, max_duration_seconds=90)
        self.assertEqual(result["outcomes"][1]["outcome"], "ACCEPTED_EMPTY")
        first = result["outcomes"][0]["observation_id"]
        second = result["outcomes"][1]["observation_id"]
        self.assertEqual(self.archive.compare_pair(first, second)["counts"]["MISSING_FROM_LATER_SNAPSHOT"], 1)
        with self.assertRaises(ArchiveError):
            self.archive.compare_pair(historical["id"], second)

    def test_restart_recovers_incomplete_attempt(self):
        run_id = self.archive.start_run(Settings())
        self.archive.start_request('interrupted', run_id, 1, 0, NOW)
        self.assertEqual(self.poll([received(payload())])["accepted_observations"], 1)
        state = self.archive.db.execute("SELECT status FROM run WHERE id=?", (run_id,)).fetchone()[0]
        self.assertEqual(state, "INTERRUPTED")

    def test_concurrent_lock_and_persistent_quota(self):
        directory = self.temp / "rate"
        with quota_session(directory) as quota:
            with self.assertRaisesRegex(ArchiveError, "COLLECTOR_ALREADY_RUNNING"):
                with quota_session(directory):
                    pass
            for i in range(60):
                self.assertEqual(reserve(quota, str(i), NOW, scheduled=False), 0)
        with quota_session(directory) as quota:
            self.assertEqual(reserve(quota, "denied", NOW + 3599, scheduled=True), 1)
            self.assertEqual(reserve(quota, "allowed", NOW + 3600, scheduled=True), 0)

    def test_retry_after_and_storage_budget_stop(self):
        response = Response("RATE_LIMITED", 429, retry_after=90, transient=True)
        result = self.poll([response], max_requests=3, max_duration_seconds=30)
        self.assertEqual(result["network_attempts"], 1)
        result = self.poll([], max_duration_seconds=60)
        self.assertEqual(result["status"], "QUOTA_OR_COOLDOWN_LIMIT")
        self.clock.sleep(300)
        result = self.poll([received(payload())], storage_budget=2)
        self.assertEqual(result["status"], "STORAGE_BUDGET")
        self.assertEqual(self.archive.verify()["payloads"], 0)

    def test_failed_response_restart_and_malformed_payload(self):
        result = self.poll([Response("AUTHENTICATION_REJECTED", 401)], max_requests=3)
        self.assertEqual(result["network_attempts"], 1)
        self.clock.sleep(300)
        self.assertEqual(self.poll([received(b'{')])["outcomes"][0]["outcome"], "INVALID_JSON")
        self.clock.sleep(300)
        self.assertEqual(self.poll([received(payload(int(self.clock.wall())))])["accepted_observations"], 1)


class FeedAndHTTPTests(unittest.TestCase):
    def test_envelope_failure_cases(self):
        for data, code in ((b'[]', "INVALID_HEADER"), (b'{"Header":{}}', "UNSUPPORTED_FEED_VERSION"),
                           (payload(mode=False), "UNSUPPORTED_INCREMENTALITY"), (payload(stamp=-1), "INVALID_FEED_TIMESTAMP"),
                           (payload().replace(b'"Timestamp": 1796667545', b'"other": 1796667545'), "INVALID_FEED_TIMESTAMP"),
                           (payload().replace(b'"Entity"', b'"other"'), "INVALID_ENTITY_COLLECTION"),
                           (payload().replace(b'"Alert"', b'"TripUpdate"'), "UNEXPECTED_ENTITY_TYPE"),
                           (payload().replace(b'"example "', b'""'), "INVALID_ALERT_ID"),
                           (payload().replace(b'{"Id"', b'{"Id":"example ","Alert":{}},{"Id"', 1), "DUPLICATE_ALERT_ID"),
                           (payload().replace(b'"HeaderText"', b'"HeaderText": null,"HeaderText"'), "DUPLICATE_JSON_KEY")):
            with self.subTest(code=code):
                with self.assertRaisesRegex(FeedError, code):
                    validate(data)

    def test_versioned_hashes_and_field_differences(self):
        raw = payload(alerts={"id ": {"Other": [1.1, True, "1.1"], "Optional": None}})
        body = validate(raw).alerts["id "]
        same = validate(b' \n' + raw.replace(b'1.1,', b'1.100,') + b' \n').alerts["id "]
        self.assertEqual(alert_hashes("source", "id ", body), alert_hashes("source", "id ", same))
        self.assertNotEqual(alert_hashes("source", "id ", body)["version"], alert_hashes("source", "id", body)["version"])
        change = list(field_diff({"o": None, "k": [1, 2]}, {"z": "", "k": [2, 1]}))
        self.assertEqual([r["path"] for r in change], [["k", 0], ["k", 1], ["o"], ["z"]])
        self.assertIn("old", change[2])
        self.assertFalse(change[2]["new_present"])
        self.assertNotIn("old", change[3])
        a = validate(raw.replace(b'1.1,', b'1.10000000000000000001,')).alerts["id "]
        self.assertNotEqual(alert_hashes("source", "id ", a)["body"], alert_hashes("source", "id ", body)["body"])

    def test_credentials_and_missing_configuration(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(CredentialError, "MISSING_CREDENTIAL"):
                    load_key(path)
                path.write_text(f'# ignored\nexport {KEY_NAME}="{TEST_KEY}" # comment\n', encoding="utf-8")
                self.assertEqual(load_key(path), TEST_KEY)
                path.write_text(f"{KEY_NAME}=space forbidden", encoding="utf-8")
                with self.assertRaisesRegex(CredentialError, "INVALID_CREDENTIAL_SETTING"):
                    load_key(path)
            with patch.dict(os.environ, {KEY_NAME: TEST_KEY}):
                self.assertEqual(load_key(path), TEST_KEY)

    def request(self, status=200, body=b'{}', headers=None, *, max_bytes=128, failure=None):
        headers = headers or {"Content-Type": "application/json"}
        response = Mock(status=status, length=int(headers["Content-Length"]) if "Content-Length" in headers else None,
                        chunked=False)
        response.getheader.side_effect = headers.get
        response.getheaders.return_value = list(headers.items())
        response.read1.side_effect = [body, b'']
        connection = MagicMock()
        connection.connect.side_effect = failure
        connection.getresponse.return_value.__enter__.return_value = response
        with patch("transitkg.realtime.http511.http.client.HTTPSConnection", return_value=connection) as factory:
            result = Transport(monotonic=lambda: 0, wall=lambda: NOW).request(TEST_KEY, Settings(max_response_bytes=max_bytes), 40)
        return result, connection, factory

    def test_fixed_host_request_and_redirection(self):
        result, connection, factory = self.request(302, headers={"Location": "https://unrelated.example/"})
        self.assertEqual(result.outcome, "REDIRECT_REJECTED")
        self.assertEqual(factory.call_args.args, ("api.511.org",))
        self.assertTrue(factory.call_args.kwargs["context"].check_hostname)
        method, path = connection.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertEqual(path, "/transit/servicealerts?api_key=mock-key%2Bnot-real&agency=RG&format=json")
        self.assertEqual(connection.request.call_count, 1)

    def test_http_auth_rate_server_timeout_and_body_limits(self):
        for status, outcome in ((401, "AUTHENTICATION_REJECTED"), (403, "AUTHENTICATION_REJECTED"),
                                (429, "RATE_LIMITED"), (503, "SERVER_ERROR")):
            result, *_ = self.request(status, headers={"Retry-After": "125"})
            self.assertEqual(result.outcome, outcome)
            self.assertEqual(result.retry_after, 125 if status >= 429 else None)
        self.assertEqual(self.request(failure=socket.timeout(TEST_KEY))[0].outcome, "TIMEOUT")
        self.assertEqual(self.request(failure=socket.gaierror(TEST_KEY))[0].outcome, "DNS_FAILURE")
        self.assertEqual(self.request(headers={"Content-Length": "10000"})[0].outcome, "OVERSIZED_RESPONSE")
        self.assertEqual(self.request(headers={"Content-Length": "3"})[0].outcome, "INCOMPLETE_RESPONSE")
        self.assertEqual(self.request(body=b'x' * 130)[0].outcome, "OVERSIZED_RESPONSE")
        self.assertEqual(self.request(headers={"Content-Type": "text/html"})[0].outcome, "UNEXPECTED_MEDIA_TYPE")
        self.assertEqual(self.request(headers={"Content-Encoding": "gzip"})[0].outcome, "UNSUPPORTED_CONTENT_ENCODING")
        self.assertEqual(retry_delay("Mon, 07 Dec 2026 18:20:00 GMT", NOW), 55)

    def test_credentials_cannot_enter_response_receipts(self):
        for body in (TEST_KEY.encode(), b'mock-key%2Bnot-real', b'"mock-key\\u002bnot-real"'):
            result, *_ = self.request(body=body)
            self.assertEqual(result.outcome, "CREDENTIAL_ECHO_REJECTED")
            self.assertIsNone(result.body)
            self.assertNotIn(TEST_KEY, repr(result))


class RealHistoricalTests(ArchiveFixture):
    def test_complete_fixtures_and_scope_regressions(self):
        paths = ROOT / "service alerts"
        nov, _ = self.archive.historical(paths / "alert_27_11.json", "2026-11-27")
        dec, _ = self.archive.historical(paths / "alert_07_12.json", "2026-12-07")
        self.assertEqual(nov["payload_sha"], "669f14c1814221c4d9ae02adeaf9743f471b20738bedaa010bf5b15ce54d51a4")
        self.assertEqual(dec["payload_sha"], "ff9c604957858e58630ac4ea7abbb08ced525d56d483791bd824232d580bd744")
        result = self.archive.compare_pair(nov["id"], dec["id"])
        self.assertEqual(list(result["counts"].values()), [46, 0, 65, 8, 28])
        a, b = self.archive.checked_feed(nov).alerts, self.archive.checked_feed(dec).alerts
        self.assertEqual(list(workload(a, b, result, nov["source"]).values()), [119, 54, 51, 48])
        self.assertEqual(len(result["possible_reissues"]["candidates"]), 4)
        self.assertEqual([item["previous_id"] for item in result["possible_reissues"]["candidates"] if item["body_equal"]], ["SC_RTA:15929907"])
        self.assertIn("AC_Paseo Grande at Paseo Largavista Stop Closed ", b)
        modified = {m["alert_id"]: m["changed_fields"] for m in result["ledger"] if m["classification"] == "MODIFIED"}
        self.assertEqual(modified, {
            "1193503435": ["ActivePeriod"], "MC_A:04971a37-2099-419f-8d03-627cdf525f26:1": ["ActivePeriod"],
            "SC_RTA:15930392": ["ActivePeriod", "DescriptionText"], "SC_RTA:15658030": ["ActivePeriod", "DescriptionText"],
            "SC_RTA:15894026": ["DescriptionText"], "SC_RTA:15489961": ["InformedEntity"],
            "AC_Osgood Rd. at Auto Mall Pkwy. Stop Closed": ["DescriptionText"],
            "AC_Paseo Grande at Paseo Largavista Stop Closed ": ["Cause", "DescriptionText"],
        })
        for stop, alert_id in (("55660", "AC_San Pablo Ave. at West Grand Ave. Stop Closed"),
                               ("50632", "AC_ San Pablo Ave. at 32nd St."), ("53368", "AC_13th St. at Dunn Ave. Stop Move")):
            self.assertEqual(a[alert_id]["InformedEntity"], [{"AgencyId": "AC", "StopId": stop}])
            self.assertNotIn("ActivePeriod", a[alert_id])
        conflict = json.dumps(a["AC_13th St. at Dunn Ave. Stop Move"]["DescriptionText"], ensure_ascii=False)
        for text in ("November 20", "20 de noviembre", "10 月 20 日"):
            self.assertIn(text, conflict)
        mission = b["AC_Mission Blvd. Stop Closures"]["InformedEntity"]
        self.assertEqual([(s["AgencyId"], s["RouteId"], s["StopId"]) for s in mission], [("AC", "AC:801", "50595"), ("AC", "AC:9", "50595")])
        self.assertEqual(len(b["SF_16815"]["InformedEntity"]), 152)
        self.assertEqual(len(b["SF_16976"]["InformedEntity"]), 303)
        self.assertEqual(structure(b)["redundant_selectors"], {"SF_16943": 1, "SF_16976": 2})
        self.assertTrue(structure(b)["empty_identifiers"]["RouteId"])
        platform = b["CT_850e9a71-1096-461f-9b0f-20d71eda224d"]
        self.assertEqual(platform["InformedEntity"][0]["Trip"]["TripId"], "CT:143")
        self.assertEqual(platform["DescriptionText"]["Translation"], [{"Text": "", "Language": "en"}])
        self.assertEqual(len(platform["HeaderText"]["Translation"]), 4)
        self.assertEqual(len(b["SC_RTA:15934210"]["ActivePeriod"]), 14)
        self.assertNotIn("63919", json.dumps(b["SC_RTA:15371678"]["InformedEntity"]))
        self.assertIn("63919", json.dumps(b["SC_RTA:15371678"]["DescriptionText"]))
        self.assertNotIn("60601", json.dumps(b["SC_RTA:15489961"]["InformedEntity"]))
        self.assertIn("60601", json.dumps(b["SC_RTA:15489961"]["DescriptionText"]))
        for key, term in (("AC_Fruitvale Ave. at MacArthur Blvd. Closed", "weekdays"),
                          ("AC_Grand St. Stops Closures (alameda)", "daily"),
                          ("AC_Telegraph Ave. at Haste St. Stop Closed", "December 5, 6, 12"),
                          ("AC_Otis Dr. Stops Closed", "until further notice")):
            self.assertIn(term, json.dumps(b[key]["DescriptionText"]))
        self.assertTrue(any("permanent" in json.dumps(x.get("DescriptionText", {})).lower() for x in b.values()))
