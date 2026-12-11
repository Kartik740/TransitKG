"""Canonical identity and bounded candidate retrieval on one verified static release."""
from collections import defaultdict
from difflib import SequenceMatcher
import re
import unicodedata

from .extraction.contract import identity
from .feed import canonical

POLICY = "transitkg-grounding-v1.1"
CAP = 16
MAX_BYTES = 4096
ABBREVIATIONS = {"avenue":"av", "ave":"av", "street":"st", "boulevard":"blvd",
                 "road":"rd", "drive":"dr", "west":"w", "east":"e", "north":"n", "south":"s",
                 "and":"at"}
FIELDS = {"AgencyId":"agency", "RouteId":"route", "StopId":"stop"}
LABELS = {"agency":"Agency", "route":"Route", "stop":"Stop", "trip":"Trip"}


def norm(value):
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold().replace("&", " at "))
    return " ".join(ABBREVIATIONS.get(w,w) for w in words)


class Catalog:
    def __init__(self, graph, fingerprint):
        self.graph = graph
        self.release = graph.release_id
        self.fingerprint = fingerprint
        self.queries = {"neo4j":0, "duckdb":0}
        self.entities = {}
        self.ids = {}
        self.names = defaultdict(set)
        self.tokens = defaultdict(set)
        self.labels = defaultdict(set)
        self.codes = defaultdict(set)
        self.train = defaultdict(set)
        self.agencies = defaultdict(set)
        self.routes = defaultdict(set)
        self.parents = {}
        self.trip_routes = {}
        self.trip_checked = set()
        self._load()

    def cypher(self, query, **params):
        self.queries["neo4j"] += 1
        return self.graph._read(query, **params)

    def sql(self, query, params=()):
        self.queries["duckdb"] += 1
        return self.graph.timetable.execute(query, params).fetchall()

    def _load(self):
        for kind in ("agency","route","stop"):
            rows = self.cypher(f"MATCH (n:{LABELS[kind]}) RETURN n.source_id AS id,n.canonical_id AS cid")
            for row in rows:
                self.add(kind, row["id"], row["cid"])
        for src, name in self.sql("SELECT agency_id,agency_name FROM agency"):
            cid = self.ids["agency",src]
            self.entities[cid]["name"] = name
            self.names["agency",norm(name)].add(cid)
            acronym = "".join(word[0] for word in name.split()).lower()
            if len(acronym) >= 3:
                self.names["agency",acronym].add(cid)
        for src, short, name in self.sql("SELECT route_id,route_short_name,route_long_name FROM routes"):
            cid = self.ids["route",src]
            self.entities[cid].update(name=name or short or src, label=short)
            for label in (short,name):
                if label:
                    self.labels[label.casefold()].add(cid)
        for src,name,code,kind in self.sql("SELECT stop_id,stop_name,stop_code,location_type FROM stops"):
            cid = self.ids["stop",src]
            self.entities[cid].update(name=name, public_code=code, location_type=kind)
            if code:
                self.codes[code].add(cid)
            if name:
                n = norm(name)
                self.names["stop",n].add(cid)
                for word in set(n.split()):
                    self.tokens[word].add(n)
        for rel, left, right, index in (
            ("OPERATES","Agency","Route",self.agencies), ("AGENCY_SERVES_STOP","Agency","Stop",self.agencies),
            ("ROUTE_SERVES_STOP","Route","Stop",self.routes)):
            rows = self.cypher(f"MATCH (a:{left})-[:{rel}]->(b:{right}) RETURN a.source_id AS id,b.canonical_id AS cid")
            for row in rows:
                index[row["cid"]].add(row["id"])
        for row in self.cypher("MATCH (s:Stop)-[:PART_OF]->(p:Stop) RETURN s.canonical_id AS child,p.canonical_id AS parent"):
            self.parents[row["child"]] = row["parent"]
        for src, label in self.sql("SELECT trip_id,trip_short_name FROM trips WHERE trip_short_name IS NOT NULL"):
            self.train[label].add(src)

    def add(self, kind, src, cid):
        self.ids[kind,src] = cid
        self.entities[cid] = {"id":cid,"type":kind,"source_id":src}
        return cid

    def load_trips(self, ids):
        pending = sorted(set(ids) - self.trip_checked)
        for start in range(0,len(pending),256):
            batch = pending[start:start+256]
            for row in self.cypher("""UNWIND $ids AS id MATCH (a:Agency)-[:OPERATES]->(r:Route)-[:HAS_TRIP]->(t:Trip {source_id:id})
                RETURN id,t.canonical_id AS cid,r.source_id AS route,a.source_id AS agency""", ids=batch):
                cid = self.add("trip",row["id"],row["cid"])
                self.agencies[cid].add(row["agency"])
                self.trip_routes[cid] = row["route"]
            self.trip_checked.update(batch)

    def structured(self, selector):
        if not isinstance(selector,dict) or set(selector)-FIELDS.keys()-{"Trip","DirectionId"}:
            return decision("UNSUPPORTED_ENTITY_TYPE", "unknown_selector_fields")
        trip = selector.get("Trip",{})
        if not isinstance(trip,dict) or set(trip)-{"TripId","ScheduleRelationship","StartDate","DirectionId","RouteId"}:
            return decision("UNSUPPORTED_ENTITY_TYPE","unknown_trip_fields")
        if "Trip" in selector and ("TripId" not in trip or trip.get("ScheduleRelationship",0) != 0):
            return decision("INSUFFICIENT_CONTEXT","unsupported_trip_descriptor")
        fields = {kind:selector[k] for k,kind in FIELDS.items() if k in selector}
        for k,kind in (("TripId","trip"),("RouteId","route")):
            if k in trip:
                if kind in fields and fields[kind] != trip[k]:
                    return decision("CONFLICTING_EVIDENCE","nested_descriptor_conflict")
                fields[kind] = trip[k]
        if not fields or any(not isinstance(v,str) or not v.strip() for v in fields.values()):
            return decision("INSUFFICIENT_CONTEXT","missing_or_empty_identifier")
        if "trip" in fields:
            self.load_trips([fields["trip"]])
        found = {k:self.ids[k,v] for k,v in fields.items() if (k,v) in self.ids}
        def answer(status,reason):
            return {**decision(status,reason),"identities":found}
        if len(found) != len(fields):
            return answer("NO_MATCH","identifier_absent_from_release")
        agency,route,stop = (fields.get(k) for k in ("agency","route","stop"))
        if agency and any(agency not in self.agencies[cid] for k,cid in found.items() if k != "agency"):
            return answer("CONFLICTING_EVIDENCE","agency_connectivity")
        if stop and route and route not in self.routes[found["stop"]]:
            return answer("CONFLICTING_EVIDENCE","route_stop_connectivity")
        direction = trip.get("DirectionId",selector.get("DirectionId"))
        if "DirectionId" in trip and "DirectionId" in selector and direction != selector["DirectionId"]:
            return answer("CONFLICTING_EVIDENCE","nested_direction_conflict")
        if direction is not None and (type(direction) is not int or direction not in (0,1)):
            return answer("INSUFFICIENT_CONTEXT","invalid_direction")
        date = trip.get("StartDate")
        if "StartDate" in trip:
            from datetime import datetime
            try:
                date = datetime.strptime(date,"%Y%m%d").date().isoformat()
            except (TypeError,ValueError):
                return answer("INSUFFICIENT_CONTEXT","invalid_service_date")
        if direction is not None or trip:
            if not (stop or route or trip):
                return answer("INSUFFICIENT_CONTEXT","unscoped_direction")
            self.queries["duckdb"] += 1
            visits = self.graph.scheduled_trips(agency=agency,stop_id=stop,route_id=route,
                trip_id=fields.get("trip"),direction=direction,service_date=date)
            if not visits:
                return answer("CONFLICTING_EVIDENCE","no_scheduled_visit")
        return answer("EXACT_MATCH","verified_conjunction")

    def lookup(self, kind, value, method, *, agency=None, route=None):
        if not value:
            return decision("INSUFFICIENT_CONTEXT","missing_value")
        if kind not in LABELS:
            return decision("UNSUPPORTED_ENTITY_TYPE","no_static_entity_type")
        if method == "source_id":
            if kind == "trip":
                self.load_trips([value])
            matches = {self.ids.get((kind,value))} - {None}
        elif method == "canonical_id":
            if kind=="trip" and value not in self.entities:
                rows = self.cypher("MATCH (t:Trip {canonical_id:$cid}) RETURN t.source_id AS id",cid=value)
                self.load_trips([r["id"] for r in rows])
            matches = {value} if self.entities.get(value,{}).get("type") == kind else set()
        elif method == "public_code" and kind == "stop":
            matches = self.codes.get(value,set())
        elif method == "route_label" and kind == "route":
            matches = self.labels.get(value.casefold(),set())
        elif method == "train_number" and kind == "trip":
            trips = self.train.get(value,set())
            self.load_trips(trips)
            matches = {self.ids["trip",t] for t in trips if ("trip",t) in self.ids}
        elif method == "name":
            matches = self.names.get((kind,norm(value)),set())
        else:
            return decision("INSUFFICIENT_CONTEXT","unverified_identifier_type")
        eligible = sorted(cid for cid in matches if (not agency or agency in self.agencies[cid] or
                          (kind == "agency" and self.entities[cid]["source_id"] == agency)) and
                          (not route or route in self.routes[cid] or self.trip_routes.get(cid) == route or
                           (kind == "route" and self.entities[cid]["source_id"] == route)))
        if not eligible and matches:
            return decision("CONFLICTING_EVIDENCE","scope_mismatch",sorted(matches))
        if not eligible and method == "name" and kind == "stop":
            return self.fuzzy(value,agency,route)
        if len(eligible) != 1:
            return decision("AMBIGUOUS_MATCH" if eligible else "NO_MATCH",method,eligible)
        status = "EXACT_MATCH" if method in {"canonical_id","source_id","public_code"} else "RESOLVED_WITH_CONTEXT"
        return decision(status,method,eligible,eligible[0])

    def fuzzy(self, value, agency, route):
        query = norm(value)
        tokens = sorted((t for t in set(query.split()) if t in self.tokens),key=lambda t:(len(self.tokens[t]),t))
        pool = set()
        for t in tokens[:3]:
            if len(self.tokens[t]) <= 128:
                pool.update(self.tokens[t])
        ranked = sorted(((-SequenceMatcher(None,query,n).ratio(),n) for n in pool))
        ids = [cid for score,n in ranked[:8] if score <= -.72 for cid in sorted(self.names["stop",n])
               if (not agency or agency in self.agencies[cid]) and (not route or route in self.routes[cid])]
        return decision("INSUFFICIENT_CONTEXT" if ids else "NO_MATCH","lexical_candidates_only",ids[:CAP])

    def context(self, view):
        if set(view)-{"header","description","tts_header","tts_description"}:
            raise ValueError("UNEXPECTED_TEXT_SECTION")
        found = {}
        def include(ids, priority, method):
            for cid in ids:
                found[cid] = min(found.get(cid,(100,"")), (priority,method))
        for entries in view.values():
            for text in entries:
                words = norm(text).split()
                for i in range(len(words)):
                    for end in range(i+1,min(i+14,len(words))+1):
                        phrase = " ".join(words[i:end])
                        include(self.names.get(("agency",phrase),()),2,"agency_name")
                        if end-i >= 2:
                            include(self.names.get(("stop",phrase),()),3,"stop_name")
                for code in re.findall(r"\b(?:RTI|stop\s+(?:ID|code|number)|stop)\s*[:#]?\s*(\d{3,})\b",text,re.I):
                    include(self.codes.get(code,()),0,"public_code_candidate")
                for num in re.findall(r"\btrain\s*#?\s*(\d+)\b",text,re.I):
                    match = self.lookup("trip",num,"train_number")
                    include(match["candidates"],1,"train_number")
                for group in re.findall(r"\b(?:routes?|lines?)(?:\s+affected\s*:)?\s+([0-9]+[A-Za-z]?(?:(?:,\s*(?:and\s+)?|\s+(?:and|&)\s+)(?:[0-9]+[A-Za-z]?|[A-Z]\b))*)",text,re.I):
                    for label in re.split(r",\s*(?:and\s+)?|\s+(?:and|&)\s+",group,flags=re.I):
                        include(self.labels.get(label.casefold(),()),4,"route_label")
        rendered, methods = [], []
        for cid,(rank,method) in sorted(found.items(),key=lambda row:(row[1],row[0])):
            e = self.entities[cid]
            item = {k:e[k] for k in ("id","type","name","label","public_code","location_type") if e.get(k) is not None}
            item["agencies"] = sorted(self.agencies.get(cid,()))
            if cid in self.parents:
                item["parent"] = self.parents[cid]
            if cid in self.trip_routes:
                item["scheduled_route"] = self.trip_routes[cid]
            if len(rendered) >= CAP or len(canonical([*rendered,item]).encode()) > MAX_BYTES:
                break
            rendered.append(item)
            methods.append(method)
        ctx = {"policy":POLICY,"release":self.release,"fingerprint":self.fingerprint,"view_hash":identity("view",view),
               "candidates":rendered,"methods":methods,"retrieved":len(found),"omitted":len(found)-len(rendered)}
        return {**ctx, "digest":identity("static-context",ctx)}


