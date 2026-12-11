"""Plan, execute and replay bounded evidence-backed alert extraction."""

import argparse
from pathlib import Path
import sqlite3

from transitkg._workspace import ROOT
from .archive import ArchiveError
from .collector import DEFAULT_ARCHIVE, dump
from .feed import canonical, parse_json, sha
from .http511 import CredentialError
from .preprocess import OUTPUT
from .preprocessing.storage import json_line
from .extraction.contract import CONDITIONS, FUTURE_GROUNDING, MODEL, VERSION, identity, prepare
from .extraction.provider import KEY_SLOTS, Gemini, MockProvider
from .extraction.credentials import Projects, inspect_slots
from .extraction.runner import Limits, run
from .extraction.source import Corpus, Sample
from .extraction.store import Store, unpack


PIN = ROOT / "reports/phase10/preprocessing_execution.json"
DEVELOPMENT = ROOT / "schema/phase11_development.json"
LIVE_STORE = DEFAULT_ARCHIVE.parent / "extraction.sqlite3"
MOCK_STORE = DEFAULT_ARCHIVE.parent / "extraction_mock.sqlite3"
SMOKE = Sample("synthetic-smoke-v1", {
    "header":["Cedar Square Stop closed"], "description":[
        "Due to construction, Cedar Square Stop is closed immediately until further notice. Board at Pine Library Stop instead."],
    "tts_header":[], "tts_description":[]})


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path)
    cli.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    cli.add_argument("--store", type=Path)
    cli.add_argument("--project-config",type=Path,help="Nonsecret verified project profiles and evidence receipts")
    cli.add_argument("--key-slot", type=int, choices=tuple(KEY_SLOTS), default=1,
                     help="Select a configured credential for this invocation. Quota and cache remain shared.")
    subs = cli.add_subparsers(dest="command", required=True)
    for name in ("credentials","probe", "corpus", "verify", "stats", "export", "cache"):
        item = subs.add_parser(name)
        if name in {"stats", "export"}:
            item.add_argument("--run-id")
    for name in ("plan", "run"):
        p = subs.add_parser(name)
        p.add_argument("--condition", choices=(*CONDITIONS,*FUTURE_GROUNDING,"both","all"), default="both")
        p.add_argument("--provider", choices=("gemini","mock"), default="gemini")
        selection = p.add_mutually_exclusive_group()
        selection.add_argument("--text-id", action="append")
        selection.add_argument("--development", action="store_true")
        selection.add_argument("--smoke", action="store_true")
        p.add_argument("--tts", action="store_true")
        p.add_argument("--epoch", default="phase11-development-v1")
        p.add_argument("--model-revision")
        p.add_argument("--max-output-tokens", type=int, default=3072)
        p.add_argument("--thinking", choices=("LOW","MEDIUM","HIGH","XHIGH"), default="LOW")
        if name == "run":
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--force", action="store_true")
            mode.add_argument("--replay-only", action="store_true")
            p.add_argument("--confirmed-free-project", action="store_true")
            p.add_argument("--auth-fallback", action="store_true",
                           help="Try configured backup credentials after explicit authentication rejection only. Confirm Free tier for all selected accounts.")
            p.add_argument("--511-authorization", dest="data_authorization", type=Path)
            p.add_argument("--static-transfer-covered",action="store_true",
                           help="The supplied written authorization covers static GTFS under the applicable Gemini terms.")
            for field, option, kind in (("requests","max-requests",int), ("attempts","max-attempts",int),
                ("rpm","rpm",int), ("tpm","tpm",int), ("rpd","rpd",int), ("tokens","max-tokens",int),
                ("duration","duration",float), ("timeout","timeout",float), ("retries","retries",int),
                ("workers","workers",int), ("max_cost_usd","max-cost-usd",float)):
                p.add_argument("--"+option, dest=field, type=kind, default=getattr(Limits,field))
    return cli


