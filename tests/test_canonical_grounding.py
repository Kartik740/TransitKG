"""Grounding, project eligibility and actual serialized condition isolation regressions."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import json
import sqlite3

from transitkg.realtime.extract import SMOKE
from transitkg.realtime.extraction.contract import prepare, GUIDANCE
from transitkg.realtime.extraction.credentials import inspect_slots, Projects
from transitkg.realtime.extraction.provider import Gemini, MockProvider, ProviderResult
from transitkg.realtime.extraction.runner import Limits, run
from transitkg.realtime.extraction.store import Store
from transitkg.realtime.ground import GroundCache, compare
from transitkg.realtime.grounding import Catalog, ground_mention
from transitkg.realtime.feed import sha


def fixture():
    graph = mock.Mock(release_id="release-example")
    with mock.patch.object(Catalog,"_load"):
        cat = Catalog(graph,"fingerprint-example")
    for kind,src in [("stop","101"),("stop","102"),("stop","103"),("agency","aa"),("agency","bb"),
                     ("route","aa:7"),("route","bb:7")]:
        cat.add(kind,src,kind+":"+src)
    cat.names["stop","elm at main"] = {"stop:101","stop:102"}
    cat.names["stop","hill at mill"] = {"stop:103"}
    cat.names["agency","example transit"] = {"agency:aa"}
    cat.labels["7"] = {"route:aa:7","route:bb:7"}
    cat.codes["90001"] = {"stop:101"}
    cat.tokens["elm"] = {"elm at main"}
    cat.agencies.update({"route:aa:7":{"aa"},"route:bb:7":{"bb"},"stop:101":{"aa"}})
    cat.routes["stop:101"] = {"aa:7"}
    cat.entities["stop:101"].update(name="Elm & Main",location_type=0,public_code="90001")
    return cat


class GroundingTests(TestCase):
    def test_route_and_boarding_ambiguity(self):
        c = fixture()
        self.assertEqual(c.lookup("route","7","route_label")["status"],"AMBIGUOUS_MATCH")
        self.assertEqual(c.lookup("route","7","route_label",agency="aa")["selected"],"route:aa:7")
        self.assertEqual(c.lookup("stop","Elm & Main","name")["status"],"AMBIGUOUS_MATCH")
        self.assertIsNone(c.lookup("stop","Elm & Mane","name")["selected"])
        self.assertEqual(c.lookup("route","88","route_label")["status"],"NO_MATCH")

    def test_selector_conjunctions(self):
        c = fixture()
        self.assertEqual(c.structured({"AgencyId":"bb","RouteId":"aa:7"})["status"],"CONFLICTING_EVIDENCE")
        self.assertEqual(c.structured({"AgencyId":"aa","RouteId":""})["status"],"INSUFFICIENT_CONTEXT")
        self.assertEqual(c.structured({"AgencyId":"aa","RouteId":"aa:7","StopId":"101"})["status"],"EXACT_MATCH")
        self.assertEqual(c.structured({"AgencyId":"aa","extension":7})["status"],"UNSUPPORTED_ENTITY_TYPE")
        c.graph.scheduled_trips.return_value = []
        self.assertEqual(c.structured({"StopId":"101","DirectionId":1})["status"],"CONFLICTING_EVIDENCE")

    def test_roles_identifiers_and_selection(self):
        c = fixture()
        m = {"surface":"Elm at Main","entity_type":"STOP","role":"ALTERNATIVE_BOARDING",
             "reported_identifier":"90001","identifier_type":"PUBLIC_STOP_CODE"}
        self.assertEqual(ground_mention(c,m)["selected"],"stop:101")
        for outside in ("stop:102","stop:missing"):
            self.assertIsNone(ground_mention(c,m,supplied={"stop:101"},selection=outside)["selected"])
        self.assertIsNone(ground_mention(c,{**m,"surface":"Hill & Mill"})["selected"])
        self.assertIsNone(ground_mention(c,{**m,"reported_identifier":"101"})["selected"])
        self.assertIsNone(ground_mention(c,{**m,"role":"DETOUR_WAYPOINT"})["selected"])
        self.assertIsNone(ground_mention(c,{**m,"entity_type":"PLATFORM"})["selected"])
        role = compare([{"status":"EXACT_MATCH","identities":{"agency":"agency:aa"}}],
                       [("ALTERNATIVE_BOARDING",ground_mention(c,m))])
        self.assertEqual(role["alternative_boarding"],["stop:101"])
        self.assertEqual(role["text_only"],[])

    def test_service_date_and_template_remain_independent(self):
        c = fixture()
        c.add("trip","aa:143","trip:1")
        c.trip_checked.add("aa:143")
        c.agencies["trip:1"].add("aa")
        c.train["143"].add("aa:143")
        c.graph.scheduled_trips.return_value = [{"trip_id":"aa:143"}]
        descriptor = {"TripId":"aa:143"}
        self.assertEqual(c.structured({"AgencyId":"aa","Trip":descriptor})["status"],"EXACT_MATCH")
        self.assertIsNone(c.graph.scheduled_trips.call_args.kwargs["service_date"])
        self.assertEqual(c.structured({"Trip":{**descriptor,"StartDate":"tomorrow"}})["status"],"INSUFFICIENT_CONTEXT")
        c.graph.scheduled_trips.return_value = []
        self.assertEqual(c.structured({"Trip":{**descriptor,"StartDate":"20261212"}})["status"],"CONFLICTING_EVIDENCE")
        self.assertEqual(c.graph.scheduled_trips.call_args.kwargs["service_date"],"2026-12-12")

    def test_serialized_requests_and_cache_identity(self):
        c = fixture()
        sections = {"header":["Example Transit stop 90001"],"description":[],"Cause":"WITHHELD_LABEL"}
        ctx = c.context({k:sections[k] for k in ("header","description")})
        reqs = [prepare(sections,cond,grounding=ctx if i>=2 else None) for i,cond in
                enumerate(("text_only","schema_aware","gtfs_grounded","combined"))]
        a,b,g,d = reqs
        self.assertEqual(a.system,g.system)
        self.assertEqual(b.system,d.system)
        self.assertEqual(b.system,a.system+GUIDANCE)
        self.assertEqual(a.input_text,b.input_text)
        self.assertEqual(g.input_text,d.input_text)
        self.assertNotIn("scheduled_candidates",a.input_text)
        self.assertIn("stop:101",g.input_text)
        self.assertTrue(all("WITHHELD_LABEL" not in json.dumps(r.serialized()) for r in reqs))
        self.assertEqual(len({r.key for r in reqs}),4)
        self.assertEqual(g.schema,a.schema)
        c.fingerprint = "new-fingerprint"
        ctx2 = c.context(a.view)
        self.assertNotEqual(prepare(sections,"gtfs_grounded",grounding=ctx2).key,g.key)
        with self.assertRaises(ValueError):
            prepare(sections,"gtfs_grounded",grounding={**ctx,"candidates":[]})

    def test_grounded_receipt_restart_and_dependency_cache(self):
        c = fixture()
        view = prepare(SMOKE.sections,"text_only").view
        req = prepare(SMOKE.sections,"combined",grounding=c.context(view),provider="mock")
        with TemporaryDirectory() as tmp:
            file = Path(tmp)/"extract.sqlite3"
            with Store(file) as db:
                self.assertEqual(run(db,[(SMOKE,req)],MockProvider(),Limits())["attempts"],1)
            with Store(file) as db:
                db.verify()
                self.assertEqual(run(db,[(SMOKE,req)],MockProvider(),Limits())["cache_hits"],1)
            with closing(sqlite3.connect(":memory:")) as db:
                a = GroundCache(db,"release","digest")
                k,_ = a.cached("mention","ambiguous",lambda:{"selected":None})
                self.assertEqual(k,a.cached("mention","ambiguous",lambda:self.fail())[0])
                newer = GroundCache(db,"release2","digest2")
                self.assertNotEqual(k,newer.cached("mention","ambiguous",lambda:{"selected":None})[0])


class CredentialTests(TestCase):
    def test_phase_attempt_cap_survives_restart(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"store"
            req = prepare(SMOKE.sections,"text_only")
            with Store(path) as db:
                run_id = db.start(1)
                for i in range(40):
                    db.reserve(run_id,req,i,0,9000,1,"shared")
            with Store(path) as db:
                client = Gemini("synthetic",projects=Projects())
                receipt = run(db,[(SMOKE,req)],client,Limits())
                self.assertEqual((receipt["status"],receipt["attempts"]),("CAMPAIGN_LIMIT",0))

    def test_duplicate_invalid_missing_and_five_slots(self):
        with TemporaryDirectory() as tmp, mock.patch.dict("os.environ",{},clear=True):
            f = Path(tmp)/"dotenv"
            f.write_text("LLM_API_KEY=alpha\nLLM_API_KEY_2=alpha\nLLM_API_KEY_3='unterminated\nLLM_API_KEY_5=zeta\n")
            keys,states = inspect_slots(f)
            self.assertEqual(set(keys),{5})
            self.assertEqual(list(states.values()),["DUPLICATE_CREDENTIAL","DUPLICATE_CREDENTIAL",
                "INVALID_CREDENTIAL_SETTING","MISSING_CREDENTIAL","CONFIGURED"])
            self.assertNotIn("alpha",repr(states))

    def test_verified_configuration_and_project_routing(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"config.json"
            proof = Path(tmp)/"operator-evidence"
            proof.write_bytes(b"synthetic test fixture")
            receipt = {"file":proof.name,"sha256":sha(proof.read_bytes())}
            profile = {"tier":"Free","rpm":3,"tpm":100000,"rpd":20}
            cfg = {"dashboard_evidence":receipt,"slots":{"1":"project-a","2":"project-a","3":"project-b"},
                   "projects":{"project-a":profile,"project-b":profile}}
            for distributed in (False,True):
                if distributed:
                    cfg["distribution_authorization"] = receipt
                path.write_text(json.dumps(cfg))
                profiles = Projects(path)
                file = Path(tmp)/str(distributed)
                client = Gemini("test-a",slot=1,backups=[(2,"test-b"),(3,"test-c")],projects=profiles,auth_fallback=True)
                fake = MockProvider([ProviderResult("QUOTA_EXHAUSTED"),ProviderResult("COMPLETED",
                                    '{"events":[],"no_event_reason":"GENERAL_INFORMATION"}')])
                client.generate = fake.generate
                work = [(SMOKE,prepare(SMOKE.sections,"text_only"))]
                with Store(file) as db:
                    result = run(db,work,client,Limits())
                    self.assertEqual(result["attempts"],2 if distributed else 1)
                    self.assertEqual([r[0] for r in db.db.execute("SELECT slot FROM allocation ORDER BY attempt_id")],
                                     [1,3] if distributed else [1])
                with Store(file) as db:
                    result = run(db,work,client,Limits(duration=1))
                    self.assertEqual(result["attempts"],0)
                    self.assertEqual(result["cache_hits"],int(distributed))

    def test_authentication_only_and_configuration_errors(self):
        for outcome,slots in [("AUTHENTICATION_FAILED",[1,2]),("INVALID_CONFIGURATION",[1]),
                              ("PERMISSION_OR_BILLING",[1]),("RATE_LIMITED",[1])]:
            with self.subTest(outcome=outcome),TemporaryDirectory() as tmp,Store(Path(tmp)/"store") as db:
                client = Gemini("test-a",backups=[(2,"test-b")],projects=Projects(),auth_fallback=True)
                client.generate = MockProvider([ProviderResult(outcome,transient=outcome=="RATE_LIMITED",
                                                              retry_after=60 if outcome=="RATE_LIMITED" else None)]).generate
                run(db,[(SMOKE,prepare(SMOKE.sections,"text_only"))],client,Limits(duration=1))
                self.assertEqual([r[0] for r in db.db.execute("SELECT slot FROM allocation ORDER BY attempt_id")],slots)
