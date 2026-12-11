# TransitKG Phase 10 · Preprocessing input contract

Phase 10 consumes the Phase 9 archive and change ledger. Phase 9 provides acquisition, validation, provenance, and deterministic comparison. Subsequent extraction, semantic normalization, grounding and dynamic graph work have their own contracts. [Phase 9 report](phase9_realtime_collection_report.md)

## Load and lineage

- Open the SQLite archive with `transitkg.realtime.archive.Archive`. `payload` stores an exact BLOB, byte count, and SHA-256. `observation` links the raw object to its kind, source, validation or ordering status, known feed semantics, original timestamp, decoded UTC generation time, and provenance. `request` and `run` record live activity. A verified `payload()` read checks SHA-256 and byte length. `checked_feed()` checks envelope metadata against the payload.
- The source string `511-sf-bay:servicealerts:RG:json` identifies provider, the service-alert resource, regional scope and format. The feed compatibility tuple is `[GTFS-RT version, provider FeedVersion or null, "FULL_DATASET"]`. Replay additionally partitions by historical or live kind. The nearby static release reference identifies the pinned grounding context. Check its readiness via Phase 8 when opening grounding sessions.
- A run uses a UUID4 and each network attempt uses its own UUID4. A live observation hashes `[source, request_id]` in the `live-observation` domain. A historical observation hashes `[source, payload_sha256, declared_download_date_or_null]` in the `historical-observation` domain. Renamed files with identical bytes and declared day replay the same observation. Historical source names, known date, import time, and nullable capture time remain available. Live request start and response receipt, provider generation, archive publication and future alert operational times carry different fields.
- Include eligible full-snapshot alerts from each chosen observation stream. Keep quarantined evidence addressable by payload identity. Investigate unsupported, stale or inconsistent records as separate data-quality cases. Treat multiple observations as repeated evidence and choose versions according to the downstream sampling plan. Retain valid records with missing Cause, Effect, ActivePeriod, description or unfamiliar extensions.

## Versioned logical hashing

The raw hash is SHA-256 over exact archived bytes. All logical digests use SHA-256 over the ASCII encoding of compact JSON `["transitkg-realtime-v1", domain, value]`. Object keys sort by Unicode code point. Strings use JSON ASCII escapes with no Unicode normalization. JSON integer tokens use exact Python integers. Decimal or exponent tokens use exact coefficients and exponents with redundant trailing coefficient zeros removed. Decimal and exponent spellings representing the same exact decimal map together. Integers and decimal tokens remain distinct. Booleans, numbers, strings, null, empty arrays, empty strings and empty objects keep their types. Missing object keys stay missing. Arrays preserve order, unknown fields are included, and duplicate JSON keys fail validation. Raw bytes preserve every original token spelling.

| Domain | Input |
|---|---|
| `alert-identity` | `[source, exact provider ID]` |
| `body` | The complete parsed `Alert` object |
| `alert-version` | `[source, exact provider ID, body hash]` |
| `header-description` | Object containing present `HeaderText` and `DescriptionText` values |
| `selectors` | Object containing present `InformedEntity` |
| `active-period` | Object containing present `ActivePeriod` |
| `envelope-without-timestamp` | Whole parsed feed with only `Header.Timestamp` removed |

Identifiers retain case and whitespace, including the Paseo Grande ID's trailing space. Alert hashes exclude the feed timestamp. Distinct source IDs can have exactly identical bodies and remain separate alert identities. Body and field hashes identify acquisition content. A future extraction cache requires an explicit preprocessing version and all other effective inputs, including TTS policy, model, prompt, output schema, grounding context and static release, and the temporal reference context.

## Comparison and routing

The replay and compare commands emit the contract, source, kind, prior and current observation IDs, provider generation gap, counts and one ledger row per source ID. Each row has `alert_id`, `identity`, `classification` and nullable prior or current field and content hashes. Classifications are `NEWLY_OBSERVED`, `MODIFIED`, `UNCHANGED`, `MISSING_FROM_LATER_SNAPSHOT`, and `REAPPEARED`. `history` can recover first and latest presence, first recorded absence, and first and latest observation and count for each version. Observation IDs link back to payloads and receipts.

For modifications, `changes` contains path components using strings for object keys and integers for array positions. Each entry provides `old_present` and `new_present` plus corresponding existing values. The positional representation can show movement as change, so use the accompanying `array_membership` multiset details to identify exact added/removed selector and period occurrences. Preserve these type differences and presence flags after reading the report. `changed_fields`, `text_changed` and `structured_or_other_changed` describe which evidence changed.