def _corpus(args, with_tts=False):
    anchor = parse_json(PIN.read_bytes())
    build = args.build or OUTPUT / anchor["manifest"]["build_id"]
    corpus = Corpus(build, args.archive, with_tts)
    if args.build is None and corpus.manifest["build_id"] != anchor["manifest"]["build_id"]:
        raise ValueError("WRONG_PREPROCESSING_BASELINE")
    return corpus


def workload(args):
    if args.smoke:
        samples, manifest = [SMOKE], None
    else:
        corpus = _corpus(args, args.tts)
        manifest = corpus.manifest["build_id"]
        selection = args.text_id
        if args.development:
            if args.tts:
                raise ValueError("DEVELOPMENT_SELECTION_PINNED_TO_DEFAULT_TEXT")
            selection = [item["text_id"] for item in parse_json(DEVELOPMENT.read_bytes())["paired_samples"]]
        samples = corpus.select(selection)
    from .ground import context_for
    conditions = (*CONDITIONS,*FUTURE_GROUNDING) if args.condition=="all" else CONDITIONS if args.condition=="both" else (args.condition,)
    work = [(sample, prepare(sample.sections, condition, provider=args.provider, model_revision=args.model_revision,
                              epoch=args.epoch, with_tts=args.tts, max_output=args.max_output_tokens,
                              thinking=args.thinking,grounding=context_for(sample.text_id,manifest)
                              if condition in FUTURE_GROUNDING else None))
            for sample in samples for condition in conditions]
    return work, manifest


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command=="credentials":
            _,status = inspect_slots()
            profiles = Projects(args.project_config)
            slots = {str(s):{"status":v,"project":profiles.project(s),"recorded_restriction":None,
                             "cooldown_until_unix":None} for s,v in status.items()}
            path = args.store or LIVE_STORE
            if path.is_file():
                with Store(path,create=False) as store:
                    allocated = store.db.execute("SELECT 1 FROM sqlite_master WHERE name='allocation'").fetchone()
                    if allocated:
                        for slot in status:
                            project = profiles.project(slot)
                            slots[str(slot)]["recorded_restriction"] = store.restriction(slot,project)
                            until, = store.db.execute("""SELECT max(retry_until) FROM attempt LEFT JOIN allocation
                                ON attempt_id=id WHERE provider='gemini' AND (project IS NULL OR project='shared'
                                OR project=? OR ?=0 OR ?='shared')""",(project,int(profiles.distribute),project)).fetchone()
                            slots[str(slot)]["cooldown_until_unix"] = until
            print(dump({"slots":slots,
                        "verified_projects":profiles.projects,"independent_capacity":profiles.distribute}),end="")
            return 0
        if args.command == "probe":
            keys,states = inspect_slots()
            if args.key_slot not in keys:
                raise CredentialError(states[args.key_slot])
            response = Gemini(keys[args.key_slot],slot=args.key_slot).model_info()
            print(dump({"outcome":response.outcome, "metadata":response.metadata, "generation_attempts":0}), end="")
            return int(response.outcome != "MODEL_METADATA")
        if args.command == "corpus":
            corpus = _corpus(args)
            stats = corpus.tables["statistics"][0]
            print(dump({"build_id":corpus.manifest["build_id"], "default_text_inputs":len(corpus.samples),
                        "table_counts":{key:len(rows) for key,rows in corpus.tables.items()},
                        "streams":stats["streams"], "cross_stream_overlap":stats["cross_stream_overlap"]}), end="")
            return 0
        if args.command in {"plan","run"}:
            work, build = workload(args)
            if args.command == "plan":
                plan = {"build_id":build, "model":MODEL, "extraction_version":VERSION, "requests":len(work),
                        "generation_attempts":0,
                        "input_token_reservation_proxy_total":sum(r.input_reservation for _,r in work),
                        "max_output_tokens_total":len(work)*args.max_output_tokens,
                        "items":[{"text_id":s.text_id, "condition":r.config["condition"],"cache_key":r.key,
                                  "source_associations":len(s.sources)} for s,r in work]}
                print(dump(plan), end="")
                return 0
            limits = Limits(**{field:getattr(args,field) for field in Limits.__dataclass_fields__})
            path = args.store or (LIVE_STORE if args.provider == "gemini" else MOCK_STORE)
            approval = None
            if args.provider == "gemini" and not args.replay_only:
                if path.resolve() != LIVE_STORE.resolve():
                    raise ValueError("USE_SHARED_LIVE_QUOTA_STORE")
                if not args.confirmed_free_project:
                    raise ValueError("FREE_PROJECT_CONFIRMATION_REQUIRED")
                if limits.attempts > 40 or limits.requests > 32:
                    raise ValueError("PHASE12_PILOT_CAP_EXCEEDED")
                if not args.smoke:
                    allowed = {item["text_id"] for item in parse_json(DEVELOPMENT.read_bytes())["paired_samples"]}
                    if any(s.text_id not in allowed and not all(
                            src["alert_id"] in {"SC_RTA:15929907","SC_RTA:15931405"} for src in s.sources)
                            for s,_ in work):
                        raise ValueError("LIVE_WORKLOAD_OUTSIDE_DEVELOPMENT_PILOT")
                    if any(r.config["grounding_context"] for _,r in work) and not args.static_transfer_covered:
                        raise ValueError("WRITTEN_STATIC_TRANSFER_SCOPE_REQUIRED")
                    if not args.data_authorization or not args.data_authorization.is_file():
                        raise ValueError("ARCHIVED_511_DATA_USE_CONFIRMATION_REQUIRED")
                    data = args.data_authorization.read_bytes()
                    if not data.strip():
                        raise ValueError("ARCHIVED_511_DATA_USE_CONFIRMATION_REQUIRED")
                    approval = sha(data)
                keys,status = inspect_slots()
                if args.key_slot not in keys:
                    raise ValueError(status[args.key_slot])
                profiles = Projects(args.project_config)
                backups = [(s,k) for s,k in keys.items() if s!=args.key_slot and (args.auth_fallback or profiles.distribute)]
                provider = Gemini(keys[args.key_slot],slot=args.key_slot,backups=backups,projects=profiles,
                                  auth_fallback=args.auth_fallback)
            else:
                provider = MockProvider()
            with Store(path) as store:
                authorization = {"document_sha256":approval,"static_transfer_covered":args.static_transfer_covered,
                                 "project_config_sha256":sha(args.project_config.read_bytes()) if args.project_config else None} if approval else None
                receipt = run(store, work, provider, limits, force=args.force, replay_only=args.replay_only,
                              authorization=authorization)
            receipt.update(build_id=build, data_authorization_sha256=approval, provider=args.provider)
            print(dump(receipt), end="")
            return int(receipt["status"] != "FINISHED" or
                       receipt["candidates"] + receipt["cache_hits"] < len(work))
        path = args.store or LIVE_STORE
        with Store(path, create=False) as store:
            if args.command == "verify":
                store.verify()
                print(dump({"status":"verified"}), end="")
            elif args.command == "stats":
                print(dump(store.statistics(args.run_id)), end="")
            elif args.command == "cache":
                print(dump({"eligible_entries":store.db.execute("SELECT count(*) FROM cache").fetchone()[0]}), end="")
            else:
                for row in store.results(args.run_id):
                    sources = store.db.execute("SELECT source FROM association WHERE attempt_id=? ORDER BY source_key",
                                               (row["attempt_id"],))
                    row["source_associations"] = [unpack(item[0]) for item in sources]
                    print(json_line(row).decode("ascii"), end="")
        return 0
    except KeyboardInterrupt:
        return 130
    except (ArchiveError, CredentialError) as exc:
        print(dump({"status":"error","reason":str(exc)}), end="")
        return 1
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        reason = str(exc) if type(exc) is ValueError and str(exc).isupper() else type(exc).__name__
        print(dump({"status":"error","reason":reason}), end="")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
