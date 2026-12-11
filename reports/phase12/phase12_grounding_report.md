# Phase 12 canonical entity grounding

**The local grounding batch passed. The live four-condition development pilot is pending.** The batch evaluated all 580 alert occurrences from the five pinned observations. It preserved 3,103 original selector positions, including 12 duplicate positions. All five credential slots successfully fetched Hydrogen model metadata. Phase 12 made zero generation calls.

[Data provided by 511.org.](https://511.org)

## Results

| Unit | Verified result |
|---|---|
| Structured selector occurrences | 3,047 exact conjunctive matches, 50 connectivity conflicts, 6 insufficient-context results |
| Distinct selector tuples | 689 exact, 12 conflicting, 1 insufficient, out of 702 |
| Distinct identifiers found in the graph | 16 agencies, 95 routes, 552 stops, 4 scheduled trip templates. These counts include identifiers in tuples whose connectivity failed. |
| Pinned corpus | 5 observations, 580 occurrences, 152 provider identities, 167 structural versions, 160 identity/content versions, 159 normalized records, 154 default texts and 148 development leakage groups |
| Static release | 115,683 nodes, 242,491 relationships, 13 matching partitions, 6 uniqueness constraints and 15 indexes |
| Source invariance | Archive checksum, 5 archived payloads, 7 normalized tables, original Phase 11 response receipts and protected benchmark files verified |
| Local persistent cache | Reopening the store reused 702 structured resolutions, 154 static contexts and the 2 fictional smoke mentions. Both fictional locations remained unresolved. |
| Context retrieval | 107 of 154 texts returned at least one candidate. The largest list contained 16 candidates. The largest serialized list used 2,550 bytes. No list exceeded the cap or lost a retrieved candidate to truncation. |
| Development retrieval review | All 6 independently checked reference entities appeared in the rendered lists. Among the 3 textually unique references, one appeared first and the mean reciprocal position was 0.667. The order spans all entity types in a context. |
| Workload | 616 effective requests in the corpus dry run. The fixed pilot contains 8 per condition, 32 total, with 98,304 output tokens in its maximum initial output envelope. |
| Offline tests | All 116 existing tests passed before implementation. The final suite passed all 126, including 10 new tests, with zero failures or skips. |
| Live model | All five slots returned model metadata for `gemini-4-hydrogen`, version 3.0, and SDK 2.34.0. Text generation, a 1,048,576 input-token limit and a 65,536 output-token limit were advertised. |

The initial and final lightweight and full checks returned READY under the dedicated grounding reader. Both full checks produced `675d71bd4e8bd82ffc1ec0d8951ca527928ca4376c681e40193d14f451892e66`. They verified 27 raw, 32 normalized and 13 graph-ready files. The machine-readable receipts include the timeline, index categories, memory use and Phase 7 benchmark hashes. [Verification](verification.json) · [Grounding counts by agency and selector shape](grounding_execution.json) · [Request and source audit](experimental_audit.json)

## Identity and evidence

The published Phase 10 tables and Phase 9 archive supply the occurrence, original selector position, structural version and provider identity. Fields within each selector form a conjunction. Each separate position remains an alternative scope. Neo4j supplies the canonical identities and agency–route, route–stop, agency–stop, trip and parent-station links. DuckDB supplies public codes, route labels, stop types, train labels and scoped scheduled visits. The batch uses read-only queries and a separate local SQLite result store.

The mapping table holds the static release, fingerprint, explicit dependency, policy, result and digest. Separate tables attach original selector positions, context text hashes and event-local mention and impact IDs. A mention result links by extraction request and attempt to all original quotations and source-specific spans in the extraction store. Comparisons keep affected entities and alternatives separate and retain original selector groups for inspection. [Grounding schema](../../schema/canonical_grounding_v1.json) · [Grounding implementation](../../src/transitkg/realtime/grounding.py) · [Batch, cache and comparisons](../../src/transitkg/realtime/ground.py)

| Resolution | Acceptance rule |
|---|---|
| EXACT_MATCH | A typed identifier or public code uniquely matches, or every field and required connection in a structured conjunction verifies. |
| RESOLVED_WITH_CONTEXT | A route or train label or normalized name leaves one eligible identity under the applicable scope. |
| AMBIGUOUS_MATCH | Multiple eligible identities remain. |
| NO_MATCH | A lookup yields no verified identity. |
| CONFLICTING_EVIDENCE | Identifiers, names, connectivity, scoped scheduled visits or a proposed selection disagree. |
| INSUFFICIENT_CONTEXT | Missing or empty fields, unsupported identifier interpretation, or similarity-only candidates leave the identity unresolved. |
| UNSUPPORTED_ENTITY_TYPE | A textual location, platform or provider extension lacks a supported mapping. |
| NOT_APPLICABLE | Reserved for downstream records without an applicable identity question. |

Public stop codes have a dedicated lookup. Conservative normalization retains numbers and direction qualifiers. Fuzzy retrieval uses a bounded token index and sequence similarity to suggest possibilities. Its threshold is a development heuristic without statistical calibration. Blind context generation uses only the designated alert text, matches indexed names and explicit route, code and train clues, and returns at most 16 entries within 4,096 serialized bytes. C and D consume the same ordered candidates. A and B retain their original request serialization and strict local evidence validator. The provider-compatible schema, common extraction prompt, LOW thinking setting, 3,072 output-token budget and disabled tools apply across the pilot. Canonical IDs travel in the separate static layer. [Provider request contract](../../src/transitkg/realtime/extraction/contract.py)

## Development cases

- **AC Transit.** The static regression reproduced 9 paths through 10 nodes and 15 relationships. Stop 55660 had 345 visiting templates and 112 on November 25, 2026. The same-name stop 52227 remained separate. Stop 50632 matched the named intersection. Stop 53368 and its translated dates retained their separate evidence. The Tilden text labels 19, 51A, 663 and O all resolved under AC scope. Mission Boulevard preserved exactly two tuples, routes AC:801 and AC:9 at stop 50595.
- **Lundy.** The affected public code 63920 mapped to Lundy & Concourse. Alternative boarding code 63919 mapped to Lundy & Commerce. The static names alone returned other boarding locations too. The applicable boarding instruction comes from the text.
- **San Carlos & Lincoln.** The confirmed text reference 60601 persisted across the selector change. One revision reported SC:23 and stop 60601. Another reported SC:23 and an agency-only selector. The latter supplies no independent stop assertion. No agency-wide closure was inferred.
- **Caltrain.** Train 143 alone returned multiple regional templates. Under Caltrain it resolved to CT:143. The scheduled visit at stop 70261 verified. The static name identifies the northbound Diridon boarding location and the parent relation identifies its station. The schedule gives headsign San Francisco and direction ID 0. The pinned stop has no platform code for establishing the reported replacement platform 5. A specific operating instance remains unresolved.
- **Large SFMTA alerts.** SF_16976 retained 303 positions across 301 distinct groups per inspected version. SF_16815 retained 152 positions. All their scoped conjunctions verified.
- **Operational roles.** The County Connection selector establishes route CC:95X. Its temporary boarding instruction remains a textual location. Route 25 and Route 201 have separate provider scopes and the extracted impacts can retain separate direction-specific instructions. The weather notice supplies SFMTA agency scope. A permanent closure remains a provider claim. None of these cases establishes current service status.
- **Conflict example.** AC:34 and stop 51929 each exist. The static route–stop link required by their joint selector is absent. The report lists every conflicting tuple. A difference in feed vintage is a possible explanation, with no independently established cause.
- **Reissue and leakage.** Two Cottle alert IDs share one effective text. The source links retain both identities. All 13 ordering-only changes preserved the four corresponding effective request keys. None of these tests establishes a real-alert Gemini cache hit.

The six retrieval references were inspected during development. The weather, Otis and detour cases did not supply additional unique stop targets for this metric. Candidate sets can include distracting alternatives, including other agencies’ train 143 templates. The 47 empty contexts expose a coverage limit. A context hit has no bearing on the correctness of an eventual model response. The first build's timed workload took 9.62 seconds, including 0.29 seconds for structured grounding and 0.23 seconds for contexts on this machine. Catalog counters exclude reader preflight and the independent regression suite. The restart receipt separately reports timing, memory and SQLite size. [Case evidence and ranks](experimental_audit.json) · [Restart and Caltrain evidence](verification.json)

## Gemini authorization and capacity

Inspection found five slot names and five CLI choices already present in the Phase 11 workspace. Phase 12 reused that interface and added duplicate-value checks, persistent slot and project reservations, eligibility decisions, evidence-backed project configuration and the shared campaign cap.

The researcher confirmed academic research access and Free tier for each credential. No copy of the specific written 511 clarification was available for a date, checksum or scope review. The April 2026 public agreement permits research and places conditions on sublicensing. Google's unpaid terms describe possible human review and use of submissions to improve Google products. The scope of external alert-text processing and of transferring static candidate snippets remains unverified. The paid path has no approved budget. [Authorization record](data_use_authorization_record.json) · [511 agreement](https://511.org/sites/default/files/2026-04/511_Data_Agreement_Final_2026.pdf) · [Gemini terms](https://aistudio.google.com/docs/terms)

Google applies RPM, input TPM and RPD per project and directs users to AI Studio for their active limits. A reported Hydrogen Free dashboard showed 5 RPM, 250,000 input TPM and 20 RPD. The five project identities and their current allocations have not been verified. Unknown slots therefore share conservative local limits of 3 RPM, 100,000 input TPM and 20 requests per rolling 24 hours. The runner keeps a persistent cooldown, a shared ceiling of 40 new generation attempts and a maximum of 32 distinct initial request keys. Actual model metadata calls made no generations. [Credential receipts](credential_verification.json) · [Google quota documentation](https://aistudio.google.com/docs/rate-limits) · [Reported dashboard observation](https://zenn.dev/mckosei/articles/202611-gemini-4-hydrogen-free-tier?locale=en)

Explicit credential rejection supports opt-in authentication fallback. Configuration errors stop the job. Permission and billing restrictions remain attached to the applicable project. An authorized independent project can be selected only when the operator supplies verified project profiles and evidence of Google's express consent for this workload. Same-project keys share capacity. Restarting uses the same SQLite ledger. Rate-limit and daily-exhaustion tests used scripted responses. [Project eligibility](../../src/transitkg/realtime/extraction/credentials.py) · [Google API limitations](https://developers.google.com/terms#d_api_limitations)

| Live measure | A | B | C | D |
|---|---:|---:|---:|---:|
| Planned initial requests | 8 | 8 | 8 | 8 |
| Real-alert attempts, completions and reviews | 0 | 0 | 0 | 0 |
| Real-alert generated tokens and estimated generation cost | 0 | 0 | 0 | 0 |

A replay-only invocation checked the actual live store for all 32 pinned requests. It returned 32 misses, zero hits and zero generation attempts. The CLI returned exit code 1 because no request could be satisfied from the store. This records the current cache state while successful real-alert replay remains pending. [Live cache inspection](live_cache_inspection.json)

The original two synthetic attempts remain intact. The first returned HTTP 400. The second produced one accepted response with 10 located citations and 4,796 tokens, including 3,408 input, 756 output and 632 thinking tokens. Its open-ended phrase did not support the additional assertion of an explicitly unknown end. Common prompt and serialized schema overhead are included in input demand. Real-alert output adequacy, latency, truncation, extraction accuracy, cache replay and differences between A/B/C/D remain unmeasured. The eight paired inputs remain fixed, with no replacement or held-out accuracy claim. [Original smoke](../phase11/live_pilot_report.json)

## Reproduction in PowerShell

Run from the TransitKG root with the existing dependencies. Supply the dedicated reader in the process environment for graph commands. The following uses the existing local Windows credential provisioned for this workspace.

```powershell
$env:PYTHONPATH = 'src;.phase2-deps'
$env:TRANSITKG_PHASE3_BUILD = (Resolve-Path 'data/normalized/build-5608c0d7d93b9c6200431b5c').Path
python -m transitkg.realtime.extract credentials
python -m transitkg.realtime.extract --key-slot 1 probe
$env:NEO4J_URI = 'neo4j://127.0.0.1:7687'
$env:NEO4J_DATABASE = 'transitkg-static'
$env:NEO4J_USERNAME = 'transitkg-grounding'
try {
    $readerSecret = (Get-Content -Raw "$env:LOCALAPPDATA/TransitKG-Neo4j-Grounding.dpapi").Trim() | ConvertTo-SecureString
    $env:NEO4J_PASSWORD = [System.Net.NetworkCredential]::new('', $readerSecret).Password
    python -m transitkg.validation.static_readiness lightweight
    python -m transitkg.realtime.ground build --report data/realtime/phase12_grounding_replay.json
    python -m transitkg.validation.static_readiness full
} finally {
    Remove-Item Env:NEO4J_PASSWORD -ErrorAction SilentlyContinue
    Remove-Variable readerSecret -ErrorAction SilentlyContinue
}
python -m transitkg.realtime.ground verify
python -m transitkg.realtime.ground stats
python -m transitkg.realtime.ground context 3fa4f635a65b0d317ece27aee4a553bd48c05ea9d2e3c13fba7af65ebfbe61e9
python -m transitkg.realtime.ground export --layer mention
python -m transitkg.realtime.ground export --layer comparison
python -m transitkg.realtime.extract plan --development --condition all --model-revision 3.0
python -m transitkg.realtime.ground_audit
python -m transitkg.realtime.extract verify
python -m unittest discover -s tests -t . -p 'test_*.py'
```

The live entry point below is pending authorization and quota verification. Use `--condition both` for the Phase 11 A/B pair. For C/D, select `gtfs_grounded` or `combined` and add `--static-transfer-covered` after verifying that scope. Repeating the same command resumes through the cache. `--replay-only` uses local evidence. The pinned model revision and output settings must match the initial runs.

```powershell
python -m transitkg.realtime.extract --project-config $verifiedQuotaFile run --development --condition both --model-revision 3.0 --confirmed-free-project --511-authorization $written511Clarification --auth-fallback --max-requests 16 --max-attempts 20 --workers 1 --max-tokens 250000 --duration 900
```

The optional project JSON has a `slots` object mapping slot numbers as strings to nonsecret project IDs and a `projects` object keyed by those IDs. Each profile contains `tier` set to `Free` and positive integer `rpm`, `tpm`, and `rpd`. The required `dashboard_evidence` object supplies a local `file` and its `sha256`. An optional `distribution_authorization` uses the same receipt format for the reviewed Google authorization. The file hashes verify the operator-supplied evidence bytes. Google project identity or entitlement cannot be derived from a successful model metadata response.

The working SQLite store retains previous policy versions for audit. The verification CLI checks content digests, schema, selector positions against the pinned source, and active text-context associations. Use `ground build --attempt N` to ground an individual accepted extraction; omit the flag for all accepted attempts. The full 154-text generation campaign was only planned. [Phase 13 handoff](phase13_temporal_contract.md)
