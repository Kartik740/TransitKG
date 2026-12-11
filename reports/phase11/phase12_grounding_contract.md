# TransitKG Phase 12 · Canonical grounding handoff

Phase 12 takes Phase 11’s cited candidate events and resolves eligible mentions against the pinned static GTFS release. The Phase 11 pipeline has a verified synthetic Hydrogen result and real-corpus mock lineage regressions. Actual model performance on 511 text still needs a data-use-authorized pilot. [Phase 11 report](phase11_llm_extraction_report.md) · [Candidate schema](../../schema/candidate_extraction_v1.json)

## Input and evidence contract

Consume accepted `CANDIDATE` results by their extraction cache key and attempt ID. The candidate schema contains events, separate entity mentions, claim-level citations, scoped impacts, temporal expressions, and uncertainty. Event and mention IDs are local to a result. Scoped impacts may reference mentions only from their own event. Preserve their group membership when attaching canonical candidates. Keep generated candidate evidence separate from source provider fields and any later GTFS match.

Each source association links the extraction result to an original observation, payload SHA-256, entity index, exact provider alert identity, structural and normalized versions, and leakage group. Each citation gives the model input section, entry index and deterministically verified Unicode span. The Phase 11 association also records raw JSON paths and spans per matching original translation, or an explicit unresolved state. Recover raw evidence through Phase 9’s verified `Archive.payload()`. Reuse the published Phase 10 manifest and text policies when reconstructing the rendered context. Conflicting claims and missing facts remain distinct during grounding. [Preprocessing lineage](../phase10/phase11_extraction_contract.md) · [Protected sources](preprocessing_invariance_report.json)

## Resolution rules

| Mention | Grounding responsibility |
|---|---|
| Agency / operator | Resolve explicit names with source and regional scope. Preserve alternatives for shared or ambiguous agency names. |
| Route | Interpret a reported route label under agency scope and applicable static context. Preserve exact input text and ambiguous matches. |
| Stop or station | Treat public stop codes as external references until linkage is established. Keep station, platform and stop distinct. Use scoped lookups and return alternatives when unresolved. |
| Trip or train | Retain a train number or trip descriptor as evidence. Scheduled templates, service dates and particular operating instances require distinct resolution. |
| Direction / detour | Keep the exact route, direction and instruction scoped to that impact. Ground waypoints and landmarks separately from affected stops. |
| Alternative and replacement locations | Preserve alternative boarding, temporary replacement, and original or replacement platform roles. A successful match does not change the operational role. |

Attach the static release ID and method to every candidate mapping. The pinned release is `static-release-sha256-2a06587682b2cab7450d58da960c19b31976bcd162cb4049d2db999f0fae0a0e` and its verified fingerprint is `675d71bd4e8bd82ffc1ec0d8951ca527928ca4376c681e40193d14f451892e66`. Reuse the established read-only Neo4j interfaces for identifiers and local graph context, and DuckDB/Parquet for timetable and calendar constraints. Preserve unresolved, ambiguous, conflicting and missing states. Keep provider communication periods separate from text claims and leave final operational time decisions for temporal validation. [Static protection](../phase8/static_protection_contract.md)

## Controlled grounding context for Conditions C and D

Use a versioned context record with `static_release_id`, `candidate_generation_version`, `query_basis`, a bounded ordered list of candidate entities and roles, and deterministic provenance for each value. `query_basis` records permitted textual clues and context-construction policy. Each candidate carries a namespaced candidate ID, entity type, public names or labels returned from the pinned release, and match evidence or ambiguity status. Keep opaque database record references and diagnostic data outside model-facing text. Prefer candidate sets that present plausible alternatives. The model’s later selection still requires deterministic verification.

Generate the context from the designated text or another predeclared permissible query policy. Withhold Cause, Effect, InformedEntity, structured IDs, ActivePeriod and other target-bearing fields in the blinded conditions. Keep the experimental grounding context and the externally held structured selector evidence as distinct inputs. Condition C adds only the controlled static context to A. Condition D adds the same context and B’s semantic guidance. Use one schema and rendering policy across paired comparisons. Check the actual serialized requests for inadvertent leakage before live generation.

Extend the effective request cache identity with the exact rendered grounding context and its policy and static release hashes. Include temporal context and policy if used by the experiment. Invalidate reuse whenever the relevant inputs, schema, renderer, model, epoch, or policy change. Keep association mapping and cache content separate. The code already rejects grounding and temporal injection into A/B and exposes the deferred C/D identifiers for future implementation. [Controlled request construction](../../src/transitkg/realtime/extraction/contract.py)

## Regression and evaluation priorities

Preserve the affected/alternative distinction for Lundy & Concourse and Lundy & Commerce, and preserve the 60601 text claim even when the current provider selector omits it. Exercise distinct route-direction detours, multiple selected time windows, 53368’s conflicting dates, 50632’s unspecified replacement, the header-only Caltrain platform change, and high-cardinality SFMTA scopes. Check that stops, stations, routes and trips remain scoped to source agency and context, and that repeated or reissued alerts retain distinct lineage.

Use held-out groups when the evaluation protocol and corpus are ready. The Phase 11 development group selection already includes pilot planning, prompt/schema development and manual review; the published groups must stay connected across partitions. Measure canonical accuracy, ambiguity handling, unsupported assertions, role-aware entity and relationship metrics, and grounded-context leakage. Static scope, pinned release facts, text interpretations and operational validity require separate evidence. [Development selection and leakage](development_plan.json)
