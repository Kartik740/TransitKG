"""Static regressions for three supplied alerts, with original payload lineage."""
from datetime import datetime, timezone

from transitkg._workspace import ROOT
from transitkg.graph import design_static_graph as d, import_static_graph as importer
from transitkg.graph.static_grounding import StaticGrounding
from transitkg.validation import audit_static_graph
from .static_release import demand

CASES = (
    ("55660","AC_San Pablo Ave. at West Grand Ave. Stop Closed","San Pablo Av & W Grand Av",9,1,
     ["AC:72","AC:72L","AC:72M","AC:802"]),
    ("50632","AC_ San Pablo Ave. at 32nd St.","San Pablo Av & 32nd St",10,9,["AC:72","AC:72M","AC:802"]),
    ("53368","AC_13th St. at Dunn Ave. Stop Move","13th St & Dunn Av",2,9,["AC:70","AC:71"]),
)
FIXTURE = ROOT / "service alerts/alert_27_11.json"
SUPPLIED_HEADER = {"GtfsRealtimeVersion":"1.0","Incrementality":0,"Timestamp":1795543209}
DAY = "2026-11-25"


def payload_evidence(path=FIXTURE):
    if not path.is_file():
        return {"source":"derived from supplied cases","brief_header":SUPPLIED_HEADER}
    payload = d.read(path)
    ids = {entry[1] for entry in CASES}
    found = [e for e in payload["Entity"] if e.get("Id") in ids]
    demand(len(found)==len(CASES),"INTEGRITY_FAILURE","ALERT_FIXTURE_MISSING_OR_DUPLICATED")
    alerts={e["Id"]:e["Alert"] for e in found}
    for stop,key,_,cause,effect,_ in CASES:
        a=alerts[key]
        demand(a["InformedEntity"]==[{"AgencyId":"AC","StopId":stop}]
               and a["Cause"]==cause and a["Effect"]==effect,
               "INTEGRITY_FAILURE","ALERT_FIXTURE_SELECTOR_OR_ENUM_DIFFERS")
    header=payload["Header"]
    return {"source":"original supplied workspace JSON","path":str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name,
            "sha256":d.sha(path),"brief_header":SUPPLIED_HEADER,
            "file_header":{k:header.get(k) for k in SUPPLIED_HEADER},
            "file_feed_generated_utc":datetime.fromtimestamp(header["Timestamp"],timezone.utc).isoformat(),
            "brief_feed_generated_utc":datetime.fromtimestamp(SUPPLIED_HEADER["Timestamp"],timezone.utc).isoformat(),
            "header_timestamp_differs":header["Timestamp"]!=SUPPLIED_HEADER["Timestamp"],
            "active_period_present":{key:bool(a.get("ActivePeriod")) for key,a in alerts.items()}}


