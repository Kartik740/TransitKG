"""Parameterized static lookups gated by the verified grounding reader."""
from contextlib import contextmanager

from neo4j import Query, READ_ACCESS

from transitkg.graph import design_static_graph as d, import_static_graph as importer
from transitkg.validation.static_readiness import check_driver
from transitkg.validation.static_release import ACCESS, DATABASE, RELEASE, load_release

LABELS = {"agency":"Agency","route":"Route","stop":"Stop","trip":"Trip"}


class StaticGrounding:
    """Operate on a read session and pinned DuckDB connection supplied by open_grounding."""

    def __init__(self, session, timetable, release):
        self.session, self.timetable = session, timetable
        self.snapshot = release["identity"]["source_snapshot_id"]
        self.release_id = release["release_id"]

    def _read(self, query, **params):
        result=self.session.run(Query(query,timeout=15),params)
        records=result.data()
        summary=result.consume()
        if summary.counters.contains_updates or summary.counters.contains_system_updates:
            raise RuntimeError("Unexpected write in static lookup")
        return records

    def _result(self, selector, matches, evidence, *, name=False, unverified=False):
        if unverified:
            state="UNVERIFIED_MAPPING"
        elif not matches:
            state="NO_MATCH"
        elif name:
            state="AMBIGUOUS_MATCH" if len(matches)>1 else "CANDIDATE_MATCH"
        else:
            state="EXACT_MATCH" if len(matches)==1 else "AMBIGUOUS_MATCH"
        return {"status":state,"selector":selector,"matches":matches,"evidence":evidence,
                "source_snapshot_id":self.snapshot,"release_id":self.release_id}

    def entity(self, entity, *, source_id=None, canonical_id=None, agency=None, external=False):
        if entity not in LABELS or (source_id is None)==(canonical_id is None):
            raise ValueError("Supply one identifier and an approved entity type")
        if agency is not None and entity not in ("route","stop"):
            raise ValueError("Agency scope applies to stops and routes")
        selector={"entity":entity,"source_id":source_id,"canonical_id":canonical_id,"agency":agency}
        if external:
            return self._result(selector,[],"No verified external operator crosswalk",unverified=True)
        key="canonical_id" if canonical_id is not None else "source_id"
        label=LABELS[entity]
        scope=""
        if agency is not None:
            rel="OPERATES" if entity=="route" else "AGENCY_SERVES_STOP"
            scope=f" MATCH (a:Agency {{source_id:$agency}})-[:{rel}]->(n)"
        query=f"""MATCH (n:{label} {{{key}:$identifier}}){scope}
                  RETURN n.canonical_id AS canonical_id,n.source_id AS source_id,properties(n) AS properties
                  ORDER BY canonical_id"""
        values=self._read(query,identifier=canonical_id if canonical_id is not None else source_id,agency=agency)
        return self._result(selector,values,"Exact Neo4j identity and explicit agency association")

    def stop_name(self, name, *, agency=None):
        # A name remains candidate evidence even when it uniquely matches in this snapshot.
        values=self._read("""MATCH (s:Stop {stop_name:$name})
            WHERE $agency IS NULL OR EXISTS { MATCH (:Agency {source_id:$agency})-[:AGENCY_SERVES_STOP]->(s) }
            RETURN s.canonical_id AS canonical_id,s.source_id AS source_id ORDER BY source_id""",name=name,agency=agency)
        return self._result({"stop_name":name,"agency":agency},values,"Exact spelling of schedule stop name",name=True)

    def connectivity(self, *, stop_id=None, route_id=None, agency=None):
        if stop_id is None and route_id is None:
            raise ValueError("Scope connectivity to a stop or route")
        return self._read("""MATCH (a:Agency)-[:OPERATES]->(r:Route)-[:ROUTE_SERVES_STOP]->(s:Stop)
            WHERE ($agency IS NULL OR a.source_id=$agency) AND ($stop IS NULL OR s.source_id=$stop)
              AND ($route IS NULL OR r.source_id=$route)
            RETURN a.canonical_id AS agency,r.canonical_id AS route,s.canonical_id AS stop,
                   r.source_id AS route_id,s.source_id AS stop_id ORDER BY stop_id,route_id""",
            stop=stop_id,route=route_id,agency=agency)

    def scheduled_trips(self, *, stop_id=None, route_id=None, trip_id=None, agency=None,
                        direction=None, service_date=None, route_type=None):
        if stop_id is None and route_id is None and trip_id is None:
            raise ValueError("Supply a stop, route or trip to scope scheduled visits")
        if direction is not None and (type(direction) is not int or direction not in (0,1)):
            raise ValueError("GTFS direction must be 0 or 1")
        active="" if service_date is None else "JOIN active_services(CAST(? AS DATE)) USING (service_id)"
        args=[agency,route_id,route_type,stop_id,direction,trip_id]
        if service_date is not None:
            args.append(service_date)
        return d.rows(self.timetable,f"""SELECT DISTINCT canonical_trip_id,trip_id,route_id,agency_id,
              direction_id,service_id FROM scoped_visits(?,?,?,?,?,?) {active} ORDER BY trip_id""",args)

    def service_on(self, service_id, service_date):
        return bool(d.scalar(self.timetable,"SELECT EXISTS(SELECT 1 FROM active_services(CAST(? AS DATE)) WHERE service_id=?)",
                             [service_date,service_id]))


@contextmanager
def open_grounding(*, release_path=RELEASE, access_path=ACCESS):
    release=load_release(release_path)
    receipt=d.read(access_path)
    with importer.connect(importer.target_settings(DATABASE)) as driver:
        check_driver(driver,release,receipt=receipt)
        with (driver.session(database=DATABASE,default_access_mode=READ_ACCESS) as session,
              d.open_build(importer.BUILD) as timetable):
            yield StaticGrounding(session,timetable,release)