| Field | Potential downstream review |
|---|---|
| HeaderText, DescriptionText | Text extraction |
| TtsHeaderText, TtsDescriptionText | TTS evidence and extraction-input policy |
| InformedEntity | Entity grounding and scope |
| ActivePeriod | Structured temporal validation |
| Cause, Effect | Structured enum decoding and impact semantics |
| SeverityLevel | Severity metadata |
| Url | Evidence and provenance |
| Unfamiliar fields | Version-aware interpretation or explicit review |

Field hints are routing evidence. For example, a structured target or time change can invalidate a previously extracted interpretation even if its text hash is stable. The four changed-ID candidates carry exact-body, text, agency, selector, URL, enum and period evidence. Maintain separate source identities and review possible relationships when constructing splits or future event hypotheses.

## Structures and temporal inputs

- Preserve the complete `HeaderText`, `DescriptionText`, TTS and other translated fields, including order, original language tags, duplicate strings, blank text and embedded multilingual content. Preserve the raw whole object for audit. Optional exact string reuse needs links back to every occurrence and tag. The 53368 case carries conflicting date evidence within the provider text. The Caltrain platform change relies on its header even with an empty description.
- InformedEntity observed five structures: agency, agency/route, agency/stop, agency/route/stop, and agency/trip/stop. Treat fields inside a selector as conjunctive and separate entries as alternatives. Keep original selector order and duplicates. Derived duplicate removal may compare exact canonical tuples and must carry original indices and multiplicity. Detect empty and missing route IDs separately, preserve exact string types, and retain nested `TripId` and `ScheduleRelationship` alongside any later version fields. Batch-resolution support is useful for `SF_16976` (303 occurrences) and `SF_16815` (152). Structured selectors can disagree with text. Keep affected, replacement, and alternative boarding locations distinct.
- Decode numeric Cause, Effect, SeverityLevel, and Trip ScheduleRelationship against the applicable published GTFS-Realtime spec in a separate derived layer. Preserve unknown enumerations and extension content as provided. Keep an absent field distinct from an explicit enum default, null, blank or empty array. Missing metadata is provider- and agency-dependent. [GTFS-Realtime proto](https://gtfs.org/documentation/realtime/proto/)
- Preserve every ActivePeriod entry, open endpoint and original order. Phase 10 should label each interval's source and semantics, distinguish provider communication windows from reported operational impact and collection time, and handle selected dates, recurring daily or weekday windows, permanent assertions and unresolved open-ended times separately. Resolve text against an explicit agency locale and timezone context such as the verified schedule timezone, preferably an IANA identifier, with daylight-saving and rollover handling and original text retained. Do not infer a year or start date from the import, request or generation time alone.
- Regression fixtures are the complete original November and December snapshots identified by the two SHA-256 values in the Phase 9 report. Use the three AC grounding cases, Mission Boulevard selector tuples, the large selector collections, empty-route cases, trip-specific platform instruction, fourteen distinct periods, all recurring windows, the alternative boarding pair, the selector/text mismatch, permanent closure language, and multilingual conflicts. Routine tests also use explicitly synthetic inputs to exercise missing and malformed cases, repeat and reappearance, and unsupported modes.

## Experimental inclusion and leakage

Use shared eligible observation and split manifests across text-only, schema-aware, GTFS-grounded, GTFS plus schema-aware, and deterministic baseline conditions. Preserve raw and structured fields for audit and appropriate conditions. The text-only input view contains only the designated text fields and experimental inputs. Keep structured reference labels, source shortcuts and grounding results outside that view. Phase 9 evidence supplies no final gold or silver labels. Review per-agency missing-metadata coverage before drawing conclusions about effectiveness from selectively available silver labels.

Keep all observations and revisions of the same provider identity in one split. Build split groups that also keep shared body/text, possible reissues and known near-duplicate event families together when they would leak repeated evidence. Version the grouping policy, identify uncertain relationships, and choose time-aware splits with checks for repeated events spanning the cutoff. A provider ID remains distinct even when evaluation groups bundle multiple IDs. Count independent examples according to the split and sampling contract. Keep temporal conflicts, missing structured fields and ambiguous grounding cases in the eligible corpus where the task permits them.

Provider coverage varies with agency and time. The two historical captures constrain only their endpoints in time, and the live pilot covers a short window. An alert's appearance, omission, reappearance or reused identifier can reflect publication behavior. Preserve uncertainty and source relationships before making operational assertions. GTFS Schedule continues to own the static grounding entities and links.
