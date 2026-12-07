"""Explicitly authorized maintenance for the dedicated Phase 8 grounding reader."""
import argparse
import os

from neo4j import GraphDatabase, READ_ACCESS, WRITE_ACCESS
from neo4j.exceptions import Neo4jError

from transitkg.graph import design_static_graph as d, import_static_graph as importer
from .alert_static_cases import run_cases
from .static_readiness import timestamp
from .static_release import (ACCESS, DATABASE, READER, REPORT, ROLE, demand, load_release,
                             validate_effective_grants, write_json)

FIXTURE = "transitkg-phase8-security-fixture"
STATIC_READS = (
    f"GRANT ACCESS ON DATABASE `{DATABASE}` TO {ROLE}",
    f"GRANT MATCH {{*}} ON GRAPH `{DATABASE}` TO {ROLE}",
    f"GRANT SHOW CONSTRAINT ON DATABASE `{DATABASE}` TO {ROLE}",
    f"GRANT SHOW INDEX ON DATABASE `{DATABASE}` TO {ROLE}",
)
RESTRICTIONS = (
    f"DENY WRITE ON GRAPH * TO {ROLE}",
    f"DENY EXECUTE BOOSTED PROCEDURE * ON DBMS TO {ROLE}",
    f"DENY EXECUTE BOOSTED FUNCTION * ON DBMS TO {ROLE}",
    f"DENY LOAD ON ALL DATA TO {ROLE}",
)
WRITES = {
    "create_node":"CREATE (:Stop {canonical_id:'ATTEMPT'})",
    "delete_node":"MATCH (n:Stop {canonical_id:'T'}) DETACH DELETE n",
    "set_node_property":"MATCH (n:Stop {canonical_id:'S'}) SET n.stop_name='changed'",
    "add_label":"MATCH (n:Stop {canonical_id:'S'}) SET n:Agency",
    "remove_label":"MATCH (n:Stop {canonical_id:'S'}) REMOVE n:Stop",
    "create_relationship":"MATCH (a:Stop {canonical_id:'S'}),(b:Stop {canonical_id:'T'}) CREATE (b)-[:PART_OF]->(a)",
    "delete_relationship":"MATCH (:Stop {canonical_id:'S'})-[r:PART_OF]->(:Stop {canonical_id:'T'}) DELETE r",
    "set_relationship_property":"MATCH (:Stop {canonical_id:'S'})-[r:PART_OF]->(:Stop {canonical_id:'T'}) SET r.fixture=2",
    "create_index":"CREATE INDEX phase8_prohibited FOR (n:Stop) ON (n.fixture)",
    "create_constraint":"CREATE CONSTRAINT phase8_prohibited_key FOR (n:Stop) REQUIRE n.canonical_id IS UNIQUE",
}


def exercise_denials(reader):
    with reader.session(database=FIXTURE,default_access_mode=WRITE_ACCESS) as session:
        matched=session.run("""MATCH (a:Stop {canonical_id:'S'})-[r:PART_OF]->(b:Stop {canonical_id:'T'})
             RETURN a.stop_name AS name,r.fixture AS value,count(b) AS targets""").single(strict=True).data()
        demand(matched=={"name":"evidence","value":1,"targets":1},
               "AUTHORIZATION_FAILURE","SECURITY_FIXTURE_NOT_VISIBLE")
        codes={}
        for key,query in WRITES.items():
            try:
                with session.begin_transaction(timeout=15) as tx:
                    tx.run(query).consume()
                    tx.rollback()
            except Neo4jError as exc:
                demand(exc.code=="Neo.ClientError.Security.Forbidden",
                       "AUTHORIZATION_FAILURE","FIXTURE_WRITE_FAILED_FOR_NON_PERMISSION_REASON_"+key)
                codes[key]=exc.code
            else:
                demand(False,"AUTHORIZATION_FAILURE","UNEXPECTED_FIXTURE_WRITE_AUTHORIZATION_"+key)
    return codes


