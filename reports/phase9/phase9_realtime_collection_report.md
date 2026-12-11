# TransitKG Phase 9 · Service-alert collection and change detection

The regional 511 collector and offline replay use a local SQLite archive. The two historical imports recover **65 unchanged**, **8 modified**, **28 missing**, and **46 newly observed** IDs. Three authenticated pilot requests succeeded. Final Neo4j and offline checksum verification matched the pinned release. The initial restricted-shell live check could only be completed after implementation, so the preceding baseline uses the Phase 8 live readback and the Phase 9 offline preflight. [Collection statistics](collection_statistics.json) · [Historical comparison and field ledger](historical_snapshot_comparison.json) · [Pilot](live_pilot_report.json) · [Static verification](static_invariance_report.json)

## Phase 8 evidence and reuse

Inspected the complete Phase 8 readiness report and its Phase 9 and static-protection contracts, release and proof records, the Python readiness and grounding entry points, the three-alert fixture checks, and the prior dependency and test setup. The release design continues to use Neo4j for canonical identities and relationships and DuckDB/Parquet for schedule detail. Phase 9 reuses the workspace path resolver, the published static release context, and the lightweight and full Phase 8 verification entry points. The Phase 8 fixture is the same November file used here. The earlier three-alert brief contained header timestamp `1795543209`, while the preserved November file has `1795803115`. [Phase 8 readiness](../phase8/phase8_static_readiness_report.md) · [Collection handoff](../phase8/phase9_collection_contract.md) · [Protection](../phase8/static_protection_contract.md) · [Access](../phase8/access_control_report.json) · [Fixture and grounding](../phase8/realtime_compatibility_report.json)

The repository guide and static schema and benchmark reports establish the research architecture. This phase uses the experiment matrix specified in the Phase 9 brief for the preprocessing handoff. The original Phase 8 files and historical snapshots were present at kickoff and are now tracked by the Phase 8 commit. The archive is local and ignored. Its receipts and reports identify the raw objects by checksum. [Repository guide](../../README.md) · [Static schema](../phase4/phase4_schema_design_report.md) · [Benchmark](../phase7/phase7_validation_benchmark_report.md)

## Official 511 API requirements