def decision(status, method, candidates=(), selected=None):
    return {"status":status,"method":method,"candidates":list(candidates),"selected":selected}


def ground_mention(catalog, mention, agency=None, route=None, supplied=None, selection=None):
    kind = {"AGENCY":"agency","ROUTE":"route","STOP":"stop","STATION":"stop","TRIP_OR_TRAIN":"trip"}.get(mention["entity_type"])
    if not kind or mention["role"] == "DETOUR_WAYPOINT":
        return decision("UNSUPPORTED_ENTITY_TYPE","textual_location_or_platform")
    identifier = mention.get("reported_identifier")
    method = {"PUBLIC_STOP_CODE":"public_code","ROUTE_LABEL":"route_label","TRAIN_NUMBER":"train_number"}.get(
        mention.get("identifier_type"),"unknown") if identifier else ("route_label" if kind=="route" else "name")
    result = catalog.lookup(kind,identifier or mention["surface"],method,agency=agency,route=route)
    cid = result["selected"]
    if cid and identifier and kind=="stop":
        named = catalog.names.get(("stop",norm(mention["surface"])),set())
        if named and cid not in named:
            return decision("CONFLICTING_EVIDENCE","name_identifier_disagreement",sorted(named|{cid}))
    if cid and kind == "stop" and ((catalog.entities[cid].get("location_type")==1) != (mention["entity_type"]=="STATION")):
        return decision("CONFLICTING_EVIDENCE","location_type_mismatch",result["candidates"])
    if selection and (selection not in catalog.entities or supplied is None or selection not in supplied or cid != selection):
        return decision("CONFLICTING_EVIDENCE","unsupported_candidate_selection",result["candidates"])
    return result
