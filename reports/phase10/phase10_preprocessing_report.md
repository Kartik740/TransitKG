# TransitKG Phase 10 · Service-alert preprocessing

All **13 live structural modifications** are ordering-only. Twelve reorder affected selectors and one reorders ActivePeriod entries. Their full multisets and text are unchanged. The build preserves the 127 live structural versions and records 120 normalized live ID/content versions. All eight historical modifications remain meaningful under the normalized comparison. **Data provided by 511.org.** [511.org](https://511.org/) · [Normalized change ledger](normalized_change_report.json)

## Inputs and existing implementation

Phase 10 reuses the Phase 9 SQLite archive, checked feed access, typed serialization, source hashes, chronological comparison, and field-level ledger. The preprocessing runner extends the archive reader with SQLite read-only mode and a consistent selection transaction. The Phase 8 static release, readiness interface, schema verifier, and timetable supply release and locale context. The original historical fixtures and all three live observations were audited against the actual archive, request receipts, and source reports. [Phase 9 report](../phase9/phase9_realtime_collection_report.md) · [Phase 9 handoff](../phase9/phase10_preprocessing_contract.md) · [Phase 8 protection contract](../phase8/static_protection_contract.md) · [Archive verification](archive_invariance_report.json)

The five pinned observations contain 882,546 raw bytes and 580 alert occurrences. The SQLite file is 937,984 bytes. The baseline manifest defines the exact observation IDs, payload hashes, sizes, kinds, and schedule context. A selected or incremental build records eligibility and keeps quarantined observations addressable by their payload hashes. Eligibility, comparison and replay stay separated by stream and feed semantics. The baseline’s independent logical audit checked every original snapshot, including the historical file bytes and live request receipts. [Baseline pins](../../schema/phase10_baseline.json)

## Static index correction

The original Phase 9 value of 13 explicitly created indexes combined seven application-defined property indexes and six constraint-owned indexes. The live catalog has **15 indexes** in total. The two additional indexes are Neo4j’s node-label and relationship-type token lookup indexes. There are **six uniqueness constraints** and no other indexes. The documented application indexes are all range indexes, all online, and have a null `owningConstraint`. The actual definitions match the Phase 8 managed schema. Neo4j’s native catalog uses `NODE_PROPERTY_UNIQUENESS` for the type that Cypher 5 reports as `UNIQUENESS`. The readiness output now emits the categories separately. The original Phase 9 evidence is retained with its checksum. [Phase 9 correction and expected and actual definitions](phase9_reporting_correction.json)

### Initial static readiness

Before implementation, the dedicated `transitkg-grounding` reader returned `READY` in both lightweight and full readiness on Neo4j Enterprise 2026.10.2. Full readback verified the pinned release and fingerprint, 115,683 nodes, 242,491 relationships, six node labels, seven relationship types and all 13 partition digests. [Initial receipts](static_invariance_report.json)

### Final static readiness

The final lightweight and full checks returned `READY`. The initial and final fingerprint is `675d71bd4e8bd82ffc1ec0d8951ca527928ca4376c681e40193d14f451892e66`. The two schema catalogs agree. The final verification also checked 27 raw GTFS inputs, 32 normalized Parquet files, 13 graph-ready Parquet files, and the 17 Phase 7 evidence checksums. Schedule counts remain 41 agencies, 118,128 canonical mappings and 3,185,115 timetable visits. [Final receipts and protected-file evidence](static_invariance_report.json)

## Normalized evidence and change detection

| Content | Derivation and safeguards |
|---|---|
| Enum metadata | Decode versioned GTFS-RT Cause, Effect, SeverityLevel and Trip ScheduleRelationship codes. Record original numeric values, explicit defaults, missing fields, nulls, wrong types, unknown codes and symbolic interpretations separately. DirectionId and RouteType stay typed and receive Schedule code labels where supported. The 511 feeds declare GTFS-RT 1.0 and carry integer enums. |
| Selectors | Group exact tuples and retain multiplicity and an original position–to–group map in each structural revision. Within-tuple fields are conjunctive and separate tuples express alternatives. Empty IDs keep their exact types and values. Nested trips retain date/time fields and scope context without adding an instance ID. |
| Translation evidence | Keep every raw translated object, text, tag, order, blank entry and duplicate. Derived text converts CRLF and CR to LF and strips edge whitespace. Deduplication requires exact original string equality within the same field and retains each occurrence's tag and pointer. URLs are captured with raw spans. Embedded multilingual detection is a review flag. |
| Time | Preserve each Start and End exactly. Expose inclusive start, exclusive end, explicit UTC conversion, absent/open endpoints and invalid boundaries separately. Flag repeated and multiple periods. Text patterns retain raw offsets and candidate strings for immediate, open-ended, recurring, dated and permanent wording. The pinned agency table gives `America/Los_Angeles` as locale context. |
| Unknown fields | Preserve unfamiliar fields and opaque structures. A selector or period array containing malformed or unfamiliar data keeps its original order for normalized identity. Unknown changes carry conservative review hints. |

[Normalized content schema](../../schema/normalized_alert_v1.json) · [GTFS-Realtime reference](https://gtfs.org/documentation/realtime/reference/) · [GTFS-Realtime protobuf](https://gtfs.org/documentation/realtime/proto/) · [GTFS Schedule](https://gtfs.org/documentation/schedule/reference/#routestxt)

Phase 9’s `transitkg-realtime-v1` structural hash continues to distinguish source order and multiplicity. Phase 10 uses a separate `transitkg-alert-preprocessing-v1` domain. Each complete validated selector or period array is transformed to a deterministic multiset of exact typed values and counts. Distinct-only fingerprints are also recorded. The composite keeps remaining source content, including text evidence and unknown fields, and preserves missing, null, empty and typed values. Separate text fingerprints hash the actual text-only and optional TTS projections. An ID/content version hashes the Phase 9 identity with the normalized content hash. Multiple structural versions can point to the same normalized record. Detailed serialized values and reconstruction rules appear in the Phase 11 contract. [Downstream contract](phase11_extraction_contract.md)

The old and new array entries, Phase 9 hashes and normalized hashes remain in the change evidence. A pure reorder permits a conditional content-reuse hint and still triggers time-dependent applicability review. Multiplicity-only, scope, time, text, enum, evidence, and unsupported changes retain separate reasons and stage hints. The historical `SC_RTA:15489961` loses the 60601 stop selector but keeps the closure wording, so it retains the grounding/scope hint. The normalized data leaves structured and natural-language claims separate. [Historical and live change evidence](normalized_change_report.json)

## Corpus inventory and diagnostics

| Counting unit | Historical | Live | Combined | Cross-stream overlap |
|---|---:|---:|---:|---:|
| Observation occurrences | 220 | 360 | 580 | |
| Source alert identities | 147 | 120 | 152 | 115 |
| Structural ID/content versions | 155 | 127 | 167 | 115 |
| Distinct raw alert bodies | 154 | 127 | 166 | 115 |
| Normalized ID/content versions | 155 | 120 | 160 | 115 |
| Deduplicated normalized content records | 154 | 120 | 159 | 115 |
| Distinct model-facing text inputs | 149 | 120 | 154 | 115 |

The 580 associations link original observation and entity positions to structural versions. Four possible reissues retain their Phase 9 evidence and separate IDs. The preliminary leakage metadata has 148 groups across 152 source identities. Group membership uses shared identity, exact body, exact default model text or evidenced possible reissue. Split assignment and evaluation labels belong to later work.

November has 379 selector occurrences and December has 681. The five structures in the briefs match the original snapshots. December has three redundant selector occurrences across `SF_16976` and `SF_16943`. Exact grouping keeps 303/301 occurrence/distinct selectors for `SF_16976` and all 152 for `SF_16815`. Empty route identifiers are preserved. The language tags include `en`, `es`, `zh-CN` and `vi`. November has 311 translated entries, including one blank and 69 exact within-field duplicates. December has 364, including two blanks and 80 duplicates. Each live observation has 367, including two blanks and 80 duplicates. These counts include TTS and translated source URLs. All 22 historical November and 41 historical December SF alerts omit both Cause and Effect. Including only records with both fields would systematically underrepresent SFMTA. [Corpus and quality profiles](preprocessing_statistics.json)

The regressions retain indefinite wording at stop 55660, the 50632 relocation date range without a supplied replacement stop, and the conflicting November/October translations at 53368. Mission Boulevard keeps both route/stop tuples. The Caltrain platform change remains usable with a blank description and a meaningful multilingual header. `SC_RTA:15934210` retains 14 periods. Fruitvale, Grand Street, Telegraph and Otis retain recurring wording and selected dates. The alternative boarding stop 63919 remains text evidence, separate from the affected 63920 selector. Permanent-closure text and the trailing-space Paseo Grande ID are preserved. Cottle Escalator A retains two separate IDs with identical content. [Regression suite](../../tests/test_alert_preprocessing.py)

## Build, performance, and reuse

The derived build uses linked, checksum-pinned canonical JSON Lines files and a manifest. JSON Lines represents the nested evidence and original types directly and works with the project’s existing tools. The separate association and revision tables avoid copying a normalized nested record for every occurrence. A second SQLite database could index joins, with additional packaging for reproducible physical bytes. Parquet is appropriate for large typed analytical tables, while the nested and sometimes unfamiliar evidence in this corpus benefits from JSON’s typed objects. Content-addressed directories are published atomically after staging.

Two independent full builds and the incremental build produced identical physical artifacts and build IDs. The full build took 1.573 s wall and 1.344 s CPU. Extending a three-observation build to the full five-observation baseline took 1.157 s wall and 1.016 s CPU, reusing 161 structural versions and all 159 normalized records. It generated six structural versions and zero new normalized records. A separate run traced a peak of 11,895,572 bytes of Python allocations. The published artifacts total 2,233,027 bytes. These timings describe one local sample of each path and include archive reads and publication. [Build manifest and measured results](preprocessing_execution.json)

| Live pilot processing policy | Candidate occurrences |
|---|---:|
| Process every observation occurrence | 360 |
| Process the initial snapshot and each structural modification | 133 |
| Process the initial snapshot and each meaningful normalized modification | 120 |

The last two rows count processing occasions, so repeated structural versions can count more than once. They measure candidate workload only. Phase 10 ran offline without consuming 511 or model quota. The three observations span a short pilot and support no estimate of long-term change frequency or model cost. All 92 previous tests and 12 Phase 10 tests passed. [Test results](automated_test_report.json)

## Reproduction

From the repository root in PowerShell. The Phase 9 archive should be present at `data/realtime/collection.sqlite3`. If it lives elsewhere, put `--archive PATH` before the subcommand. The default corpus is the five observed inputs in the baseline manifest.

```powershell
$env:PYTHONPATH = 'src;.phase2-deps'
$env:TRANSITKG_PHASE3_BUILD = (Resolve-Path 'data/normalized/build-5608c0d7d93b9c6200431b5c').Path
python -m unittest discover -s tests -t . -p 'test_*.py'

$full = python -m transitkg.realtime.preprocess build | ConvertFrom-Json
python -m transitkg.realtime.preprocess verify $full.build --with-archive
python -m transitkg.realtime.preprocess stats $full.build
python -m transitkg.realtime.preprocess compare $full.build --kind live
python -m transitkg.realtime.preprocess export $full.build

$ids = (Get-Content 'schema/phase10_baseline.json' -Raw | ConvertFrom-Json).observations.id
$seed = python -m transitkg.realtime.preprocess build --observation $ids[0] --observation $ids[1] --observation $ids[2] | ConvertFrom-Json
$incremental = python -m transitkg.realtime.preprocess build --base $seed.build --observation $ids[3] --observation $ids[4] | ConvertFrom-Json
python -m transitkg.realtime.preprocess verify $incremental.build --with-archive
```

`--all` opts into using all archive observations visible to one read transaction. `export --with-tts` emits an explicitly different input policy. To reproduce the read-only static checks, use the Phase 8 PowerShell reader setup and run its lightweight and full commands. [Static reproduction](../phase8/phase8_static_readiness_report.md)

## Scope and handoff

Phase 10 supplies deterministic validation, diagnostic flags and candidate spans. It leaves final extraction and schema design to Phase 11, canonical grounding to Phase 12, and operational temporal resolution to Phase 13. Candidate recognition is rule-based and incomplete, and the entire selected corpus is materialized in memory on this implementation. The initial and final static checks and all five archived observations verified, so no manual action is needed for Phase 10. [Phase 11 extraction handoff](phase11_extraction_contract.md)
