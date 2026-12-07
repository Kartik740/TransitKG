"""Build and validate the deterministic Phase 8 release from pinned evidence."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from transitkg._workspace import ROOT
from transitkg.graph import design_static_graph as d, import_static_graph as importer, transform_static_graph as t

REPORT = ROOT / "reports/phase8"
RELEASE = REPORT / "static_release_manifest.json"
ACCESS = REPORT / "access_control_report.json"
DATABASE = "transitkg-static"
READER = "transitkg-grounding"
ROLE = "transitkg_static_reader"
ROLE_GRANTS = {
    ("GRANTED","access",DATABASE,"database"),
    ("GRANTED","show_constraint",DATABASE,"database"),
    ("GRANTED","show_index",DATABASE,"database"),
    ("GRANTED","match",DATABASE,"NODE(*)"),
    ("GRANTED","match",DATABASE,"RELATIONSHIP(*)"),
    ("DENIED","write","*","NODE(*)"),
    ("DENIED","write","*","RELATIONSHIP(*)"),
    ("DENIED","load","*","ALL DATA"),
    ("DENIED","execute_boosted","*","PROCEDURE(*)"),
    ("DENIED","execute_boosted","*","FUNCTION(*)"),
}


class ReadinessError(ValueError):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def demand(condition, status, code):
    if not condition:
        raise ReadinessError(status, code)


def validate_effective_grants(grants):
    def action(row):
        return row["access"], row["action"], row["graph"], row["segment"]

    actual={action(r) for r in grants if r["role"]==ROLE}
    demand(actual==ROLE_GRANTS,"AUTHORIZATION_FAILURE","UNEXPECTED_EFFECTIVE_READER_GRANTS")
    allowed_public={
        ("GRANTED","access","HOME","database"),
        ("GRANTED","execute","*","PROCEDURE(*)"),
        ("GRANTED","execute","*","FUNCTION(*)"),
        ("GRANTED","load","*","ALL DATA"),
    }
    supplied_public={action(r) for r in grants if r["role"]=="PUBLIC"}
    demand(supplied_public<=allowed_public and {r["role"] for r in grants}<={"PUBLIC",ROLE},
           "AUTHORIZATION_FAILURE","UNEXPECTED_INHERITED_READER_GRANTS")


def release_id(identity):
    return "static-release-sha256-" + sha256(t.encode(identity)).hexdigest()


def describe_release():
    ready = d.read(importer.READY / "manifest.json")
    normalized = d.read(importer.BUILD / "manifest.json")
    construction_path = ROOT / "reports/phase6/static_graph_manifest.json"
    construction = d.read(construction_path)
    invariance = d.read(ROOT / "reports/phase7/static_invariance_report.json")
    live = construction["verification"]
    inputs = ready["inputs"]
    graph_hash = ready["expected_static_graph_fingerprint"]
    partitions = {Path(p).stem:a["logical_sha256"] for p,a in ready["artifacts"].items()}
    demand(set(invariance["fingerprints"].values()) == {graph_hash} and live["imported_fingerprint"] == graph_hash
           and partitions == live["partition_digests"] == invariance["constituent_digests"]
           and ready["counts"] == live["counts"] == invariance["counts"], "INTEGRITY_FAILURE", "BASELINE_EVIDENCE_CONFLICT")
    demand(construction["status"] == "validated" and invariance["status"] == "verified"
           and inputs["normalized_build_id"] == normalized["normalized_build_id"]
           and inputs["source_snapshot_id"] == normalized["source_snapshot_id"], "SNAPSHOT_MISMATCH", "BUILD_EVIDENCE_CONFLICT")
    identity = {k:inputs[k] for k in ("source_snapshot_id","normalized_build_id","schema_version",
                                      "schema_sha256","canonical_contract_version","canonical_contract_sha256")}
    identity.update(graph_ready_build_id=ready["graph_ready_build_id"], static_fingerprint=graph_hash)
    refs = [
        ROOT / "schema/static_graph_schema.json", ROOT / "schema/neo4j_schema.cypher", ROOT / "schema/timetable.sql",
        ROOT / "reports/phase3/canonical_identifier_contract.md", importer.BUILD/"manifest.json",
        importer.READY/"manifest.json", construction_path,
        *[ROOT/"reports/phase7"/n for n in ("static_invariance_report.json","benchmark_environment.json",
          "query_benchmark_results.json","query_benchmark_samples.parquet","storage_measurement.json")],
    ]
    files = {p.relative_to(ROOT).as_posix(): d.sha(p) for p in refs}
    demand(files["schema/static_graph_schema.json"] == inputs["schema_sha256"]
           and files["schema/timetable.sql"] == inputs["timetable_sql_sha256"]
           and files["reports/phase3/canonical_identifier_contract.md"] == inputs["canonical_contract_sha256"]
           and files[(importer.BUILD/"manifest.json").relative_to(ROOT).as_posix()] == inputs["normalized_manifest_sha256"]
           and files[(importer.READY/"manifest.json").relative_to(ROOT).as_posix()] ==
               construction["inputs"]["graph_ready_manifest_sha256"],
           "INTEGRITY_FAILURE", "PINNED_CONTRACT_DIGEST_CHANGED")
    from transitkg.validation import verify_imported_graph
    schema = d.read(ROOT/"schema/static_graph_schema.json")
    schema_catalog = construction["schema"]
    verify_imported_graph.assert_catalog(schema_catalog["constraints"],schema_catalog["indexes"],schema)
    fields = ("name","type","entityType","labelsOrTypes","properties")
    platform = next(s for s in construction["neo4j"]["components"] if s["name"]=="Neo4j Kernel")
    return {
        "manifest_version":1, "release_id":release_id(identity),"identity":identity,
        "deployment":{"database":DATABASE,"database_id":construction["target_identity"]["id"],
                      "reference_neo4j_version":platform["versions"][0],"reference_edition":platform["edition"]},
        "counts":ready["counts"],"partition_digests":partitions,
        "schema_objects":{"constraints":[{k:c[k] for k in fields} for c in schema_catalog["constraints"]],
                          "indexes":[{k:c[k] for k in (*fields,"owningConstraint","state")}
                                     for c in schema_catalog["indexes"] if c["type"]!="LOOKUP"]},
        "artifacts":{"evidence_sha256":files,
                     "raw_sha256":{i["path"]:i["sha256"] for i in normalized["input_files"]},
                     "normalized_sha256":{i["file"]:i["sha256"] for i in normalized["artifacts"].values()},
                     "graph_ready_sha256":{p:i["sha256"] for p,i in ready["artifacts"].items()}},
        "external":{"normalized_path":importer.BUILD.relative_to(ROOT).as_posix(),
                    "timetable":"stop_times.parquet", "calendar":["calendar.parquet","calendar_dates.parquet"],
                    "canonical_mapping":"canonical_ids.parquet","shapes":"shapes.parquet"},
        "known_limits":["One pinned regional deployment and schedule snapshot","External operator aliases are unverified",
                        "Lightweight checks cannot detect arbitrary graph content drift","Dynamic schema is undecided"],
    }


def load_release(path=RELEASE):
    record = d.read(path)
    expected = describe_release()
    demand(all(record.get(key) == value for key,value in expected.items()),
           "INTEGRITY_FAILURE", "RELEASE_MANIFEST_MISMATCH")
    return record


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode="w",encoding="utf-8",newline="\n",dir=path.parent,delete=False) as fp:
        temporary = Path(fp.name)
        json.dump(data,fp,indent=2,ensure_ascii=False)
        fp.write("\n")
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

