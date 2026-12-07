# TransitKG Phase 8 · Static release and real-time readiness

**Published and verified on 7 December 2026.** The production static database is **transitkg-static** on Neo4j Enterprise **2026.10.2**. The dedicated grounding identity can resolve the regional graph and read the approved schema catalog. Neo4j denied all ten isolated write probes on that same identity. The final full readiness check and subsequent lightweight gate both returned **READY**. [Release manifest](static_release_manifest.json) · [Access evidence](access_control_report.json)

~~~text
Release    static-release-sha256-2a06587682b2cab7450d58da960c19b31976bcd162cb4049d2db999f0fae0a0e
Static SHA 675d71bd4e8bd82ffc1ec0d8951ca527928ca4376c681e40193d14f451892e66
~~~

## Baseline and provenance

Reviewed the Phase 2 profiling and reference evidence, Phase 3 normalization and canonical identity contract, Phase 4 static schema and queries, Phase 5 graph-ready artifact manifest, Phase 6 construction manifest and independent verifier, and Phase 7 validation report, readiness handoff, invariance evidence, structural analysis and benchmark files. The Phase 8 release reuses those pinned identities and hashes its canonical identity record. Timestamps and deployment identity are separate from that hash.

Before changing Neo4j roles, the administrator independently reconstructed the baseline from actual records. The grounding account repeated full readback after the access changes. Both matched the Phase 5 expected digest, Phase 6 imported digest and two Phase 7 digests. All **13 partition digests**, **115,683 nodes**, **242,491 relationships**, six static node labels, seven static relationship types, six uniqueness constraints and seven explicit lookup indexes matched. The strict verifier found zero unexpected graph records, duplicate identities or incorrect relationship endpoints. It rechecked all **27 raw files, 32 normalized Parquet files and 13 graph-ready Parquet files**. [Initial audit](initial_audit.json) · [Final audit](final_audit.json) · [Six-way invariance and prior report checksums](static_invariance_report.json)

The release references **118,128** canonical mappings and **3,185,115** accepted visits. Shape geometry, extended-hour stop times, calendar exceptions and repeated trip occurrences remain available through the normalized layer. The Phase 7 graph structure remains the reference, including **160** weak components and **122** isolated nodes. The full digest guards their exact identity and relationships rather than a connectivity threshold. [Canonical identity](../phase3/canonical_identifier_contract.md) · [Structure and isolated entities](../phase7/structural_analysis.json)

## Database access and protection

Only the newly approved **transitkg-grounding** user and **transitkg_static_reader** role were added. The role grants database access and graph match on transitkg-static and read access to its constraints and indexes. It explicitly denies graph writes, external Cypher data loading, and boosted procedures and functions. The user's home database is the static target. The actual effective catalog was checked for inherited roles and segment scope. Existing user configuration was compared before and after. The confirmed reader was denied even a read request to the unrelated default neo4j database. The reader password is stored in the Windows-account-bound encrypted **TransitKG-Neo4j-Grounding.dpapi** file outside the repository.

The withdrawn disposable fixture grants were limited to access and match on the exact isolated database. The fixture had two matching Stop nodes and one matching PART_OF edge. Using the actual reader with write-routed transactions, **create/delete node, change node property, add/remove label, create/delete relationship, change relationship property, create index and create constraint** all returned Neo.ClientError.Security.Forbidden. Fixture identity and removal were confirmed. The regional database received read-only graph queries throughout. [Effective grants and isolated test codes](access_control_report.json) · [Runtime smoke check](automated_test_report.json)

The first live regional path check stopped during client-side path conversion after creating the approved account. Using raw driver path values corrected the check. The successful retry reused the same account after verifying its effective grants.

The static-only verifier remains strict. The separate mixed-fixture verifier validates every node and relationship against explicit policy, then uses the original Phase 4 hashing contract for static records. Unknown labels, properties and edges, static impersonation, missing entities and changed endpoints fail. A permitted fixture event and link preserve the static digest. Same-database dynamic placement remains a candidate and requires explicit endpoint validation and a real writer isolation test. A separate event database offers stronger write separation at the cost of orchestration. [Static protection and future version changes](static_protection_contract.md)

## Readiness and static lookup contract

