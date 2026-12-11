# TransitKG Phase 11 · Evidence-backed candidate extraction

The extraction pipeline passed offline verification and a live synthetic smoke test with **Gemini 4 Hydrogen**. The provider returned a valid, evidence-locatable stop-closure candidate. The requested paired pilot on archived 511 alerts remains pending data-use authorization. The structured output, normalized source lineage, masked conditions, retry controls, persistent cache, and pilot plan are available. [Live evidence](live_pilot_report.json) · [Offline replay](offline_cache_replay.json) · [Phase 12 handoff](phase12_grounding_contract.md)

## Pinned source and reuse

Reviewed the Phase 10 report and Phase 11 contract, the published manifest and normalized schema, all seven JSON Lines tables, Phase 9 receipt and evidence access, the text projection and its newline and whitespace rules, normalized changes and leakage groups, and the Phase 8 static release and protection contract. Phase 11 reuses the Phase 9 read-only archive and typed JSON parsing, and the Phase 10 build verifier, text policies and fingerprints. The verified build is `f1359a457fcec2039a01c8e92ba88403d7b1f88e9f05eea8e9727cdade8a0fc6`. **Data provided by 511.org.** [Phase 10 report](../phase10/phase10_preprocessing_report.md) · [Phase 10 extraction handoff](../phase10/phase11_extraction_contract.md) · [Static protection](../phase8/static_protection_contract.md) · [Source verification](preprocessing_invariance_report.json) · [511.org](https://511.org/)

| Independently verified inventory | Count |
|---|---:|
| Pinned historical / live observations | 2 / 3 |
| Alert occurrences | 580 |
| Exact source identities | 152 |
| Phase 9 structural versions | 167 |
| Phase 10 normalized ID/content versions | 160 |
| Deduplicated normalized records | 159 |
| Default model text inputs | 154 |
| Preliminary leakage groups | 148 |
| Shared historical/live identities and text inputs | 115 each |

The archive still has the five original observations. The final Phase 10 verification rebuilt the normalized outputs from the pinned archive and matched all seven table checksums. Read-only lineage checks traversed original payload, entity index, structural version, normalized content and model text before any archived evidence was used in offline replay. [Archive and corpus verification](preprocessing_invariance_report.json)

## Gemini configuration, quotas, and data use

Official documentation accessed **11 December 2026**. The authenticated Models API reported `models/gemini-4-hydrogen`, model metadata version `3.0`, `generateContent` support, a unified context limit of 1,048,576 tokens, and a synchronous single-segment output limit of 65,536. The live response identified the model alias as `gemini-4-hydrogen`. The Python integration uses `google-genai 2.34.0`, synchronous stateless `v1beta:generateContent` and native JSON Schema output. Hydrogen supports LOW, MEDIUM, HIGH and XHIGH thinking. The default here is LOW. SDK retries, automatic continuation and function calling are disabled. The provider request declares no tools, grounding, URL fetching or prior conversation. [Model reference](https://aistudio.google.com/docs/models/gemini-4-hydrogen) · [Hydrogen parameter guide](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-4-hydrogen) · [Structured output](https://aistudio.google.com/docs/structured-output) · [Verified API contract](gemini_api_contract.json)

The primary key authenticated successfully, all three configured key entries parsed locally, and Git excludes `.env`. Credential values stay out of requests to the model, logs, cache identities and reports. Google enforces rate limits at project level. Reports from Free-tier projects showed **5 requests/minute, 250,000 input tokens/minute, and 20 requests/day**. Google directs users to the signed-in dashboard for their active limits. The synthetic smoke test used the confirmed Free-tier primary credential, one request per minute locally, and one attempt per invocation. [Google rate limits](https://aistudio.google.com/docs/rate-limits) · [Project dashboard](https://aistudio.google.com/rate-limit) · [December 10 public report](https://discuss.ai.google.dev/t/interactions-api-polling-get-interactions-id-counts-against-model-generation-rpm-rpd-limits/212080)

`--key-slot 1|2|3|4|5` selects a configured credential. `--auth-fallback` opts into trying configured backup credentials after explicit credential rejection, provided the caller confirms the Free tier for each selected account. The runner records each attempt and uses one persistent quota ledger across credential choices. It honors retry delays for transient rate limits and stops on quota exhaustion. The local hard-quota cooldown lasts 24 hours, which is conservative relative to the provider’s midnight-Pacific reset. Credential fallback is for authentication failure. Google’s API terms require express consent to exceed documented usage limits. [Google API Terms `2(d)](https://developers.google.com/terms#d_api_limitations) · [Retry guidance](https://aistudio.google.com/docs/troubleshooting#retry-strategy)

Google’s Free-tier terms allow product-improvement use and human review of submitted material in applicable jurisdictions. Paid services have separate processing terms and limited safety-related logging. The 511 agreement calls for written acceptance before sublicensing its data. The project has no confirmed authorization covering archived alert text under the Free-tier processing terms. The live calls contained fictional text only. To run the archived pilot, provide written authorization covering this use or an approved processing arrangement and its cost authorization, if applicable. [Gemini data-use terms](https://aistudio.google.com/docs/terms) · [511 Data Disseminator Agreement `2(c)](https://511.org/sites/default/files/pdfs/511_Data_Agreement_Final.pdf)

## Extraction contract and experiments

The local JSON Schema supports an empty event collection with a reason, one event, or several events. The vocabulary covers closures, relocations, detours, delays, cancellations, suspensions, schedule and platform changes, elevator or escalator outages, reduced service, accessibility disruptions and general information. Candidate types retain domain distinctions that a single GTFS Effect code could lose. Prose-derived cause and effect remain separate from withheld structured GTFS evidence. [Candidate extraction schema](../../schema/candidate_extraction_v1.json)

Each event groups separately cited claims, exact entity surface forms, reported identifiers, entity roles, scoped impacts, and temporal expressions. Mentions use local IDs and distinguish the operator, an affected entity, alternative boarding, replacement location, original or replacement platform, detour waypoint, and context. Direction, detour instructions, delay qualifiers, accessibility, permanence, and passenger instructions can be attached to a scoped impact. Competing temporal claims retain individual citations and explicit uncertainty. Each cited quote is verified against the exact input section and entry. Repeated occurrences require an explicit match index. Phase 10 source pointers and deterministic Unicode and newline mapping locate every applicable original translation occurrence. Quote location is evidence that text was present. Semantic correctness remains a separate review stage. [Validation and source mapping](../../src/transitkg/realtime/extraction/evidence.py)

| Condition | Effective input |
|---|---|
| A, text-only | Designated header and description entries, common prompt, and common machine-readable output schema |
| B, schema-aware | The same alert text, prompt and output schema, plus domain guidance |
| C, GTFS-grounded | Reserved for the Phase 12 context interface |
| D, combined | Reserved for the Phase 12 context and domain guidance |

Condition A sees the output field definitions. The experimental intervention is the extra semantic guidance in B. The serialized A/B requests exclude provider IDs, archive paths, selectors, structured enums, ActivePeriod, quality flags and grounding. TTS is opt-in and changes the effective input fingerprint. The common prompt treats alert text as data and directs exact citations without chat history or tools. The prompt uses no few-shot cases. [Prompt and request contract](../../src/transitkg/realtime/extraction/contract.py)

## Results, reliability, and cost

The first synthetic request returned HTTP 400. The revised native schema used fewer remote constraints and retained the stronger bounds and nullable reason enum in local validation. Conditioning instructions were also clarified. The exact incompatible keyword was not isolated. The second request returned HTTP 200 and validated on its first attempt under the revised configuration. Both receipts remain in the store. There were zero automatic retries and zero semantic repairs. 

The live candidate identified the fictional Cedar Square Stop closure, construction, Pine Library Stop as alternative boarding, and both the immediate and until-further-notice expressions. All citations located. The model also classified the fixed end as explicitly unknown. The quoted open-ended wording supports leaving the end unresolved, and the stronger uncertainty label warrants semantic review. The result did not add a fixed calendar date or a stop identifier. [Original results, latency, and qualitative review](live_pilot_report.json)

The successful request reported **3,408 input**, **756 output**, and **632 thinking** tokens, for **4,796 total**. Cached input was unreported. The provider request took **12.822 s** and local validation took **0.051 s**. Replay returned one cache hit, took about **55 ms** to revalidate, and made zero provider calls. The estimated cost on the confirmed Free-tier project is $0. The actual billed amount was unavailable. At the published paid standard rates, the successful request's reported usage would cost approximately **$0.0155**. This is one synthetic result and supports no paired quality or performance comparison. [Live pilot metrics](live_pilot_report.json) · [Pricing](https://aistudio.google.com/docs/pricing#gemini-4-hydrogen)

The offline real-lineage replay used clearly marked fixtures for Tilden Way and the two Cottle Escalator IDs. Two committed results were reused with **zero new generation attempts**. Tilden’s ordering-only structural versions retained one normalized version and one effective request. Both Cottle provider identities remain separately associated with the same stored extraction. All 13 archived live reorder occurrences were also covered by the pinned preprocessing evidence. [Offline cache and lineage receipts](offline_cache_replay.json)

## Pilot plan and research evaluation

The selected eight development inputs cover closure, relocation, multilingual date conflict, alternative boarding, a header-only platform change, recurring hours, a direction-specific detour, and a weather information notice. The plan includes **16 paired requests** for those inputs and **308 requests** for all 154 text inputs under A and B, before retries. The full-corpus plan has zero live attempts. Its token reservation is a conservative local proxy based on serialized request size plus a margin. The separate output-cap envelope is an operational bound and neither figure is a provider tokenizer count or an expected invoice. [Selected cases and plan measurements](development_plan.json)

The original Tilden Way text names routes 19, 51A, 663 and O. Its route mentions are therefore permissible in A/B without selectors. The Route 72 text gives direction-specific detours, while the 14 communication periods occur in separate structured evidence. The source regressions also cover the 60601 text/selector disagreement, explicit permanence and the exact Paseo Grande ID, SFMTA’s large scopes and missing Cause and Effect, and the Cottle reissue pair. The mock outputs establish mechanics and cannot be used as model-quality labels. The 148 groups in this already-inspected corpus are designated development-only for Phase 11. Later evaluation should report held-out precision, recall and F1 by entity and role, event and relationship classification, quotation support and unsupported assertion rate, alternative location accuracy, temporal expressions, downstream grounding and temporal accuracy, schema validity, usage, latency and incremental processing efficiency. [Development and leakage record](development_plan.json) · [Offline tests](automated_test_report.json)

## Durable storage and execution limits

Run and attempt rows reserve quota before dispatch. SQLite transactions store the sanitized effective request, original output text, token and finish metadata, validation, attempt timing, cache pointer and evidence links. A committed candidate is usable after restart. Interrupted attempts remain charged locally, receive an interrupted status at the next run, and never become cache entries. Cache reuse revalidates text citations and remaps each new source association. The request digest includes provider, exact model, metadata revision when available, epoch, API version, actual system and alert text, condition, prompt and guidance, local and remote schemas, generation settings, preprocessing and translation policies. It excludes source bookkeeping that cannot change the effective prompt. With an alias lacking immutable response version evidence, advance the explicit epoch after model changes or when comparing fresh reproducibility trials. [Extraction store](../../src/transitkg/realtime/extraction/store.py)

The runner enforces request, actual attempt, token reservation, time, retry, and shared quota bounds with one worker. Provider timeouts are set from the remaining execution window. Local token reservations are conservative estimates, with provider-reported total usage retained separately. Other applications' usage is visible only to the provider. Failure and safety statuses are separate from successful candidates. Force refresh creates a new attempt and preserves the previous valid cache pointer unless the refreshed candidate validates. No background job was scheduled.

## Static and source invariance

The pre-implementation live check returned `NEO4J_UNAVAILABLE`. The offline preflight and preceding Phase 10 live receipt establish the initial baseline. A live retry became available after implementation began. That retry and the final lightweight and full checks returned `READY`, with fingerprint `675d71bd4e8bd82ffc1ec0d8951ca527928ca4376c681e40193d14f451892e66`. Counts match 115,683 nodes and 242,491 relationships across 13 partition digests, six uniqueness constraints, seven application-defined range indexes, six constraint-owned indexes, and two token lookup indexes. Protected GTFS files and Phase 7 benchmark checksums matched. The Phase 9 SQLite bytes, original receipts and structural hashes and all Phase 10 derived artifact checksums matched. [Static receipts](static_invariance_report.json) · [Archive and preprocessing verification](preprocessing_invariance_report.json)

## Reproduction

From the repository root in PowerShell, install the extraction extra in the project environment, or use the project-local dependency directory already containing the pinned versions.

```powershell
# Install once into an active project virtual environment when needed.
python -m pip install -e '.[extraction]'

$env:PYTHONPATH = 'src;.phase2-deps'
$env:TRANSITKG_PHASE3_BUILD = (Resolve-Path 'data/normalized/build-5608c0d7d93b9c6200431b5c').Path
python -m unittest discover -s tests -t . -p 'test_*.py'
python -m transitkg.realtime.extract corpus
python -m transitkg.realtime.extract plan --condition both --model-revision 3.0
python -m transitkg.realtime.extract plan --development --condition both --model-revision 3.0
python -m transitkg.realtime.extract probe

python -m transitkg.realtime.extract run --smoke --condition text_only --model-revision 3.0 --replay-only --max-requests 1 --max-attempts 1 --max-output-tokens 2048
python -m transitkg.realtime.extract verify
python -m transitkg.realtime.extract stats
python -m transitkg.realtime.extract export
```

For a new synthetic smoke generation, replace `--replay-only` with `--confirmed-free-project --rpm 1 --tpm 250000 --rpd 20 --max-tokens 20000 --duration 80 --timeout 55 --retries 0`. Confirm the active dashboard quota before a larger run. For approved archived use, the development selection also needs `--511-authorization PATH` pointing to the written authorization. The live store's quota remains shared. For static reproduction, use the Phase 8 secure reader workflow. [Phase 8 readiness](../phase8/phase8_static_readiness_report.md)
