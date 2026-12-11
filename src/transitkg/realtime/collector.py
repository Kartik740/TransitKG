"""TransitKG Phase 9 acquisition, replay, comparison, and archive verification."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from transitkg._workspace import ROOT
from .archive import Archive, ArchiveError, ELIGIBLE
from .feed import CONTRACT, canonical, sha
from .http511 import CredentialError, Transport, load_key
from .polling import Settings, collect
from .research import corpus_statistics, timeline, workload


STATE = ROOT / "data/realtime"
DEFAULT_ARCHIVE = STATE / "collection.sqlite3"


def dump(data):
    try:
        return json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False) + "\n"
    except TypeError:
        return canonical(data) + "\n"


def write_report(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", newline="\n", dir=path.parent,
                                         prefix=".phase9-", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(dump(data))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp and temp.exists():
            temp.unlink()


def release_context():
    path = ROOT / "reports/phase8/static_release_manifest.json"
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    return {"release_id": json.loads(data)["release_id"], "manifest_sha256": sha(data),
            "relationship": "local compatibility context"}


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE, help="SQLite archive path")
    cli.add_argument("--output", type=Path, help="Write a JSON result atomically")
    commands = cli.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("import", help="Import original historical file bytes")
    ingest.add_argument("file", type=Path)
    ingest.add_argument("--download-date", metavar="YYYY-MM-DD")
    ingest.add_argument("--max-bytes", type=int, default=Settings.max_response_bytes)
    live = commands.add_parser("collect", help="Run bounded regional polling")
    for name, value_type, shorthand in (
        ("interval", int, "seconds"), ("max_requests", int, "attempts"), ("max_duration_seconds", int, "seconds"),
        ("connect_timeout", float, "seconds"), ("response_timeout", float, "seconds"), ("retries", int, "count"),
        ("max_response_bytes", int, "bytes"), ("storage_budget", int, "raw bytes"),
    ):
        live.add_argument("--" + name.replace("_", "-"), type=value_type, default=getattr(Settings, name), metavar=shorthand)
    commands.add_parser("verify", help="Verify archive links, payload SHA-256, and parsed metadata")
    pair = commands.add_parser("compare", help="Compare two ordered eligible observation IDs")
    pair.add_argument("previous")
    pair.add_argument("later")
    replay = commands.add_parser("replay", help="Optionally import files, then replay chronological historical observations")
    replay.add_argument("--snapshot", nargs=2, action="append", default=[], metavar=("YYYY-MM-DD", "PATH"))
    history = commands.add_parser("history", help="Show alert and revision observation histories")
    history.add_argument("kind", choices=("historical", "live"))
    stats = commands.add_parser("stats", help="Report archive and corpus statistics")
    stats.add_argument("--no-profiles", action="store_true")
    return cli


def run(args):
    command = args.command
    create = command in {"import", "collect"} or (command == "replay" and bool(args.snapshot))
    key = load_key(ROOT / ".env") if command == "collect" else None
    with Archive(args.archive, create=create) as archive:
        if command == "collect":
            settings = Settings(**{name: getattr(args, name) for name in Settings.__dataclass_fields__})
            result = collect(archive, Transport(), key, settings, STATE / "rate_limit", static_release=release_context())
            return result, (130 if result["status"] == "CANCELLED" else int(result["accepted_observations"] == 0))
        if command == "verify":
            return archive.verify(), 0
        if command == "import":
            if args.max_bytes < 1:
                raise ArchiveError("INVALID_HISTORICAL_LIMIT")
            obs, new = archive.historical(args.file, args.download_date, limit=args.max_bytes, static_release=release_context())
            return {"observation": obs, "created": new}, int(obs["status"] not in ELIGIBLE)
        if command == "compare":
            result = archive.compare_pair(args.previous, args.later)
            before, after = (archive.observation(item) for item in (args.previous, args.later))
            result["workload"] = workload(archive.checked_feed(before).alerts, archive.checked_feed(after).alerts,
                                          result, after["source"])
            return result, 0
        if command == "replay":
            imported = []
            context = release_context() if args.snapshot else None
            for day, path in args.snapshot:
                obs, new = archive.historical(path, day, static_release=context)
                imported.append({"id": obs["id"], "created": new, "status": obs["status"]})
            groups, excluded = archive.history("historical")
            return {"contract": CONTRACT, "imports": imported, "excluded": excluded,
                    "comparisons": [result for rows in groups for result in archive.comparisons(rows)]}, int(
                        bool(excluded) or any(item["status"] not in ELIGIBLE for item in imported))
        if command == "history":
            return timeline(archive, args.kind), 0
        return {"contract": CONTRACT, "verification": archive.verify(), **{
            kind: corpus_statistics(archive, kind, include_profiles=not args.no_profiles)
            for kind in ("historical", "live")}}, 0


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.output and (args.output.suffix.lower() != ".json" or args.output.resolve() == args.archive.resolve()):
        cli.error("Choose a separate .json result path")
    if args.output and args.command in {"import", "replay"}:
        sources = [args.file] if args.command == "import" else [Path(path) for _, path in args.snapshot]
        if args.output.resolve() in {src.resolve() for src in sources}:
            cli.error("The result path must differ from all historical inputs")
    try:
        result, code = run(args)
        if args.output:
            write_report(args.output, result)
            print(dump({"output": str(args.output), "exit_status": code}), end="")
        else:
            print(dump(result), end="")
        return code
    except (CredentialError, ArchiveError) as exc:
        print(dump({"status": "ERROR", "reason": str(exc)}), end="")
        return 1
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(dump({"status": "ERROR", "reason": type(exc).__name__}), end="")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