def provision(password, report):
    info=load_release()
    uri=importer.target_settings(DATABASE)
    initial=d.read(REPORT/"initial_audit.json")
    demand(initial.get("status")=="AUDIT_PASSED"
           and initial["imported_fingerprint"]==info["identity"]["static_fingerprint"]
           and initial["database_id"]==info["deployment"]["database_id"],
           "BLOCKED","INITIAL_REGIONAL_AUDIT_REQUIRED")
    with (importer.connect(uri) as admin,
          GraphDatabase.driver(uri,auth=(READER,password),connection_timeout=8,max_transaction_retry_time=0) as reader,
          admin.session(database="system") as system):
        before=system.run("SHOW USERS YIELD user,roles,suspended RETURN user,roles,suspended").data()
        users={u["user"] for u in before}
        names={r["role"] for r in system.run("SHOW ROLES").data()}
        already_exists=READER in users or ROLE in names
        if already_exists:
            demand(READER in users and ROLE in names and report.get("principal_created") is True,
                   "BLOCKED","DEDICATED_USER_OR_ROLE_ALREADY_EXISTS")
            validate_effective_grants(system.run(f"SHOW USER `{READER}` PRIVILEGES").data())
        state=importer.inventory(admin,DATABASE)["database"]
        demand(state and state["databaseID"]==info["deployment"]["database_id"],
               "SNAPSHOT_MISMATCH","DATABASE_ID_MISMATCH")
        demand(not system.run("SHOW DATABASES YIELD name WHERE name=$name RETURN name",name=FIXTURE).data(),
               "BLOCKED","SECURITY_FIXTURE_NAME_ALREADY_EXISTS")
        if not already_exists:
            system.run(f"CREATE ROLE {ROLE}").consume()
            for query in (*STATIC_READS,*RESTRICTIONS):
                system.run(query).consume()
            system.run(f"CREATE USER `{READER}` SET PASSWORD $password CHANGE NOT REQUIRED SET HOME DATABASE `{DATABASE}`",
                       password=password).consume()
            system.run(f"GRANT ROLE {ROLE} TO `{READER}`").consume()
        report["principal_created"]=True
        reader.verify_connectivity()
        with reader.session(database=DATABASE,default_access_mode=READ_ACCESS) as s:
            principal=s.run("SHOW CURRENT USER").single(strict=True)
            demand(principal["user"]==READER and set(principal["roles"])=={"PUBLIC",ROLE},
                   "AUTHORIZATION_FAILURE","WRONG_GROUNDING_ROLES")
            metadata=s.run("MATCH (f:FeedSnapshot) RETURN f.static_fingerprint AS digest").single(strict=True)
            demand(metadata["digest"]==info["identity"]["static_fingerprint"],
                   "SNAPSHOT_MISMATCH","READER_FEEDSNAPSHOT_DIFFERS")
            # Canonical ID, connectivity and shared-stop tests use the real regional reader.
            evidence=run_cases(info,s)
        write_json(REPORT/"realtime_compatibility_report.json",evidence)
        report["regional_reads_passed"]=True
        system.run(f"CREATE DATABASE `{FIXTURE}` WAIT 45 SECONDS").consume()
        target=system.run("SHOW DATABASES YIELD name,databaseID,currentStatus WHERE name=$name RETURN *",
                          name=FIXTURE).single(strict=True)
        report["fixture"]={"name":FIXTURE,"id":target["databaseID"],"removed":False}
        try:
            demand(target["currentStatus"]=="online" and target["databaseID"],"BLOCKED","SECURITY_FIXTURE_NOT_ONLINE")
            with admin.session(database=FIXTURE) as s:
                s.run("""CREATE (a:Stop {canonical_id:'S',stop_name:'evidence'}),
                       (b:Stop {canonical_id:'T'}),(a)-[:PART_OF {fixture:1}]->(b)""").consume()
            temporary=(f"ACCESS ON DATABASE `{FIXTURE}`",f"MATCH {{*}} ON GRAPH `{FIXTURE}`")
            try:
                for privilege in temporary:
                    system.run(f"GRANT {privilege} TO {ROLE}").consume()
                report["fixture"]["denial_codes"]=exercise_denials(reader)
            finally:
                for privilege in temporary:
                    system.run(f"REVOKE GRANT {privilege} FROM {ROLE}").consume()
        finally:
            current=system.run("SHOW DATABASES YIELD name,databaseID WHERE name=$name RETURN databaseID",
                               name=FIXTURE).single()
            demand(current and current["databaseID"]==target["databaseID"] and target["databaseID"],
                   "BLOCKED","FIXTURE_ID_CHANGED_UNSAFE_TO_REMOVE")
            system.run(f"DROP DATABASE `{FIXTURE}` WAIT 45 SECONDS").consume()
            report["fixture"]["removed"]=not system.run("SHOW DATABASES YIELD name WHERE name=$name RETURN name",
                                                         name=FIXTURE).data()
        demand(report["fixture"]["removed"],"BLOCKED","FIXTURE_CLEANUP_NOT_VERIFIED")
        grants=system.run(f"SHOW USER `{READER}` PRIVILEGES").data()
        report["reader_effective_grants"]=grants
        validate_effective_grants(grants)
        after=system.run("SHOW USERS YIELD user,roles,suspended RETURN user,roles,suspended").data()
        demand({u["user"]:u for u in after if u["user"]!=READER}=={u["user"]:u for u in before if u["user"]!=READER},
               "AUTHORIZATION_FAILURE","EXISTING_USER_CONFIGURATION_DIFFERS")
    report.update(status="verified",checked_at_utc=timestamp(),username=READER,role=ROLE,existing_users_unchanged=True,
                  release_id=info["release_id"],database_id=state["databaseID"],effective_grants_verified=True,
                  isolated_matching_write_denials=len(report["fixture"]["denial_codes"])==len(WRITES))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved",action="store_true",help="Apply explicitly approved role, account and disposable fixture changes")
    if not parser.parse_args().approved:
        parser.error("Explicit approval is required for provisioning and fixture cleanup")
    report=d.read(ACCESS) if ACCESS.exists() else {}
    password=os.getenv("TRANSITKG_GROUNDING_PASSWORD")
    report["status"]="blocked"
    report.pop("failure",None)
    code=0
    try:
        demand(bool(password),"BLOCKED","GROUNDING_CREDENTIAL_UNAVAILABLE")
        provision(password,report)
    except Exception as exc:
        from .static_release import ReadinessError
        code=1
        report["failure"]={"type":type(exc).__name__}
        if isinstance(exc,ReadinessError):
            report["failure"]["reason"]=exc.code
        if isinstance(exc,Neo4jError):
            report["failure"]["neo4j_code"]=exc.code
    write_json(ACCESS,report)
    print({"status":report["status"],"failure":report.get("failure"),"report":"reports/phase8/access_control_report.json"})
    return code


if __name__=="__main__":
    raise SystemExit(main())

