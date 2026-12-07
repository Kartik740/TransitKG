# Static protection and versioning contract

## Authority boundaries

The regional GTFS Schedule release owns static entities and scheduled relationships. Neo4j and DuckDB must agree on the database identity, source snapshot, normalized build, graph-ready build, canonical contract, schema version and static digest before publishing grounded assertions. A failed gate blocks the affected operation and is recorded with its reason. Administrative access is reserved for approved maintenance. Ordinary grounding uses the verified dedicated reader and its encrypted local credential.

The release ID hashes the canonical JSON identity record. Source snapshot, normalized build, graph-ready build, graph schema, canonical-identity contract and static fingerprint have separate fields. Deployment identity and verification timestamps are separate from the deterministic release ID. Future event schema versions belong in independent manifests. Protect the checkout and the evidence files with local file permissions and reviewed version control. A self-described JSON digest provides integrity comparison against trusted evidence.

## Readiness policy

- **Lightweight** before opening an application grounding session and after reconnect or configuration change. It checks the published release and authorization evidence, current effective grants, exact principal roles, database ID, FeedSnapshot metadata and local artifact availability.
- **Full** at deployment and publishing boundaries, after suspected drift or significant failures, and as a periodic integrity audit under the operator's chosen cadence. It verifies checksums, schema catalog, exact graph cardinalities, all 13 partitions and the independently reconstructed fingerprint.
- **Manual maintenance audit** checks integrity with explicitly authorized administrative credentials while returning an audit status. Runtime readiness requires the dedicated reader. Never infer permission enforcement from read routing alone.

Lightweight readiness establishes compatibility and the relevant verified release status. Arbitrary property or edge drift can only be detected by full readback. Reassess effective grants after role changes. An administrator can still alter the graph, so retain independent checks and stop affected writes on any mismatch.

## Dynamic-placement options

| Concern | Same-database logical layer | Separate eventual event database |
|---|---|---|
| Static protection | Granular controls on static labels, relationship types, properties and privileges | Scope the event writer to its own database and use static read access across the interface |
| Traversal and grounding | Native event links to the existing canonical nodes | Join static canonical IDs in the application; ordinary relationships stay within one database |
| Transactions and updates | One database transaction for event and link writes | Explicit snapshot compatibility and retry/idempotency boundaries across services |
| Performance and operations | Fewer cross-layer graph round trips, greater mixed-graph policy and access complexity | Additional query orchestration, separate backup and monitoring boundaries |

The same-database approach remains a candidate pending production label/type review, a real restricted writer test and user approval. Use allowlisted create, delete and property grants on dynamic types, and prohibit static label changes, unauthorized traversal escalation, unsafe procedure execution and writes to static relationship types. Multi-label nodes, unlabeled nodes, inherited roles and effective privileges warrant explicit negative tests. Relationship-type privileges alone do not establish valid source and destination pairs. The application must validate endpoint classes, canonical scope, link direction, both nodes' release compatibility and whether a dynamic relationship may touch static nodes. Write application transactions through those checks and verify the entire mixed graph separately. [Neo4j role-based access control](https://neo4j.com/docs/operations-manual/current/authentication-authorization/manage-privileges/) · [Graph privileges](https://neo4j.com/docs/operations-manual/current/authentication-authorization/privileges-reads/)

The regional verifier remains strict. The synthetic mixed-policy verifier recognizes only explicit fixture labels, properties and directed endpoint combinations. It audits the entire mixed boundary, then runs the existing canonical serializer over static partitions. Static impersonation, unknown content or same-count corruption cause failure. These fixture cases establish behavior for the provisional policy. Production mixed content requires a separately versioned policy and access test.

## Schedule version changes

Resolve exact references within the pinned snapshot. Unknown, obsolete or externally mapped IDs remain ungrounded or unverified, with original selectors and release provenance retained. New or removed stops, changed routes, trip definitions, schedules and ID reuse require source comparison and identity reconciliation. Stable source IDs can refer to changed entities across schedules.

For a new release, acquire and checksum the source feed, normalize it, review mapping and entity changes, construct and fully verify a new target, and establish a new release ID and fingerprint. Assess the compatibility of earlier event assertions and preserve their original static release references. Switch the runtime only after matching graph and timetable build gates pass. Keep the previous release and deployment pointer for rollback. An individual unresolved alert never schedules a rebuild or creates a static record.

