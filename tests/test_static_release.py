from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from neo4j.exceptions import AuthError, ServiceUnavailable
from transitkg._workspace import ROOT
from transitkg.graph.static_grounding import StaticGrounding
from transitkg.validation import static_readiness as gate, static_release as release
from transitkg.validation.static_release import ROLE_GRANTS, validate_effective_grants
from transitkg.validation.alert_static_cases import run_cases
from transitkg.validation.static_projection import verify_fixture_projection
from tests import test_static_graph_import as prior


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release=release.describe_release()

    def test_release_id_ignores_observations_and_changes_on_new_content(self):
        identity=self.release["identity"]
        self.assertEqual(self.release["release_id"],release.release_id(dict(reversed(list(identity.items())))))
        self.assertNotEqual(self.release["release_id"],release.release_id({**identity,"static_fingerprint":"changed"}))

    def test_tampered_normalized_build_contract_schema_and_partition_rejected(self):
        with TemporaryDirectory(dir=ROOT/"reports") as scratch:
            path=Path(scratch)/"release.json"
            release.write_json(path,self.release)
            self.assertEqual(release.load_release(path)["release_id"],self.release["release_id"])
            for key in ("normalized_build_id","graph_ready_build_id","canonical_contract_version","schema_sha256"):
                bad=deepcopy(self.release)
                bad["identity"][key]="different"
                release.write_json(path,bad)
                with self.assertRaisesRegex(release.ReadinessError,"RELEASE_MANIFEST_MISMATCH"):
                    release.load_release(path)
            bad=deepcopy(self.release)
            bad["partition_digests"]["Stop"]="different"
            release.write_json(path,bad)
            with self.assertRaisesRegex(release.ReadinessError,"RELEASE_MANIFEST_MISMATCH"):
                release.load_release(path)

    def test_runtime_requires_published_release_and_verified_reader_receipt(self):
        d=MagicMock()
        with self.assertRaisesRegex(release.ReadinessError,"RELEASE_NOT_PUBLISHED_FOR_RUNTIME"):
            gate.check_driver(d,self.release)
        d.session.assert_not_called()
        published={**self.release,"validation":{"status":"READY"}}
        with self.assertRaisesRegex(release.ReadinessError,"GROUNDING_ACCESS_EVIDENCE_MISSING_OR_INVALID"):
            gate.check_driver(d,published)
        d.session.assert_not_called()

    def driver_fixture(self):
        identity=self.release["identity"]
        d=MagicMock()
        session=d.session.return_value.__enter__.return_value
        tx=session.begin_transaction.return_value.__enter__.return_value
        session.run.return_value.single.return_value={"user":release.READER,"roles":["PUBLIC",release.ROLE]}
        session.run.return_value.data.return_value=[
            dict(zip(("access","action","graph","segment"),entry),role=release.ROLE) for entry in ROLE_GRANTS]
        tx.run.side_effect=[
            MagicMock(**{"single.return_value":{"id":self.release["deployment"]["database_id"],"name":release.DATABASE}}),
            MagicMock(**{"values.return_value":[[identity[k] for k in ("source_snapshot_id","normalized_build_id",
                              "schema_version","canonical_contract_version","static_fingerprint")]]}),
            MagicMock(**{"data.return_value":[{"name":"Neo4j Kernel","versions":["fixture"],"edition":"enterprise"}]}),
        ]
        return d,session,tx

    def test_verified_reader_lightweight_and_wrong_role_rejection(self):
        d,session,tx=self.driver_fixture()
        receipt={"status":"verified","username":release.READER,"release_id":self.release["release_id"],
                 "database_id":self.release["deployment"]["database_id"],"regional_reads_passed":True,
                 "effective_grants_verified":True,"isolated_matching_write_denials":True}
        published={**self.release,"validation":{"status":"READY"}}
        result=gate.check_driver(d,published,receipt=receipt)
        self.assertEqual(result["status"],"READY")
        self.assertNotIn("imported_fingerprint",result)
        self.assertEqual(tx.run.call_count,2)
        session.run.return_value.single.return_value={"user":"neo4j","roles":["admin","PUBLIC"]}
        with self.assertRaisesRegex(release.ReadinessError,"WRONG_RUNTIME_PRINCIPAL"):
            gate.check_driver(d,published,receipt=receipt)

    def test_full_readback_gates_publication_on_actual_partition_digests(self):
        d,_,_=self.driver_fixture()
        content={"imported_fingerprint":self.release["identity"]["static_fingerprint"],
                 "partition_digests":self.release["partition_digests"],"counts":self.release["counts"]}
        schema=release.d.read(release.ROOT/"schema/static_graph_schema.json")
        pre=({"artifacts":{}},{"input_files":[],"artifacts":{}},schema)
        with (patch.object(gate.importer,"preflight",return_value=pre),
              patch.object(gate.verifier,"catalog",return_value=self.release["schema_objects"]),
              patch.object(gate.verifier,"verify_content",return_value=content) as live):
            self.assertEqual(gate.check_driver(d,self.release,audit=True,full=True)["status"],"AUDIT_PASSED")
            live.assert_called_once()
            d,_,_=self.driver_fixture()
            live.return_value={**content,"partition_digests":{}}
            with self.assertRaisesRegex(release.ReadinessError,"LIVE_DIGEST_OR_COUNTS_MISMATCH"):
                gate.check_driver(d,self.release,audit=True,full=True)

    def test_snapshot_and_connection_failures_are_distinguished(self):
        with self.assertRaises(release.ReadinessError) as error:
            gate.check_snapshot([("different",)*5],self.release)
        self.assertEqual(gate.failure("lightweight",error.exception)["status"],"SNAPSHOT_MISMATCH")
        self.assertEqual(gate.failure("lightweight",ServiceUnavailable())["reason"],"NEO4J_UNAVAILABLE")
        self.assertEqual(gate.failure("lightweight",AuthError())["status"],"AUTHORIZATION_FAILURE")

    def test_reader_grant_allowlist_rejects_regional_write_and_unknown_inheritance(self):
        grants=[dict(zip(("access","action","graph","segment"),entry),role=release.ROLE)
                for entry in sorted(ROLE_GRANTS)]
        validate_effective_grants(grants)
        with self.assertRaises(release.ReadinessError):
            validate_effective_grants(grants[:-1])
        for extra in ({"role":release.ROLE,"access":"GRANTED","graph":release.DATABASE,"action":"write","segment":"NODE(*)"},
                      {"role":"another_role","access":"GRANTED","graph":"*","action":"access"}):
            with self.assertRaises(release.ReadinessError):
                validate_effective_grants([*grants,extra])

    def test_three_alerts_and_scheduled_visits_in_verified_parquet(self):
        result=run_cases(self.release)
        self.assertEqual(len(result["alerts"]),3)
        self.assertEqual(result["combined"]["relationships"],15)
        self.assertEqual(result["combined"]["paths"],9)
        self.assertEqual(result["timetable"]["on_service_date"],112)
        self.assertEqual(result["timetable"]["52227"],339)

    def test_exact_lookup_uses_params_and_names_remain_candidates(self):
        session=MagicMock()
        r=session.run.return_value
        r.consume.return_value.counters.contains_updates=False
        r.consume.return_value.counters.contains_system_updates=False
        api=StaticGrounding(session,None,self.release)
        r.data.return_value=[{"canonical_id":"S","source_id":"001"}]
        self.assertEqual(api.entity("stop",source_id="001",agency="AC")["status"],"EXACT_MATCH")
        query,params=session.run.call_args.args
        self.assertIn("$identifier",query.text)
        self.assertNotIn("001",query.text)
        self.assertEqual(params["identifier"],"001")
        self.assertEqual(api.stop_name("Same")["status"],"CANDIDATE_MATCH")
        r.data.return_value=[{"canonical_id":"S"},{"canonical_id":"T"}]
        self.assertEqual(api.stop_name("Same")["status"],"AMBIGUOUS_MATCH")
        self.assertEqual(api.entity("stop",source_id="001",external=True)["status"],"UNVERIFIED_MAPPING")