def run_cases(release, session=None):
    """An optional session adds independent Neo4j results to normalized SQL reference results."""
    result=[]
    with d.open_build(importer.BUILD) as db:
        api=StaticGrounding(session,db,release)
        for stop,key,name,cause,effect,routes in CASES:
            sql=d.rows(db,"""SELECT a.canonical_stop_id,s.stop_name FROM agency_stops a JOIN stops s USING (stop_id)
                       WHERE a.agency_id=? AND a.stop_id=?""",["AC",stop])
            demand(len(sql)==1 and sql[0]["stop_name"]==name,"INTEGRITY_FAILURE","AC_CANONICAL_REFERENCE_DIFFERS")
            canonical=sql[0]["canonical_stop_id"]
            reference=[r["route_id"] for r in d.rows(db,"SELECT route_id FROM route_stops WHERE agency_id=? AND stop_id=? ORDER BY route_id",
                                                    ["AC",stop])]
            demand(reference==routes,"INTEGRITY_FAILURE","AC_ROUTE_REFERENCE_DIFFERS")
            if session is not None:
                entity=api.entity("stop",source_id=stop,agency="AC")
                edges=api.connectivity(stop_id=stop,agency="AC")
                matches=entity["matches"]
                demand(entity["status"]=="EXACT_MATCH" and len(matches)==1
                       and matches[0]["canonical_id"]==canonical and matches[0]["properties"]["stop_name"]==name
                       and [e["route_id"] for e in edges]==reference and {e["stop"] for e in edges}=={canonical},
                       "INTEGRITY_FAILURE","LIVE_AC_GROUNDING_DIFFERS")
            result.append({"alert_id":key,"selector":{"AgencyId":"AC","StopId":stop},"stop_name":name,
                           "canonical_stop_id":canonical,"cause":cause,"effect":effect,"routes":reference,
                           "scope_status":"EXACT_MATCH"})
        route_count=len({r for item in result for r in item["routes"]})
        paths=sum(len(item["routes"]) for item in result)
        topology={"agencies":1,"routes":route_count,"stops":len(result),"nodes":1+route_count+len(result),
                  "operates":route_count,"route_serves_stop":paths,"relationships":route_count+paths,"paths":paths}
        if session is not None:
            live,_=audit_static_graph.read_result(session.run("""MATCH p=(a:Agency {source_id:'AC'})-[:OPERATES]->(:Route)
                              -[:ROUTE_SERVES_STOP]->(s:Stop)
                              WHERE s.source_id IN $stops RETURN p""",stops=[r[0] for r in CASES]))
            nodes={n.element_id for (path,) in live for n in path.nodes}
            edges={e.element_id for (path,) in live for e in path.relationships}
            demand((len(nodes),len(edges),len(live))==(topology["nodes"],topology["relationships"],paths),
                   "INTEGRITY_FAILURE","COMBINED_AC_PATHS_DIFFER")
            for agency in ("CM","SM"):
                demand(api.entity("stop",source_id="341028",agency=agency)["status"]=="EXACT_MATCH",
                       "INTEGRITY_FAILURE","SHARED_STOP_SCOPE_DIFFERS")
            for stop,agency in (("55660","BA"),("PHASE8-ABSENT","AC")):
                demand(api.entity("stop",source_id=stop,agency=agency)["status"]=="NO_MATCH",
                       "INTEGRITY_FAILURE","NEGATIVE_STOP_SELECTOR_MATCHED")
            names=api.stop_name(CASES[0][2],agency="AC")
            demand(names["status"]=="AMBIGUOUS_MATCH" and [r["source_id"] for r in names["matches"]]==["52227","55660"],
                   "INTEGRITY_FAILURE","STOP_NAME_AMBIGUITY_LOST")
        distinct=len(api.scheduled_trips(stop_id="55660",agency="AC"))
        active=len(api.scheduled_trips(stop_id="55660",agency="AC",service_date=DAY))
        neighbor=len(api.scheduled_trips(stop_id="52227",agency="AC"))
        direction=len(api.scheduled_trips(stop_id="55660",agency="AC",route_id="AC:72",direction=1))
        demand((distinct,active,neighbor,direction)==(345,112,339,0),"INTEGRITY_FAILURE","AC_TIMETABLE_COUNTS_DIFFER")
        shared=[r["agency_id"] for r in d.rows(db,"SELECT agency_id FROM agency_stops WHERE stop_id='341028' ORDER BY 1")]
        demand(shared==["CM","SM"],"INTEGRITY_FAILURE","NORMALIZED_SHARED_SCOPE_DIFFERS")
    return {"release_id":release["release_id"],"status":"passed" if session else "offline_reference_verified",
            "neo4j_executed":session is not None,"payload_evidence":payload_evidence(),"alerts":result,
            "combined":topology,"timetable":{"55660":distinct,"service_date":DAY,"on_service_date":active,"52227":neighbor,
            "contradictory_direction":direction,"shared_341028_agencies":shared}}