The lightweight check validates published release status, the authorized principal and its current effective grants, the exact database and snapshot, local artifact availability and recorded permission evidence. Full readiness adds current schema, complete checksums, partition and fingerprint readback. Explicit maintenance audit mode has separate status and administrative configuration. Full startup checks are appropriate after deployment or a version change. Use lightweight checks when opening ordinary grounding sessions and full checks after suspected drift. [Lightweight evidence](readiness_validation_report.json) · [Full evidence](final_audit.json)

The reusable Python interface exposes exact agency, route, stop and trip identity, scoped stop and route resolution, semantic connectivity, candidate stop names, service applicability and exact scheduled visit filters. Exact matches, missing matches, ambiguity, name candidates and unverified external mappings retain separate statuses. Results carry source snapshot and release IDs. Neo4j supplies canonical identity and relationship traversal. DuckDB handles schedule-day applicability and visit predicates against the pinned Parquet. That allocation follows Phase 7, where DuckDB had the lower median in eight of nine paired workloads. The 724 prior observations, raw samples, plan results, and storage and environment records were checked byte-for-byte. [Phase 7 raw samples](../phase7/query_benchmark_samples.parquet) · [Phase 7 benchmark](../phase7/phase7_validation_benchmark_report.md)

## Static compatibility for three supplied 511 alerts

| AC stop | Resolved stop | Exact schedule routes | Cause / effect |
|---|---|---|---|
| 55660 | San Pablo Av & W Grand Av | AC:72, AC:72L, AC:72M, AC:802 | 9 / 1 |
| 50632 | San Pablo Av & 32nd St | AC:72, AC:72M, AC:802 | 10 / 9 |
| 53368 | 13th St & Dunn Av | AC:70, AC:71 | 2 / 9 |

The regional reader reproduced **9 agency–route–stop paths, 10 distinct nodes and 15 distinct relationships**. Stop 55660 has **345** visiting trip templates and **112** on 2026-11-25. Same-name stop 52227 remains distinct with **339** templates. Wrong agency, unknown stop and contradictory route/direction filters returned zero matches. The shared stop 341028 retained separate CM and SM scope.

All three alert IDs, selectors and enum values were present in the original workspace JSON. The JSON was left byte-identical and its SHA-256 recorded. The brief header timestamp was **1795543209**, while the local file header timestamp was **1795803115**. Both describe feed generation evidence. All three source alerts lacked an explicit ActivePeriod. The 53368 multilingual text conflicts on October versus November and omits a year. The relocation descriptions lack replacement boarding locations. These temporal and replacement-location questions remain unresolved. [Exact selectors, topology and payload provenance](realtime_compatibility_report.json) · [Future collection semantics](phase9_collection_contract.md)

## Recovery, tests and next phase

The pinned raw and Parquet files, schema, importer and exact fingerprint establish the logical reconstruction path demonstrated in Phase 6. Native backup, a separate native restore test and recovery-time measurements remain deferred. [Backup and recovery contract](backup_recovery_contract.md)

All **56 previous offline tests and 12 Phase 8 tests passed**. The new cases exercise deterministic identity, manifest mismatch, read-account gates, full readback mismatch, authorization and connection status, lookup scope, mixed-boundary attacks and the three normalized alert regressions. The live regional audits, runtime reader, alert regressions and ten isolated permission denials also passed. No additional work is required from the user for the current local release. [Automated and live evidence](automated_test_report.json)

The implementation uses a checkout-bound release, a verified local reader role and an allowlisted synthetic mixed policy. Production dynamic placement and an event writer await a separate design review. Proceed with bounded 511 observation collection only when Phase 9 is authorized. Preserve the 300-second default, 60-second minimum and shared provider rate budget. [Phase 9 handoff](phase9_collection_contract.md)

## Reproduction

From the workspace root, with the repository's pinned Python dependencies available:

~~~powershell
$env:PYTHONPATH = 'src;.phase2-deps'
$env:TRANSITKG_PHASE3_BUILD = (Resolve-Path 'data/normalized/build-5608c0d7d93b9c6200431b5c').Path
python -m unittest discover -s tests -t . -p 'test_*.py'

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
~~~

Import `open_grounding` from `transitkg.graph.static_grounding` to obtain a guarded session. Credential setup is per local user. Keep the encrypted handoff in local user storage. The maintenance provisioning command requires separate explicit approval for role, database and fixture changes.

