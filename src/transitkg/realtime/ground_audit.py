"""Reconstruct paired requests and verify protected evidence without calling Gemini."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from transitkg._workspace import ROOT
from .collector import DEFAULT_ARCHIVE, write_report
from .extract import DEVELOPMENT, LIVE_STORE, _corpus
from .extraction.contract import CONDITIONS, FUTURE_GROUNDING, GUIDANCE, prepare
from .extraction.store import Store
from .feed import canonical, parse_json, sha
from .ground import DB, compare, context_for


def read(file):
    return parse_json((ROOT/file).read_bytes())


def audit():
    corpus = _corpus(SimpleNamespace(build=None,archive=DEFAULT_ARCHIVE))
    build = corpus.manifest["build_id"]
    baseline = read("reports/phase11/preprocessing_invariance_report.json")
    if sha(DEFAULT_ARCHIVE.read_bytes())!=baseline["archive_sha256"] or corpus.manifest["tables"]!=baseline["all_seven_table_checksums"]:
        raise ValueError("ARCHIVE_OR_PREPROCESSING_CHANGED")
    pairs = parse_json(DEVELOPMENT.read_bytes())["paired_samples"]
    # Separately reviewed reference targets. Used only after context generation.
    targets = {"AC_San Pablo Ave. at West Grand Ave. Stop Closed":[("stop:55660",False)],
               "AC_ San Pablo Ave. at 32nd St.":[("stop:50632",True)],
               "AC_13th St. at Dunn Ave. Stop Move":[("stop:53368",False)],
               "SC_RTA:15371678":[("stop:63920",True),("stop:63919",True)],
               "CT_850e9a71-1096-461f-9b0f-20d71eda224d":[("trip:CT%3A143",False)]}
    ranks = []
    text_for_version, keysets, pilot = {},{},[]
    counts = Counter()
    archive_receipts = read("reports/phase11/live_pilot_report.json")["results"]
    with Store(LIVE_STORE,create=False) as store:
        store.verify()
        saved = list(store.results())
        if canonical(saved[:len(archive_receipts)])!=canonical(archive_receipts):
            raise ValueError("PHASE11_RECEIPT_CHANGED")
        for sample in corpus.select():
            ctx = context_for(sample.text_id,build)
            requests = [prepare(sample.sections,c,model_revision="3.0",grounding=ctx if c in FUTURE_GROUNDING else None)
                        for c in (*CONDITIONS,*FUTURE_GROUNDING)]
            a,b,c,d = requests
            if not (a.input_text==b.input_text and c.input_text==d.input_text and a.system==c.system
                    and b.system==d.system==a.system+GUIDANCE and a.schema==b.schema==c.schema==d.schema
                    and len({r.key for r in requests})==4 and parse_json(c.input_text.encode())["alert_text"]==a.view):
                raise ValueError("CONDITION_ISOLATION_FAILURE")
            for s in sample.sources:
                text_for_version[s["structural_version"]] = sample.text_id
            keysets[sample.text_id] = [r.key for r in requests]
            for r in requests:
                counts[r.config["condition"]] += 1
            if any(p["text_id"]==sample.text_id for p in pairs):
                label = next(p["representative_alert"] for p in pairs if p["text_id"]==sample.text_id)
                ids = [v["id"] for v in ctx["candidates"]]
                for suffix,unique in targets.get(label,[]):
                    cid = "511-sf-bay-regional:"+suffix
                    ranks.append({"alert":label,"reference":cid,"text_identifies_unique_target":unique,
                                  "position_in_rendered_context":ids.index(cid)+1 if cid in ids else None})
                pilot.append({"text_id":sample.text_id,"source_alerts":sorted({s["alert_id"] for s in sample.sources}),
                    "context_size":len(ctx["candidates"]),"omitted":ctx["omitted"],"context_sha":ctx["digest"],
                    "requests":[{"condition":r.config["condition"],"key":r.key,"cache_hit":bool(store.cache(r.key)),
                                 "input_byte_reservation":r.input_reservation} for r in requests]})
        stats = store.statistics()
    ordered = []
    for comp in corpus.tables["comparisons"]:
        for row in comp["ledger"]:
            if row["normalized_classification"]=="ORDERING_ONLY":
                previous,current = [text_for_version[row[k]["version"]] for k in ("previous_hashes","current_hashes")]
                if keysets[previous]!=keysets[current]:
                    raise ValueError("ORDER_ONLY_REQUEST_CHANGED")
                ordered.append({"alert":row["alert_id"],"text_id":current})
    cottle = [{"text_id":s.text_id,"alert_ids":sorted({v["alert_id"] for v in s.sources})}
              for s in corpus.select() if any("Cottle Escalator A" in h for h in s.sections["header"])]
    cases = []
    public_codes = read("reports/phase12/grounding_execution.json")["case_checks"]["manual_public_code_checks"]
    with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for s in corpus.select():
            for src in s.sources:
                alert = src["alert_id"]
                if not (alert in {"SC_RTA:15489961","SC_RTA:15371678","SF_16976","SF_16815","CC_BR 8 Stop Closed",
                                  "SC_RTA:15894026","SF_16957","SC_RTA:15696937","CT_850e9a71-1096-461f-9b0f-20d71eda224d"}
                        or "Tilden Way" in alert or "Mission Blvd." in alert):
                    continue
                rows = db.execute("""SELECT dependency,result FROM scope JOIN mapping USING(key) WHERE build=?
                    AND obs=? AND entity_index=? ORDER BY position""",(build,src["observation_id"],src["entity_index"])).fetchall()
                pairs_raw = [(parse_json(b.encode())[3],parse_json(v.encode())) for b,v in rows]
                case = {"alert":alert,"observation":src["observation_id"],"structural_version":src["structural_version"],
                    "text_id":s.text_id,"selector_count":len(rows),"states":dict(Counter(v["status"] for _,v in pairs_raw)),
                    "small_scope_tuples":[r for r,_ in pairs_raw] if len(rows)<=6 else None}
                codes = {"SC_RTA:15489961":("60601","60602"),"SC_RTA:15371678":("63920","63919")}.get(alert)
                if codes:
                    affected,alternative = codes
                    loc = public_codes[alternative]["public_stop"]["name"]
                    phrases = [f"(RTI: {affected}) will be closed",f"Closest Bus Stop Location: {loc} (RTI: {alternative})"]
                    if not all(any(q in text for text in s.sections["description"]) for q in phrases):
                        raise ValueError("REVIEWED_TEXT_CHANGED")
                    case["manually_reviewed_quotes"] = phrases
                    case["manual_scope_comparison"] = compare([v for _,v in pairs_raw],[
                        ("AFFECTED",public_codes[affected]["lookup"]),("ALTERNATIVE_BOARDING",public_codes[alternative]["lookup"])])
                cases.append(case)
    unique_ranks = [r["position_in_rendered_context"] for r in ranks if r["text_identifies_unique_target"]]
    return {"build":build,"archive_sha256":baseline["archive_sha256"],"original_receipts":len(corpus.tables["observations"]),
            "phase10_artifacts_verified":len(corpus.manifest["tables"]),"phase11_receipts_verified":len(archive_receipts),
            "source_groups_development_only":len(corpus.tables["leakage_groups"]),"planned":dict(counts),
            "total_planned":sum(counts.values()),"pilot":pilot,"ordering_only":ordered,"cottle":cottle,
            "retrieval_review":{"ranks":ranks,"retrieved":sum(bool(r["position_in_rendered_context"]) for r in ranks),
                "denominator":len(ranks),"unique_target_denominator":len(unique_ranks),
                "first_position_count":unique_ranks.count(1),"mean_reciprocal_position_unique_subset":
                    sum(1/v for v in unique_ranks if v)/len(unique_ranks)},
            "live_store_statistics_including_original_smoke":stats,"cases":cases}


if __name__=="__main__":
    write_report(ROOT/"reports/phase12/experimental_audit.json",audit())
