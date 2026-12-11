"""Build and inspect deterministic Phase 10 alert preprocessing artifacts."""

import argparse
from pathlib import Path
import sqlite3
import time
import tracemalloc

from transitkg._workspace import ROOT
from .archive import ArchiveError
from .collector import DEFAULT_ARCHIVE, dump
from .feed import parse_json
from .preprocessing.corpus import prepare_corpus, read_inputs
from .preprocessing.storage import describe, json_line, load, publish
from .preprocessing.text import model_view


BASELINE = ROOT / "schema/phase10_baseline.json"
OUTPUT = DEFAULT_ARCHIVE.parent / "preprocessed"


def _corpus(archive, baseline, ids, reuse=None):
    document = parse_json(baseline.read_bytes())
    pins = {row["id"]: row for row in document["observations"]}
    inputs = read_inputs(archive, ids, pins)
    context = document["schedule_context"]
    context = context if any(
        (row["acquisition"].get("static_release_context") or {}).get("release_id") == context["release_id"]
        for row in inputs.observations) else None
    tables, statistics, work = prepare_corpus(inputs, reuse)
    tables["statistics"] = [statistics]
    manifest, data = describe(tables, context)
    return manifest, data, work, inputs.archive_observation_count


def build(args):
    measured = args.measure_memory
    if measured:
        tracemalloc.start()
    start, cpu = time.perf_counter(), time.process_time()
    try:
        base, reuse = None, None
        if args.base:
            base, existing = load(args.base)
            reuse = {"records": {row["content_id"]: row for row in existing["records"]},
                     "versions": {row["structural_version"]: row for row in existing["versions"]}}
        ids = None
        if not args.all:
            ids = set(args.observation or ())
            if base:
                ids.update(row["id"] for row in base["inputs"])
            elif not ids:
                ids = {row["id"] for row in parse_json(args.baseline.read_bytes())["observations"]}
        manifest, data, work, available = _corpus(args.archive, args.baseline, ids, reuse)
        if base:
            built = {row["id"]: row for row in manifest["inputs"]}
            if any(built[row["id"]] != row for row in base["inputs"]):
                raise ArchiveError("INCREMENTAL_INPUT_CHANGED")
        location = publish(args.output_root, manifest, data)
        return {"build": str(location), "build_id": manifest["build_id"], "work": work,
                "archive_observations": available, "selected_observations": len(manifest["inputs"]),
                "output_bytes": sum(len(blob) for blob in data.values()) + len(json_line(manifest)),
                "wall_seconds": time.perf_counter() - start, "cpu_seconds": time.process_time() - cpu,
                "peak_python_allocation_bytes": tracemalloc.get_traced_memory()[1] if measured else None}
    finally:
        if measured:
            tracemalloc.stop()


def commands():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE, help="Read-only Phase 9 SQLite path")
    parser.add_argument("--baseline", type=Path, default=BASELINE, help="Observation pin and schedule context")
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("build", help="Build baseline or a selected set, optionally reusing a verified build")
    scope = make.add_mutually_exclusive_group()
    scope.add_argument("--observation", action="append", help="Select by observation ID. Repeat for multiple IDs.")
    scope.add_argument("--all", action="store_true", help="Include all observations visible in one archive read transaction")
    make.add_argument("--base", type=Path, help="Prior build to extend and reuse")
    make.add_argument("--output-root", type=Path, default=OUTPUT)
    make.add_argument("--measure-memory", action="store_true", help="Trace Python allocations, adding measurement overhead")
    for name, help_text in (("verify", "Verify published artifacts"), ("stats", "Read deterministic build statistics"),
                            ("compare", "Read chronological normalized change ledgers"),
                            ("export", "Emit only model-facing natural-language sections as JSON Lines")):
        sub.add_parser(name, help=help_text).add_argument("build", type=Path)
    sub.choices["verify"].add_argument("--with-archive", action="store_true", help="Rebuild in memory from pinned archive evidence")
    sub.choices["compare"].add_argument("--kind", choices=("historical", "live"))
    sub.choices["compare"].add_argument("--pair", nargs=2, metavar=("PREVIOUS", "CURRENT"))
    export = sub.choices["export"]
    export.add_argument("--with-tts", action="store_true")
    export.add_argument("--text-id", help="Return a single input by fingerprint without embedding the fingerprint in model text")
    return parser


def inspect(args):
    manifest, tables = load(args.build)
    if args.command == "verify":
        if args.with_archive:
            rebuilt, _, _, _ = _corpus(args.archive, args.baseline, [row["id"] for row in manifest["inputs"]])
            if rebuilt != manifest:
                raise ValueError("BUILD_DIFFERS_FROM_PINNED_ARCHIVE")
        return {"status": "verified", "build_id": manifest["build_id"], "inputs_rebuilt": args.with_archive,
                "tables": manifest["tables"]}
    if args.command == "stats":
        return tables["statistics"][0]
    if args.command == "compare":
        result = [row for row in tables["comparisons"] if args.kind is None or row["kind"] == args.kind]
        if args.pair:
            result = [row for row in result if [row["previous_observation"], row["current_observation"]] == args.pair]
            if not result:
                raise ValueError("ELIGIBLE_SUCCESSIVE_PAIR_NOT_FOUND")
        return result
    seen = {}
    for record in tables["records"]:
        view = model_view(record["text_sections"], with_tts=args.with_tts)
        if not any(view.values()):
            continue
        key = record["fingerprints"]["text_with_tts" if args.with_tts else "text"]
        if args.text_id is None or args.text_id == key:
            seen[key] = view
    if args.text_id is not None and args.text_id not in seen:
        raise ValueError("MODEL_TEXT_NOT_FOUND")
    for key in sorted(seen):
        print(json_line(seen[key]).decode("ascii"), end="")
    return None


def main(argv=None):
    args = commands().parse_args(argv)
    try:
        result = build(args) if args.command == "build" else inspect(args)
        if result is not None:
            print(dump(result), end="")
        return 0
    except KeyboardInterrupt:
        return 130
    except ArchiveError as exc:
        print(dump({"status": "error", "reason": str(exc)}), end="")
        return 1
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        # Never echo response content or make configuration, input paths or provider IDs model inputs.
        reason = str(exc) if type(exc) is ValueError and str(exc).isupper() else type(exc).__name__
        print(dump({"status": "error", "reason": reason}), end="")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