Documentation checked **8 December 2026** (Asia/Kolkata). The regional resource is HTTPS `GET /transit/servicealerts` at `api.511.org`. The provider requires a registered `api_key`, accepts `format=json`, and uses `agency=RG` for the consolidated regional feed. The API also offers XML and protobuf, with protobuf as the default. Regional coverage reflects publishers supplying the real-time feed and varies by observation. The provider-wide default is **60 requests in 3,600 seconds per API key**, including calls to other 511 endpoints using that key. The published specification describes service-alert errors such as 401, 404, and 500. The reviewed 511 sources specify no service-alert-specific retry schedule. The client handles HTTP 429 and date or delay forms of `Retry-After` under HTTP rules. [511 portal](https://511.org/open-data) · [Transit endpoint](https://511.org/open-data/transit) · [Data Exchange §2.19](https://511.org/media/407/show#page=40) · [511 rate limits](https://511.org/open-data/faqs) · [HTTP 429](https://www.rfc-editor.org/rfc/rfc6585.html#section-4) · [Retry-After](https://www.rfc-editor.org/rfc/rfc9110.html#name-retry-after)

The registered Data Disseminator Agreement permits academic research and grants storage and distribution rights subject to its conditions. The reviewed text specifies no fixed archive retention duration. The agreement requires source acknowledgement near access to the data, written acceptance for sublicenses, and prior written agreement for standalone sale of the original data. Public services carry additional currency and launch documentation obligations. Keep these research copies local and apply the agreement before public release. Data provided by [511.org](https://511.org/). [Data Disseminator Agreement](https://511.org/sites/default/files/pdfs/511_Data_Agreement_Final.pdf) · [Site terms](https://511.org/about/terms)

511 JSON observed in the two fixtures and the accepted pilot uses PascalCase keys, numeric enums and Unix epoch seconds. GTFS-Realtime supports versions 1.0 and 2.0, defines `FULL_DATASET = 0` and `DIFFERENTIAL = 1`, and leaves differential behavior unspecified. The acquisition contract validates the observed PascalCase JSON envelope. It requires explicit mode, generation timestamp and entity array before reconciliation. [GTFS-Realtime reference](https://gtfs.org/documentation/realtime/reference/) · [Protobuf definition](https://gtfs.org/documentation/realtime/proto/) · [Best practices](https://gtfs.org/documentation/realtime/realtime-best-practices/)

## Credential and collector configuration

The collector reads `TRANSITKG_511_API_KEY` from the process environment or the checkout's `.env`. Git confirmed `.env` is ignored and absent from the index. The configured credential loaded successfully and the provider accepted authenticated requests. The request uses the fixed official host, certificate and hostname verification, a TLS 1.2 minimum, and direct connections with redirect rejection. The persisted URL is `https://api.511.org/transit/servicealerts?agency=RG&format=json`. Exception messages, response reason phrases, redirects, headers and error bodies are excluded from telemetry. Only fixed categories and numeric outcomes are recorded. A completed success body that reflects the key in plain, URL-escaped or JSON-escaped form is excluded from storage. Ordinary testing uses mocked HTTP and test-only credentials.

| Setting | Default or policy |
|---|---|
| Polling interval | 300 seconds default, 60 seconds minimum |
| Initial CLI bounds | One attempt and 60 seconds unless explicitly raised |
| Timeouts | 10 seconds for DNS/TCP/TLS and 20 for the response, both bounded by remaining run time |
| Retry count | Two per scheduled poll, within the overall attempts and time limits |
| Retry policy | Bounded exponential backoff for transient transport errors, 429 and 5xx. Observed `Retry-After` persists across restarts. A 429 without a valid header has a 60-second cooldown. |
| Response size | 16 MiB default, configurable |
| Storage | Optional cap on unique raw-object bytes across the selected archive. SQLite and derived report overhead are measured separately. |
| Quota | At most 60 attempts per rolling hour, including retries and ambiguous interrupted reservations |

Monotonic time governs scheduling and latency. UTC wall time provides provenance and persists quota timestamps. The checkout-wide lock and quota database apply across all `--archive` choices. Other clients, checkouts and hosts using the key must coordinate their own usage. Large clock adjustments can affect a wall-time budget across restarts. Control-C closes the run and leaves earlier committed receipts available.

## Historical identity, provenance, and comparison

The complete files were found under `service alerts/`. The bytes and checksums match the supplied reference exactly. Git checkout filters preserve their pinned CRLF bytes. The stated download days are operator-supplied provenance, with capture clock time null. `feed_generated_at` describes upstream production in UTC and `imported_at` describes the local import. Dates in the source `ActivePeriod` remain unchanged.

| File | Bytes | SHA-256 | Feed timestamp and UTC generation time | IDs | Agencies |
|---|---:|---|---|---:|---:|
| `alert_27_11.json` | 172,807 | `669f14c1814221c4d9ae02adeaf9743f471b20738bedaa010bf5b15ce54d51a4` | `1795803115`, 27 Nov 18:11:55 | 101 | 12 |
| `alert_07_12.json` | 306,575 | `ff9c604957858e58630ac4ea7abbb08ced525d56d483791bd824232d580bd744` | `1796667485`, 7 Dec 18:18:05 | 119 | 12 |

Both have version `1.0`, incrementality `0`, one alert per identity within a file and zero duplicate alert IDs. The comparison matched the expected 73 shared IDs, 65 unchanged, 8 modified, 28 November-only, 46 December-only, 147 source identities, 220 occurrences, 155 ID/body revisions, 154 bodies, 149 header/description combinations, and 48 December combinations unseen in November. The 864,370-second gap spans 10 days and 6 minutes 10 seconds of **provider generation time**. Intermediate changes remain unobserved. A newly observed ID indicates first appearance in the comparison history. Missing indicates that the eligible later snapshot omits it. [Comparison evidence](historical_snapshot_comparison.json)

### Field changes and possible reissues

| Exact alert ID | Changed fields |
|---|---|
| `1193503435` | ActivePeriod |
| `MC_A:04971a37-2099-419f-8d03-627cdf525f26:1` | ActivePeriod |
| `SC_RTA:15930392` | ActivePeriod, DescriptionText |
| `SC_RTA:15658030` | ActivePeriod, DescriptionText |
| `SC_RTA:15894026` | DescriptionText |
| `SC_RTA:15489961` | InformedEntity |
| `AC_Osgood Rd. at Auto Mall Pkwy. Stop Closed` | DescriptionText |
| `AC_Paseo Grande at Paseo Largavista Stop Closed ` | Cause, DescriptionText. The JSON retains the final space. |

Five modifications changed header/description content and three changed only structured fields. Field frequencies were DescriptionText 5, ActivePeriod 4, InformedEntity 1, and Cause 1. The ledger preserves typed paths, explicit presence, old and new values, positional array changes, and selector and period membership differences with duplicate counts. The `SC_RTA:15489961` selector lost its `StopId` and kept its `AgencyId`. The unchanged description still reports the closure at stop `60601`. [Field ledger and possible reissues](historical_snapshot_comparison.json)

| Previous ID → later ID | Matching evidence and differences |
|---|---|
| `SC_RTA:15929907` → `SC_RTA:15931405` | Cottle Escalator A. Exact body, all four selectors identical. |
| `AC_13th St. at Lincoln Ave. Stop Closed Nov 20-30` → `AC_13th St. at Lincoln Ave. Stop Closed` | Same header, selector, URL and Cause/Effect. Description changed. |
| `CT_2f1d3f16-a849-458b-b925-7ec93ca9806e` → `CT_6becf10f-a183-49e4-9534-8f0344528938` | Same header/description and both selectors. The start-only interval changed to a different start and an explicit end. |
| `SF_16842` → `SF_16957` | Same header/description and selector. ActivePeriod dates changed. |

These four pairs match the supplied candidate list. Only the Cottle pair has identical bodies. Candidate generation indexes removed IDs by full body and exact header plus shared agency, then records selector overlap, eligible URL and enum evidence, and period changes. A 32-match fanout cap suppresses ambiguous common keys. All four provider identities on each side remain individually addressable. [Candidate evidence](historical_snapshot_comparison.json)

### Structure and data quality

| Field present | November | December |
|---|---:|---:|
| InformedEntity, HeaderText, DescriptionText (each) | 101 | 119 |
| ActivePeriod | 78 | 91 |
| Cause | 75 | 70 |
| Effect | 73 | 67 |
| SeverityLevel | 43 | 41 |
| Url | 27 | 30 |
| TtsHeaderText, TtsDescriptionText (each) | 2 | 2 |

December lacks Cause on 49 alerts, Effect on 52, both on 47, and ActivePeriod on 28. Two December descriptions contain only empty text, versus one in November. All 22 November and 41 December SF alerts omit both Cause and Effect, a potential source of agency bias for future structured-label evaluations. Observed enum values fit the current documented numeric sets. Missing values and explicitly present defaults remain distinguishable. Translation tags include `en`, `es`, `zh-CN`, and `vi`. Repeated text can include multiple languages embedded in a single string replicated under several tags. The profile measures exact duplicate strings within each field separately from field presence and nonblank translated content. [Snapshot profiles](collection_statistics.json)

| Selector fields | November | December |
|---|---:|---:|
| Agency | 6 | 4 |
| Agency + Route | 71 | 65 |
| Agency + Stop | 87 | 62 |
| Agency + Route + Stop | 214 | 548 |
| Agency + Trip descriptor + Stop | 1 | 2 |
| Total occurrences | 379 | 681 |

All observed provider selector identifiers are strings. One November route value and two December route values are present and empty. The profile records absent route and stop fields separately. Trip descriptors use original fields and numeric schedule relationship. November contains 51 periods with both endpoints and 27 start-only periods. December contains 78 periods with both endpoints and 26 start-only periods, including one alert with 14 separate intervals. The profile records field vocabularies, identifiers and types, selector-shape frequencies, nested trips, exact duplicate counts, agency distributions, language and translation counts, and unfamiliar content. [Profiles and inventory](collection_statistics.json)

### Regression cases

| Case | Verified evidence retained in the original bytes |
|---|---|
| AC stops `55660`, `50632`, `53368` | Closure immediately until further notice, relocation 25 Nov 2026 through 5 Apr 2027 with replacement location unspecified, and a relocation with a November 20 versus October 20 multilingual date conflict and no year. All lack a structured ActivePeriod. |
| `AC_Mission Blvd. Stop Closures` | Two selectors for stop `50595`, pairing AC with routes `AC:801` and `AC:9` separately. |
| `SF_16976`, `SF_16815`, `SF_16943` | `SF_16976` has 303 selector occurrences and 301 exact distinct selectors. `SF_16815` has 152. `SF_16943` adds one duplicate, for three redundant occurrences across two December alerts. |
| `CT_850e9a71-1096-461f-9b0f-20d71eda224d` | Stop `70261`, trip `CT:143`, schedule relationship `0`, severity `3`, four header translations about a platform change, one empty English description, and one structured period. |
| `SC_RTA:15934210` | Fourteen original Start/End pairs for the Route 72 construction reroute. |
| Fruitvale, Grand St., Telegraph and Otis | Fruitvale weekdays December 9–16, Grand St. daily until further notice, Telegraph on selected December dates, and Otis weekdays immediately until further notice. |
| `SC_RTA:15371678`, `SC_RTA:15489961` | Text identifies alternative boarding at `63919` while the first selector set contains affected stop `63920`. The second alert retains text about `60601` after it disappears from the selector. |
| Permanent closures | Examples include `AC_Auto Mall Pkwy. at Osgood Rd. Stops Closed`, `SC_RTA:15696937`, and the trailing-space Paseo Grande ID. These remain provider assertions. |

## Archive, ordering, and recovery

The local archive at `data/realtime/collection.sqlite3` uses content-addressed BLOBs and separate observations, runs, and requests. SQLite transactions publish the original bytes and their observation and final request receipt together. A crash before commit rolls back publication. A previously reserved attempt receipt persists and the next run marks it interrupted. SQLite puts payload and index publication, writer isolation and reference integrity under one journal. A file plus JSON Lines design would need separate recovery logic for payloads and index entries. A separate SQLite quota file and OS lock guard collection across archive choices. Archive verification independently recomputes SHA-256, checks lengths, checks committed foreign keys and receipt links, and reparses valid feed metadata. A corrupt object requires restoration from the matching original bytes or recovery into a new archive. Changes are derived on read. Output JSON uses an atomic replace so an interrupted comparison or export preserves earlier evidence.

Historical imports store file bytes, including encoding markers and original formatting. Successful HTTPS bodies are retained after TLS and HTTP transfer framing, using identity content encoding. Wire packets, TLS records and chunk framing have no archive representation. Oversized, interrupted, unexpectedly encoded, or credential-reflecting downloads are recorded without an accepted snapshot. Complete safely received bodies with wrong media types or invalid JSON or envelopes are kept as quarantine evidence. HTTP failures contribute receipts, while their response bodies are excluded. A JSON object, complete explicit entity array, supported header, exact unique IDs, and alert-only entity records are required for reconciliation. An explicit empty full snapshot can qualify. Missing the entity array is a structural failure.

Historical replay orders records by feed generation time and deterministic ID order. Conflicting valid historical payloads at one timestamp are excluded from that stream. Live input uses the newest eligible snapshot per source and feed semantics. The archive records same-timestamp logical repeats separately and quarantines conflicting bodies. The freshness policy quarantines timestamps over 600 seconds old or over 60 seconds in the future. Timestamps earlier than the eligible baseline fail ordering. When a prior live snapshot has at least 20 alerts, a fresh later snapshot with fewer than half as many is held for review, including an empty result in that case. The guard is an operational choice for Phase 9 and can delay legitimate large changes. Historical replay uses a stream independent of live comparisons. The handoff gives the exact hash serialization, identity domains and processing hints. [Phase 10 preprocessing contract](phase10_preprocessing_contract.md)

## Pilot, statistics, and workload

All three scheduled pilot requests returned HTTP 200 and accepted GTFS-Realtime 1.0 full snapshots. The pilot used zero retries and ran for 602.095 seconds from the first request start to the last receipt. Request starts were 300.003 and 300.015 seconds apart. Each body was 134,388 bytes and response latencies were 3.776, 2.877 and 2.048 seconds. An independent SQLite read and SHA-256 calculation verified each original body. [Live pilot receipts and response measurements](live_pilot_report.json)

The live snapshots contain 360 alert occurrences across 120 source IDs, 127 ID/body revisions, 127 distinct bodies and 120 distinct header/description combinations. The live comparisons found 7 and 6 same-ID modifications, including 12 InformedEntity changes and one ActivePeriod change. Text stayed the same across both comparisons and all 120 IDs remained present. The database holds 479,382 historical and 403,164 live raw bytes within a 937,984-byte SQLite file. The short pilot supports a collection and reconciliation check. Its timing is too sparse for latency percentiles or a general alert-change rate. [Corpus statistics and archive verification](collection_statistics.json)

| December workload definition | Result |
|---|---:|
| Every alert record | 119 |
| Newly observed or same-ID modified records | 54 |
| Same policy, omitting same-ID modifications with unchanged header/description | 51 |
| Distinct header/description combinations unseen in November | 48 |

The text policy assumes reuse is safe under an equivalent extraction context. The final row counts distinct inputs rather than provider records. A future cache must also account for model, prompt, schema, preprocessing, effective context, static release, grounding, and temporal inputs. The acquisition experiment measures no token, cost, or extraction-accuracy savings. The gap between the fixtures and provider coverage limit the conclusions about churn. Later collection should keep the five-minute interval, use a shared quota budget, predeclare a sampling window and storage cap, and preserve gaps and quarantined windows for analysis. [Historical workload](historical_snapshot_comparison.json)

## Replay and test results

Reopening the archive in a separate process reproduced both source files byte-for-byte. Re-running both imports returned the same observation IDs, added zero rows, and reproduced the comparison ledger. All 68 previous offline tests and 24 Phase 9 offline tests passed. The final offline runs had zero failures, skips or blocks. Controlled cases cover malformed and missing input, duplicates, formatting changes, changed timestamps, text and structured changes, exact changed-ID matching, disappearance and reappearance, retries and cooldowns, late data, valid empty snapshots, corruption and missing references, archive and report interruption, restart, concurrent collection, and cancellation. The three live HTTP integrations and static readback receipts have their own records. [Test evidence](automated_test_report.json) · [Comparison and replay evidence](historical_snapshot_comparison.json) · [Live pilot](live_pilot_report.json)

## Static release verification

The initial restricted-shell lightweight and full attempts returned `NEO4J_UNAVAILABLE`. The initial offline preflight independently recomputed the pinned graph-ready fingerprint and partition digests. The preceding Phase 8 live readback supplies the database baseline. The first successful Phase 9 live verification ran during the pilot with approved local access. Both post-pilot readiness modes returned `READY`. The published release is `static-release-sha256-2a06587682b2cab7450d58da960c19b31976bcd162cb4049d2db999f0fae0a0e`. The successful checks agree on fingerprint `675d71bd4e8bd82ffc1ec0d8951ca527928ca4376c681e40193d14f451892e66`, 115,683 nodes, 242,491 relationships, 13 partitions, six uniqueness constraints, seven explicit lookup indexes, 27 raw inputs, 32 normalized Parquet files, 13 graph-ready Parquet files, and 17 pinned Phase 7 evidence files. Exact offline counts also confirm 41 agencies, 118,128 canonical mappings and 3,185,115 timetable visits. The read-only account is `transitkg-grounding` on Neo4j Enterprise 2026.10.2. [Phase 9 boundary evidence](static_invariance_report.json) · [Release manifest](../phase8/static_release_manifest.json)

## Reproduction

From the repository root in PowerShell. Global `--archive` and `--output` options precede the subcommand.

```powershell
$env:PYTHONPATH = 'src;.phase2-deps'
$env:TRANSITKG_PHASE3_BUILD = (Resolve-Path 'data/normalized/build-5608c0d7d93b9c6200431b5c').Path
python -m unittest discover -s tests -t . -p 'test_*.py'

$archive = 'data/realtime/reproduction.sqlite3'
$replay = 'data/realtime/reproduced_replay.json'
python -m transitkg.realtime.collector --archive $archive --output $replay replay `
    --snapshot 2026-11-27 'service alerts/alert_27_11.json' `
    --snapshot 2026-12-07 'service alerts/alert_07_12.json'
python -m transitkg.realtime.collector --archive $archive verify
$ids = (Get-Content -LiteralPath $replay -Raw | ConvertFrom-Json).imports.id
python -m transitkg.realtime.collector --archive $archive --output data/realtime/reproduced_comparison.json compare $ids[0] $ids[1]
python -m transitkg.realtime.collector --archive $archive --output data/realtime/reproduced_history.json history historical
python -m transitkg.realtime.collector --archive $archive --output data/realtime/reproduced_stats.json stats
```

For a standalone single-observation check, use the existing key in `.env`. Keep requests in one archive when analyzing chronological changes. A fresh bounded pilot uses the second command in place of the first.

```powershell
python -m transitkg.realtime.collector collect --interval 300 --max-requests 1 --max-duration-seconds 60 --retries 0
python -m transitkg.realtime.collector collect --interval 300 --max-requests 3 --max-duration-seconds 900 --retries 0
```

Use the Phase 8 DPAPI reader handoff in the Windows account that created it. The Neo4j Bolt listener must be reachable from the shell.

```powershell
$env:NEO4J_URI = 'neo4j://127.0.0.1:7687'
$env:NEO4J_DATABASE = 'transitkg-static'
$env:NEO4J_USERNAME = 'transitkg-grounding'
$readerHandoff = Join-Path $env:LOCALAPPDATA 'TransitKG-Neo4j-Grounding.dpapi'
$readerSecret = (Get-Content -LiteralPath $readerHandoff -Raw).Trim() | ConvertTo-SecureString
$env:NEO4J_PASSWORD = [System.Net.NetworkCredential]::new('', $readerSecret).Password
try {
    python -m transitkg.validation.static_readiness lightweight
    python -m transitkg.validation.static_readiness full
} finally {
    Remove-Item Env:NEO4J_PASSWORD -ErrorAction SilentlyContinue
    Remove-Variable readerSecret -ErrorAction SilentlyContinue
}
```

## Decisions and Phase 10 handoff

Phase 9 chooses SQLite BLOB storage, one shared checkout rate ledger, explicit envelope keys, an age/skew policy, a sudden-decrease quarantine guard, and deterministic exact-content matching with bounded fanout. Static release context records the locally pinned artifact. The collector can archive evidence independently of database availability. The handoff defines preprocessing inputs, temporal provenance, difficult real-world cases, evidence handling and leakage controls. [Phase 10 contract](phase10_preprocessing_contract.md)

No manual action is required for the verified collector, pilot or post-pilot static results. Plan any longer campaign as a separate, bounded run.
