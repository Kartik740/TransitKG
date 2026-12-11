"""Fail-closed readiness and independent fingerprint checks for a pinned static release."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

import duckdb
from neo4j import READ_ACCESS
from neo4j.exceptions import AuthError, Neo4jError, ServiceUnavailable, SessionExpired

from transitkg._workspace import ROOT
from transitkg.graph import design_static_graph as d, import_static_graph as importer
from transitkg.validation import verify_imported_graph as verifier
from .static_release import (ACCESS, DATABASE, READER, RELEASE, ROLE, ReadinessError, demand,
                             describe_release, load_release, validate_effective_grants, write_json)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def status(mode, state, code, **evidence):
    return {"mode":mode,"status":state,"reason":code,"checked_at_utc":timestamp(),**evidence}


def validate_access(release, receipt):
    demand(receipt.get("status") == "verified" and receipt.get("username") == READER
           and receipt.get("database_id") == release["deployment"]["database_id"]
           and receipt.get("release_id") == release["release_id"]
           and receipt.get("regional_reads_passed") is True
           and receipt.get("effective_grants_verified") is True
           and receipt.get("isolated_matching_write_denials") is True,
           "AUTHORIZATION_FAILURE","GROUNDING_ACCESS_EVIDENCE_MISSING_OR_INVALID")


def required_files(release):
    areas = (("raw_sha256", ROOT/"GTFSTransitData_RG"),("normalized_sha256",importer.BUILD),
             ("graph_ready_sha256",importer.READY))
    for key, base in areas:
        demand(all((base/path).is_file() for path in release["artifacts"][key]),
               "BLOCKED","STATIC_ARTIFACT_MISSING")


def check_snapshot(metadata, release):
    keys = ("source_snapshot_id","normalized_build_id","schema_version","canonical_contract_version",
            "static_fingerprint")
    expected = tuple(release["identity"][key] for key in keys)
    demand(list(metadata) == [expected],"SNAPSHOT_MISMATCH","FEEDSNAPSHOT_MISMATCH")


def index_counts(indexes, schema):
    """Count contract application indexes separately from ownership and token lookup."""
    counts = dict(total=len(indexes), constraint_backed=0, explicit_lookup=0, token_lookup=0, other=0)
    expected = {f"ix_{label}_{field}": (label, field) for label, field in schema["indexes"]}
    for index in indexes:
        definition = expected.get(index["name"])
        if index["owningConstraint"] is not None:
            counts["constraint_backed"] += 1
        elif index["type"] == "LOOKUP":
            counts["token_lookup"] += 1
        elif (definition and index["type"] == "RANGE" and index["entityType"] == "NODE"
              and index["labelsOrTypes"] == [definition[0]] and index["properties"] == [definition[1]]):
            counts["explicit_lookup"] += 1
        else:
            counts["other"] += 1
    return counts


def check_driver(driver, release, *, full=False, audit=False, receipt=None, publishing=False):
    """Use an explicit read session. Audit mode serves maintenance, separate from runtime READY."""
    required_files(release)
    if not audit:
        demand(publishing or release.get("validation",{}).get("status")=="READY",
               "BLOCKED","RELEASE_NOT_PUBLISHED_FOR_RUNTIME")
        validate_access(release,receipt or {})
        with driver.session(database="system",default_access_mode=READ_ACCESS) as system:
            validate_effective_grants(system.run("SHOW USER PRIVILEGES").data())
    demand(release["deployment"]["database"]==DATABASE,"SNAPSHOT_MISMATCH","TARGET_NOT_APPROVED")
    with driver.session(database=DATABASE,default_access_mode=READ_ACCESS) as session:
        principal = session.run("SHOW CURRENT USER").single(strict=True)
        if not audit:
            demand(principal["user"]==READER and set(principal["roles"])=={"PUBLIC",ROLE},
                   "AUTHORIZATION_FAILURE","WRONG_RUNTIME_PRINCIPAL_OR_ROLES")
        with session.begin_transaction(timeout=180 if full else 15) as tx:
            target = tx.run("CALL db.info() YIELD id,name RETURN id,name").single(strict=True)
            demand(target["name"]==DATABASE and target["id"]==release["deployment"]["database_id"],
                   "SNAPSHOT_MISMATCH","DATABASE_ID_MISMATCH")
            metadata = tx.run("""MATCH (f:FeedSnapshot) RETURN f.source_snapshot_id,f.normalized_build_id,
                     f.schema_version,f.canonical_contract_version,f.static_fingerprint""").values()
            check_snapshot([tuple(r) for r in metadata],release)
            evidence={"release_id":release["release_id"],"database":DATABASE,
                      "database_id":target["id"],"principal_roles":sorted(principal["roles"]),
                      "effective_reader_grants_checked":not audit}
            if full:
                with duckdb.connect(config={"threads":2}) as db:
                    ready,normalized,schema=importer.preflight(db,importer.READY,importer.BUILD,ROOT/"GTFSTransitData_RG")
                    catalog = verifier.catalog(tx,schema)
                    found=verifier.verify_content(tx,db,schema,ready)
                    demand(found["imported_fingerprint"]==release["identity"]["static_fingerprint"]
                           and found["partition_digests"]==release["partition_digests"]
                           and found["counts"]==release["counts"],"INTEGRITY_FAILURE","LIVE_DIGEST_OR_COUNTS_MISMATCH")
                    evidence.update(found,artifact_checksums={
                       "raw":len(normalized["input_files"]),"normalized":len(normalized["artifacts"]),
                       "graph_ready":len(ready["artifacts"])})
                    evidence["schema_index_counts"] = index_counts(catalog["indexes"], schema)
                parts=tx.run("CALL dbms.components() YIELD name,versions,edition RETURN name,versions,edition").data()
                evidence["neo4j"] = next(x for x in parts if x["name"]=="Neo4j Kernel")
    mode="full" if full else "lightweight"
    return status(mode,"AUDIT_PASSED" if audit else "READY",
                  "FULL_CONTENT_CHECKED" if full else "PINNED_SNAPSHOT_AVAILABLE",**evidence)


def failure(mode, exc):
    if isinstance(exc,ReadinessError):
        return status(mode,exc.status,exc.code)
    if isinstance(exc,(ServiceUnavailable, SessionExpired)):
        return status(mode,"BLOCKED","NEO4J_UNAVAILABLE")
    if isinstance(exc,AuthError):
        return status(mode,"AUTHORIZATION_FAILURE","NEO4J_AUTHENTICATION_OR_PRIVILEGE_DENIED",
                      neo4j_code=exc.code)
    if isinstance(exc,Neo4jError):
        code = exc.code or ""
        if any(x in code for x in ("Unauthorized","Forbidden","CredentialsExpired","Security.")):
            return status(mode,"AUTHORIZATION_FAILURE","NEO4J_AUTHENTICATION_OR_PRIVILEGE_DENIED",neo4j_code=code)
        if "DatabaseNotFound" in code or "DatabaseUnavailable" in code:
            return status(mode,"BLOCKED","TARGET_DATABASE_UNAVAILABLE",neo4j_code=code)
        return status(mode,"BLOCKED","NEO4J_QUERY_FAILED",neo4j_code=code)
    if isinstance(exc,FileNotFoundError):
        return status(mode,"BLOCKED","RELEASE_OR_ARTIFACT_MISSING")
    if isinstance(exc,(ValueError,KeyError,duckdb.Error)):
        return status(mode,"INTEGRITY_FAILURE","ARTIFACT_SCHEMA_OR_CONTENT_REJECTED")
    return status(mode,"BLOCKED","CHECK_COULD_NOT_COMPLETE",error_type=type(exc).__name__)


def readiness(*, full=False, audit=False, release_path=RELEASE, access_path=ACCESS, publishing=False):
    mode="full" if full else "lightweight"
    try:
        release=load_release(release_path)
        receipt = d.read(access_path) if not audit and access_path.is_file() else None
        demand(bool(os.getenv("NEO4J_PASSWORD")),"BLOCKED","NEO4J_CREDENTIAL_UNAVAILABLE")
        with importer.connect(importer.target_settings(DATABASE)) as driver:
            return check_driver(driver,release,full=full,audit=audit,receipt=receipt,publishing=publishing)
    except (Neo4jError, ServiceUnavailable, SessionExpired, ValueError, KeyError, OSError, duckdb.Error) as exc:
        return failure(mode,exc)


def freeze(path):
    release=describe_release()
    with duckdb.connect(config={"threads":2}) as db:
        importer.preflight(db,importer.READY,importer.BUILD,ROOT/"GTFSTransitData_RG")
    if path.exists():
        return load_release(path)
    release["validation"]={"status":"BLOCKED","offline_artifacts":"verified","frozen_at_utc":timestamp(),
                           "live_acceptance":"pending"}
    write_json(path,release)
    return release


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("freeze","lightweight","full","publish"))
    parser.add_argument("--audit",action="store_true",help="Explicit maintenance verification")
    parser.add_argument("--release",type=Path,default=RELEASE)
    parser.add_argument("--access",type=Path,default=ACCESS)
    parser.add_argument("--output",type=Path,help="Optional local machine-readable result")
    args=parser.parse_args()
    if args.audit and args.mode in ("freeze","publish"):
        parser.error("Audit mode is only for verification")
    if args.output and args.output.resolve() in (args.release.resolve(),args.access.resolve()):
        parser.error("Result output must be separate from release and access evidence")
    try:
        if args.mode=="freeze":
            result=freeze(args.release)
        else:
            result=readiness(full=args.mode!="lightweight",audit=args.audit,release_path=args.release,
                             access_path=args.access,publishing=args.mode=="publish")
            if args.mode=="publish" and result["status"]=="READY":
                release=load_release(args.release)
                release["validation"].update(status="READY",live_acceptance="verified",
                                             verified_at_utc=result["checked_at_utc"])
                write_json(args.release,release)
    except (ValueError,KeyError,OSError,duckdb.Error) as exc:
        result=failure(args.mode,exc)
    if args.output:
        write_json(args.output,result)
    print(json.dumps(result,indent=2,ensure_ascii=True))
    return 0 if args.mode=="freeze" and "release_id" in result or result.get("status") in ("READY","AUDIT_PASSED") else 1


if __name__=="__main__":
    raise SystemExit(main())