class MixedFixtureTests(unittest.TestCase):
    def setUp(self):
        self.fixture=prior.FingerprintTests("test_independent_reconstruction_and_unknown_records")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.policy={"nodes":{"FixtureEvent":{"fixture_id":{"type":"STRING","required":True}}},
                     "relationships":{"FIXTURE_AFFECTS":{"from":"FixtureEvent","to":"Stop","properties":{}}}}
        self.dynamic=[{"labels":["FixtureEvent"],"props":{"fixture_id":"F"}}]
        self.linking=[{"kind":"FIXTURE_AFFECTS","start_labels":["FixtureEvent"],"end_labels":["Stop"],"props":{}}]

    def verify(self):
        f=self.fixture
        tx=MagicMock()
        tx.run.side_effect=lambda query: {
            "MATCH (n)":f.node_rows+self.dynamic,
            "MATCH (a)-[r]->(b)":[{**edge,"kind":"LINK"} for edge in f.edge_rows]+self.linking,
            "MATCH (n:Stop)":f.node_rows,
            "MATCH (a)-[r:LINK]->(b)":f.edge_rows,
        }[query.split(" RETURN",1)[0].strip()]
        return verify_fixture_projection(tx,f.db,f.schema,f.manifest,self.policy)

    def test_authorized_fixture_overlay_does_not_change_static_digest(self):
        unchanged=self.fixture.verify()["imported_fingerprint"]
        mixed=self.verify()
        self.assertEqual(mixed["fingerprint"],unchanged)
        self.assertEqual(mixed["policy_validation"]["counts"]["dynamic_relationships"],1)

    def test_unknown_multilabel_and_static_static_dynamic_edge_rejected(self):
        self.dynamic[0]["labels"]=["Unknown"]
        with self.assertRaisesRegex(ValueError,"UNDECLARED_DYNAMIC_NODE"):
            self.verify()
        self.dynamic[0]["labels"]=["FixtureEvent","Stop"]
        with self.assertRaisesRegex(ValueError,"MULTIPLE"):
            self.verify()
        self.dynamic[0]["labels"]=["FixtureEvent"]
        self.linking[0]["start_labels"]=["Stop"]
        with self.assertRaisesRegex(ValueError,"INVALID_DYNAMIC_EDGE"):
            self.verify()

    def test_static_impersonation_deletion_property_and_endpoint_changes_fail(self):
        f=self.fixture
        f.node_rows.append({"labels":["Stop"],"props":{"canonical_id":"FAKE"}})
        with self.assertRaisesRegex(ValueError,"Stop database/Parquet mismatch"):
            self.verify()
        f.node_rows.pop()
        real=f.node_rows.pop()
        with self.assertRaisesRegex(ValueError,"Stop database/Parquet mismatch"):
            self.verify()
        f.node_rows.append(real)
        f.node_rows[0]["props"]["unexpected"]="X"
        with self.assertRaisesRegex(ValueError,"Undeclared properties"):
            self.verify()
        del f.node_rows[0]["props"]["unexpected"]
        f.edge_rows[0]["end_id"]="S"
        with self.assertRaisesRegex(ValueError,"LINK database/Parquet mismatch"):
            self.verify()


if __name__ == "__main__":
    unittest.main()

