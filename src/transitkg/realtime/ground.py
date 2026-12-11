"""Build, inspect and verify local canonical grounding against the pinned static release."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3
import time

from transitkg._workspace import ROOT
from .collector import dump, write_report
from .extract import DEFAULT_ARCHIVE, LIVE_STORE, OUTPUT, PIN, _corpus
from .extraction.contract import identity
from .extraction.store import Store, unpack
from .feed import canonical, parse_json
from .grounding import Catalog, POLICY, ground_mention
from .preprocessing.text import model_view

DB = DEFAULT_ARCHIVE.parent / "grounding.sqlite3"
REPORT = ROOT / "reports/phase12/grounding_execution.json"


class GroundCache:
    def __init__(self, db, release, fingerprint):
        self.db = db
        self.release, self.fingerprint = release,fingerprint
        self.stats = Counter()
        db.executescript("""
            CREATE TABLE IF NOT EXISTS mapping(key TEXT PRIMARY KEY,layer TEXT,dependency TEXT,result TEXT,digest TEXT);
            CREATE TABLE IF NOT EXISTS scope(build TEXT,obs TEXT,entity_index INTEGER,position INTEGER,
                version TEXT,alert TEXT,key TEXT REFERENCES mapping(key),PRIMARY KEY(build,obs,entity_index,position));
            CREATE TABLE IF NOT EXISTS context(build TEXT,text_id TEXT,key TEXT REFERENCES mapping(key),
                PRIMARY KEY(build,text_id));
            CREATE TABLE IF NOT EXISTS mention(request TEXT,attempt INTEGER,event TEXT,local_id TEXT,
                key TEXT REFERENCES mapping(key), impacts TEXT, PRIMARY KEY(request,attempt,event,local_id));
            CREATE TABLE IF NOT EXISTS event_comparison(request TEXT,attempt INTEGER, event TEXT, observation TEXT,
                entity_index INTEGER,evidence TEXT, PRIMARY KEY(request,attempt,event,observation,entity_index));
        """)

    def cached(self, layer, dependency, compute):
        basis = canonical([self.release,self.fingerprint,POLICY,dependency])
        key = identity(layer,basis)
        row = self.db.execute("SELECT result,digest FROM mapping WHERE key=?",(key,)).fetchone()
        if row:
            if identity("mapping",row[0]) != row[1]:
                raise ValueError("GROUND_CACHE_CORRUPT")
            self.stats[layer+"_hits"] += 1
            return key,unpack(row[0])
        value = compute()
        blob = canonical(value)
        self.db.execute("INSERT INTO mapping VALUES(?,?,?,?,?)",(key,layer,basis,blob,identity("mapping",blob)))
        self.stats[layer+"_misses"] += 1
        return key,value


def context_for(text_id, build, path=DB):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        row = db.execute("SELECT m.result,m.digest FROM context c JOIN mapping m ON m.key=c.key WHERE build=? AND text_id=?",
                         (build,text_id)).fetchone()
        if not row or identity("mapping",row[0]) != row[1]:
            raise ValueError("VERIFIED_GROUNDING_CONTEXT_REQUIRED")
        ctx = unpack(row[0])
        release = parse_json((ROOT/"reports/phase8/static_release_manifest.json").read_bytes())
        if ctx["release"]!=release["release_id"] or ctx["fingerprint"]!=release["identity"]["static_fingerprint"]:
            raise ValueError("GROUND_CONTEXT_RELEASE_MISMATCH")
        return ctx


def structured(corpus, catalog, cache):
    tables = corpus.tables
    build = corpus.manifest["build_id"]
    records = {x["content_id"]:x for x in tables["records"]}
    versions = {x["structural_version"]:x for x in tables["versions"]}
    unique = {}
    counts, by_agency, shapes, exact, duplicates = Counter(),defaultdict(Counter),defaultdict(Counter),defaultdict(set),0
    for occ in tables["occurrences"]:
        v = versions[occ["structural_version"]]
        groups = records[v["content_id"]]["selectors"]["groups"]
        order = v["source_array_positions"].get("InformedEntity",[])
        duplicates += len(order)-len(set(order))
        for pos,group in enumerate(order):
            raw = groups[group]["raw"]
            token = canonical(raw)
            if token not in unique:
                unique[token] = cache.cached("structured",raw,lambda:catalog.structured(raw))
            key, result = unique[token]
            state = result["status"]
            counts[state] += 1
            by_agency[raw.get("AgencyId","(absent)")][state] += 1
            shapes["+".join(sorted(raw))][state] += 1
            for kind,cid in result.get("identities",{}).items():
                exact[kind].add(cid)
            cache.db.execute("INSERT OR REPLACE INTO scope VALUES(?,?,?,?,?,?,?)",(build,occ["observation_id"],
                occ["entity_index"],pos,v["structural_version"],v["alert_id"],key))
    return {"occurrences":sum(counts.values()),"distinct_tuples":len(unique),"duplicate_positions_within_alert":duplicates,
            "occurrence_states":dict(counts),"tuple_states":dict(Counter(v["status"] for _,v in unique.values())),
            "by_agency":dict(by_agency),"by_selector_shape":dict(shapes),"distinct_identifiers_found":{k:len(v) for k,v in exact.items()},
            "unresolved_tuples":[{"selector":unpack(k),"result":v} for k,(_,v) in unique.items() if v["status"]!="EXACT_MATCH"]}


def compare(scopes, grounded):
    """Compare affected entities only within the same event and source occurrence."""
    structured_ids = {cid for s in scopes if s["status"]=="EXACT_MATCH"
                      for k,cid in s["identities"].items() if k!="agency"}
    broad = any(s.get("status")=="EXACT_MATCH" and set(s["identities"])=={"agency"} for s in scopes)
    affected = {r["selected"] for role,r in grounded if role=="AFFECTED" and r["selected"]}
    alternatives = {r["selected"] for role,r in grounded if role in ("ALTERNATIVE_BOARDING","TEMPORARY_REPLACEMENT")
                    and r["selected"]}
    common = structured_ids & affected
    if common:
        status = "AGREEMENT" if affected==structured_ids else "PARTIAL_AGREEMENT"
    elif affected and broad:
        status = "BROAD_STRUCTURED_NARROW_TEXT"
    elif affected and structured_ids:
        status = "DISJOINT_EVIDENCE"
    else:
        status = "TEXT_ONLY" if affected else "STRUCTURED_ONLY" if structured_ids else "INSUFFICIENT_CONTEXT"
    return {"status":status,"agreement":sorted(common),"text_only":sorted(affected-structured_ids),
            "structured_only":sorted(structured_ids-affected),"alternative_boarding":sorted(alternatives),
            "unresolved_mentions":sum(r["selected"] is None for _,r in grounded),
            "structured_scopes":scopes}


def mentions(catalog, cache, store_path, attempt_id=None):
    counts = Counter()
    with Store(store_path,create=False) as store:
        store.verify()
        for row in store.results():
            if row["outcome"] != "CANDIDATE" or attempt_id is not None and row["attempt_id"]!=attempt_id:
                continue
            for event in row["result"]["validation"]["candidate"]["events"]:
                grounded = []
                for m in event["mentions"]:
                    impacts = [i for i,imp in enumerate(event["impacts"]) if m["id"] in imp["mentions"]]
                    # Use only an operator in the same impact, or a single explicit event operator without impacts.
                    peers = {mid for i in impacts for mid in event["impacts"][i]["mentions"]}
                    operators = [p for p in event["mentions"] if p["role"]=="OPERATOR" and p["entity_type"]=="AGENCY"
                                 and (p["id"] in peers or not event["impacts"])]
                    aids = {ground_mention(catalog,p)["selected"] for p in operators}
                    agency = catalog.entities[next(iter(aids))]["source_id"] if len(aids)==1 and None not in aids else None
                    routes = [p for p in event["mentions"] if p["entity_type"]=="ROUTE" and p["id"] in peers]
                    route_ids = {ground_mention(catalog,p,agency)["selected"] for p in routes}
                    route = catalog.entities[next(iter(route_ids))]["source_id"] if len(route_ids)==1 and None not in route_ids else None
                    applied_route = route if m["entity_type"] in ("STOP","STATION","TRIP_OR_TRAIN") and len(impacts)==1 else None
                    dep = {"mention":m,"agency":agency,"route":applied_route}
                    key,result = cache.cached("mention",dep,lambda:ground_mention(catalog,m,agency,applied_route))
                    cache.db.execute("INSERT OR REPLACE INTO mention VALUES(?,?,?,?,?,?)",(row["cache_key"],
                        row["attempt_id"],event["id"],m["id"],key,canonical(impacts)))
                    counts[result["status"]] += 1
                    grounded.append((m["id"],m["role"],result))
                for link, in store.db.execute("SELECT source FROM association WHERE attempt_id=?",(row["attempt_id"],)):
                    src = unpack(link)
                    scopes = [unpack(s[0]) for s in cache.db.execute("""SELECT result FROM scope JOIN mapping USING(key)
                        WHERE build=? AND obs=? AND entity_index=? ORDER BY position""",
                        (src["build"],src["observation_id"],src["entity_index"]))]
                    comparison = compare(scopes,[(role,r) for _,role,r in grounded])
                    comparison["impacts"] = [{"impact_index":i,"local_mentions":imp["mentions"],
                        "comparison":compare(scopes,[(role,r) for mid,role,r in grounded if mid in imp["mentions"]])}
                        for i,imp in enumerate(event["impacts"])]
                    cache.db.execute("INSERT OR REPLACE INTO event_comparison VALUES(?,?,?,?,?,?)",(row["cache_key"],row["attempt_id"],event["id"],
                        src["observation_id"],src["entity_index"],canonical(comparison)))
    return dict(counts)


def build(args):
    from transitkg.graph.static_grounding import open_grounding
    from transitkg.validation.static_release import load_release, RELEASE
    from transitkg.validation.alert_static_cases import run_cases
    started = time.perf_counter()
    corpus = _corpus(args)
    release = load_release(RELEASE)
    with open_grounding() as graph, closing(sqlite3.connect(args.cache)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        catalog = Catalog(graph,release["identity"]["static_fingerprint"])
        cache = GroundCache(db,catalog.release,catalog.fingerprint)
        t0 = time.perf_counter()
        with db:
            scopes = structured(corpus,catalog,cache)
            t1 = time.perf_counter()
            contexts = []
            for sample in corpus.select():
                view = model_view(sample.sections)
                key,ctx = cache.cached("context",view,lambda:catalog.context(view))
                db.execute("INSERT OR REPLACE INTO context VALUES(?,?,?)",(corpus.manifest["build_id"],sample.text_id,key))
                contexts.append({"text_id":sample.text_id,"candidates":len(ctx["candidates"]),"omitted":ctx["omitted"],
                                 "bytes":len(canonical(ctx["candidates"]).encode()),"digest":ctx["digest"]})
            t2 = time.perf_counter()
            results = mentions(catalog,cache,args.store,args.attempt)
        regressions = run_cases(release,graph.session)
        role_checks = {}
        for code,role in (("63919","ALTERNATIVE_BOARDING"),("63920","AFFECTED"),("60601","AFFECTED"),("60602","ALTERNATIVE_BOARDING")):
            match = catalog.lookup("stop",code,"public_code",agency="SC")
            role_checks[code] = {"role_from_development_review":role,"lookup":match,
                                 "public_stop":catalog.entities.get(match["selected"])}
        template = catalog.lookup("trip","143","train_number",agency="CT")
        train_scope = catalog.structured({"AgencyId":"CT","StopId":"70261","Trip":{"TripId":"CT:143"}})
        boarding_cid = catalog.ids["stop","70261"]
        boarding = catalog.entities[boarding_cid]
        trip_attributes = catalog.sql("SELECT trip_short_name,trip_headsign,direction_id FROM trips WHERE trip_id=?",["CT:143"])
        stop_attributes = catalog.sql("SELECT platform_code FROM stops WHERE stop_id=?",["70261"])
        case_checks = {"manual_public_code_checks":role_checks,"train_143_scoped_to_caltrain":template,
                       "train_143_without_operator":catalog.lookup("trip","143","train_number"),
                       "caltrain_boarding":{"scope":train_scope,"stop":boarding,"parent":catalog.parents.get(boarding_cid),
                          "trip_attributes":[dict(zip(("number","headsign","direction_id"),r)) for r in trip_attributes],
                          "scheduled_platform_code":stop_attributes[0][0],"operating_instance":None},
                       "named_stop_55660_or_52227":catalog.lookup("stop","San Pablo Ave at West Grand Ave","name",agency="AC"),
                       "tilden_route_labels":{s:catalog.lookup("route",s,"route_label",agency="AC") for s in ("19","51A","663","O")}}
        report = {"policy":POLICY,"release":catalog.release,"fingerprint":catalog.fingerprint,
                  "build":corpus.manifest["build_id"],"structured":scopes,"contexts":contexts,"mention_states":results,
                  "regressions":regressions,"case_checks":case_checks,"cache":dict(cache.stats),"catalog_queries":catalog.queries,
                  "seconds":{"structured":t1-t0,"contexts":t2-t1,"total":time.perf_counter()-started},
                  "database_bytes":args.cache.stat().st_size}
        try:
            import psutil
            memory = psutil.Process().memory_info()
            report["process_memory_bytes"] = {"rss_at_end":memory.rss,"peak_working_set":getattr(memory,"peak_wset",None)}
        except ImportError:
            report["process_memory_bytes"] = None
    write_report(args.report,report)
    return {"report":str(args.report),"occurrences":scopes["occurrences"],"cache":report["cache"]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache",type=Path,default=DB)
    p.add_argument("--store",type=Path,default=LIVE_STORE)
    p.add_argument("--archive",type=Path,default=DEFAULT_ARCHIVE)
    p.add_argument("--build",type=Path)
    sub = p.add_subparsers(dest="command",required=True)
    batch = sub.add_parser("build")
    batch.add_argument("--report",type=Path,default=REPORT)
    batch.add_argument("--attempt",type=int)
    sub.add_parser("context").add_argument("text_id")
    for name in ("stats","verify"):
        sub.add_parser(name)
    sub.add_parser("export").add_argument("--layer",choices=("structured","mention","comparison"),default="structured")
    args = p.parse_args(argv)
    if args.command=="build":
        result = build(args)
    elif args.command=="context":
        pin = parse_json(PIN.read_bytes())["manifest"]["build_id"]
        result = context_for(args.text_id,args.build.name if args.build else pin,args.cache)
    else:
        with closing(sqlite3.connect(args.cache.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            if args.command=="export":
                if args.layer=="mention":
                    for req,attempt,event,local,impacts,basis,result in db.execute("""SELECT request,attempt,event,
                            local_id,impacts,dependency,result FROM mention JOIN mapping USING(key) ORDER BY 1,2,3,4"""):
                        [release,fingerprint,policy,dependency] = unpack(basis)
                        print(canonical({"request":req,"attempt":attempt,"event":event,"mention_id":local,
                            "impact_indices":unpack(impacts),"release":release,"fingerprint":fingerprint,
                            "policy":policy,"dependency":dependency,"resolution":unpack(result)}))
                    return 0
                if args.layer=="comparison":
                    for req,attempt,event,obs,idx,result in db.execute("SELECT * FROM event_comparison ORDER BY 1,2,3,4,5"):
                        print(canonical({"request":req,"attempt":attempt,"event":event,"observation":obs,"entity_index":idx,
                                         "comparison":unpack(result)}))
                    return 0
                for row in db.execute("SELECT obs,entity_index,position,version,alert,dependency,result FROM scope JOIN mapping USING(key) ORDER BY obs,entity_index,position"):
                    print(canonical(dict(zip(("observation","index","position","version","alert","dependency","resolution"),[*row[:5],unpack(row[5]),unpack(row[6])]))))
                return 0
            if args.command=="verify":
                from jsonschema import Draft202012Validator
                schema = parse_json((ROOT/"schema/canonical_grounding_v1.json").read_bytes())
                validator = Draft202012Validator(schema)
                if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok" or db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("GROUND_CACHE_CORRUPT")
                for key,layer,basis,blob,digest in db.execute("SELECT * FROM mapping"):
                    if identity(layer,basis)!=key or identity("mapping",blob)!=digest:
                        raise ValueError("GROUND_CACHE_CORRUPT")
                    value = unpack(blob)
                    if layer in {"structured","mention"}:
                        validator.validate(value)
                        if value["selected"] is not None and value["selected"] not in value["candidates"]:
                            raise ValueError("GROUND_SELECTION_OUTSIDE_CANDIDATES")
                    elif layer=="context":
                        checksum = value.pop("digest")
                        if identity("static-context",value)!=checksum:
                            raise ValueError("GROUND_CONTEXT_CORRUPT")
                corpus = _corpus(args)
                records = {r["content_id"]:r for r in corpus.tables["records"]}
                versions = {v["structural_version"]:v for v in corpus.tables["versions"]}
                expected = {}
                for occ in corpus.tables["occurrences"]:
                    version = versions[occ["structural_version"]]
                    groups = records[version["content_id"]]["selectors"]["groups"]
                    for pos,g in enumerate(version["source_array_positions"].get("InformedEntity",[])):
                        expected[occ["observation_id"],occ["entity_index"],pos] = (
                            version["alert_id"],version["structural_version"],groups[g]["raw"])
                for obs,idx,pos,alert,version,basis in db.execute("""SELECT obs,entity_index,position,alert,
                    version,dependency FROM scope JOIN mapping USING(key) WHERE build=?""",(corpus.manifest["build_id"],)):
                    if expected.pop((obs,idx,pos),None)!=(alert,version,unpack(basis)[3]):
                        raise ValueError("GROUND_SCOPE_ASSOCIATION_MISMATCH")
                if expected:
                    raise ValueError("GROUND_SCOPE_ASSOCIATION_MISSING")
                for sample in corpus.select():
                    ctx = context_for(sample.text_id,corpus.manifest["build_id"],args.cache)
                    if ctx["view_hash"]!=identity("view",model_view(sample.sections)) or ctx["policy"]!=POLICY:
                        raise ValueError("GROUND_CONTEXT_ASSOCIATION_MISMATCH")
            result = dict(db.execute("SELECT layer,count(*) FROM mapping GROUP BY layer"))
    print(dump(result),end="")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
