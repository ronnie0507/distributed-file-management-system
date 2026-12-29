# DFMS resilience implementation status

This inventory maps the architecture handover's P0–P6 roadmap to the DFMS checkout based on `cecb2df` and the changes in this working tree. Status describes repository evidence. Verify the deployed topology and run the isolated drills before using it to make availability or durability commitments.

| Roadmap | Status | Current evidence and boundary |
| --- | --- | --- |
| P0: topology and data paths | Partially implemented | `docker-compose.yml` defines separate MinIO replicas. `compose.cluster.yml` defines a four-drive distributed MinIO deployment behind one application endpoint and uses separate volumes. Both definitions run on a single Compose host. Active mount mappings, initialized database credentials and physical failure domains require runtime verification. |
| P1: upload correctness and replay | Partially implemented | `api/routes/uploads.py` persists an owner-scoped operation ID, verifies bytes and commits metadata, replica state and outbox together. The React client can resend an identified part and retry a temporarily unavailable transfer with the same ID. The legacy multipart route supports the optional `Idempotency-Key` header to safely replay an ambiguous result. General metadata mutations lack a durable operation ledger. |
| P1: asynchronous delivery | Implemented in source | `engines/outbox.py`, `workers/outbox_publisher.py` and `messaging/rabbitmq.py` implement transactional intent, publisher confirms, bounded prefetch, manual acknowledgments and dead-letter routing. PostgreSQL job state and leases fence handled work. Verify redelivery and recovery with a live broker. |
| P2: rate limits and backpressure | Partially implemented | Nginx bounds request size and traffic at the edge. `api/rate_limit.py` enforces Redis token buckets by route class, IP and verified user where applicable, with class-wide limits and four upload and eight download slots per API process. Thresholds are initial settings. Per-user upload byte limits are opt-in. Tenant-wide quotas, adaptive concurrency and deployment load calibration are pending. |
| P3: dependency and process health | Partially implemented | Separate liveness, PostgreSQL readiness, and dependency health. PostgreSQL and MinIO calls have bounded timeouts or checkout limits. The Redis circuit short-circuits repeated connection failures and allows one recovery probe. Compose gates startup on migrations and the worker stops accepting deliveries on shutdown. Multi-host database failover and production alert routing are pending. |
| P4: placement and capacity | Partially implemented | Placement uses fresh heartbeats, declared capacity and a configurable reserve. The worker measures stored object usage. The admin console estimates usage growth and time to declared capacity. Physical failure domains and filesystem free-space or inode metrics still require deployment telemetry. |
| P4: object verification and reconciliation | Partially implemented | Workers verify SHA-256, mark failed replicas and schedule repair from verified sources. Periodic maintenance uses bounded batches and queues. Resumable cleanup checks authoritative session state. `backend/recovery.py inventory` reports orphan candidates. The opt-in scheduler in `scripts/schedule_orphan_inventory.py` reports aggregate findings. Replica repairs retain suspect bytes under their old keys. Evidence retention and release require operator review. |
| P5: backup and recovery | Partially implemented | A logical restore drill verified 2 files and all 6 versions in the verification stack. [PostgreSQL PITR](postgres-pitr.md) adds physical base backups and WAL replay in a separate Compose project. The API can run with `DFMS_RECOVERY_MODE=read-only` during validation. Off-site retention and deployment RPO/RTO still require operational decisions and drills. See [disaster recovery](disaster-recovery.md). |
| P6: optional extensions | Planned | Adaptive admission, self-healing action policies, risk-weighted audits, cross-site recovery, tenant fairness and a general operation ledger require architecture or product decisions. |

## API isolation on PostgreSQL

Apply Alembic revision `0009_workspace_rls` as the database owner. Configure a distinct `DFMS_API_DATABASE_URL` for login `dfms_api` on the same database, using a randomly generated password of at least 32 characters. Pass this URL and the owner's `DATABASE_URL` to a one-off `python provision_api.py` process from the backend directory. Repeat the grants after a restore. The script leaves existing passwords unchanged. Keep the owner URL in migration, backup and trusted worker processes. Never expose either URL to Vite.

Set `DFMS_REQUIRE_RLS=true` and supply `DFMS_API_DATABASE_URL` to Compose when recreating the API. Verify readiness. With enforcement enabled, the API refuses connections that bypass any of the 11 protected tables. Without these settings Compose retains its legacy owner connection for compatibility, which bypasses RLS. Preserve the settings on each deploy.

For an isolated verification stack, pipe `scripts/check_workspace_rls.py` into `docker exec -i dfms-cluster-verification-backend-1 python -`. The check uses synthetic identities in a rolled-back transaction. It exercises private rows, administrator access, mismatched sessions, viewer and editor shares, expiry and revocation.

Workspace policies use transaction-local identity and session settings supplied by the authenticated API. They guard against missing application filters. The API remains trusted to authenticate identities and manage users and sessions. A compromised backend, stolen database login or arbitrary SQL execution is outside that boundary. Keep PostgreSQL and storage endpoints private. Rotate any exposed credentials. Use HTTPS outside localhost.

## Verification and incident review

Run `python scripts/verify_topology.py` with Docker available. It reads only verification container, network and volume metadata. A passing report confirms the checked configuration, not disk independence, recoverability or MinIO quorum. Keep the timestamped JSON with drill records.

Use **Admin Console → File integrity report** to page through non-purged versions with no verified mapping, too few verified replicas or explicit corruption/missing flags. This includes Trash. The report reads stored metadata. Use inventory to verify the bytes. A verified row alone cannot establish that its node is online.

In independent-replica mode, repairs of corrupt or missing locations write to distinct keys. The old object is never overwritten by that repair. Successful switches record both keys in a `replica_repaired` system audit event. This is logical isolation, not a write-protected evidence vault. Check previous keys against audit history before treating inventory candidates as disposable. Cleanup of a current mapping does not remove prior evidence. No automatic purge of evidence is enabled.

Node health estimates use up to 360 readings within 24 hours. A trend needs a fresh observation and three distinct usable samples spanning at least five minutes. Positive growth yields a linear projection to configured capacity. A full node reports zero seconds. Forecasts do not override placement reserves.

Set `UPLOAD_USER_BYTE_CAPACITY` in bytes and `UPLOAD_USER_BYTE_REFILL_SECONDS` in seconds for the API. Zero capacity disables the additional limit by default. Allow room for multipart overhead. The Redis budget spans authenticated legacy uploads and resumable parts, counts retries and measures request bytes rather than retained disk space. Turning it on starts new upload request counters. HTTP 411 requires explicit length, 413 requires a smaller request and 429 indicates temporary exhaustion.

## Startup and overload monitoring

When all healthy storage heartbeats are stale or missing, replication waits 30–40 seconds before its next outbox delivery. This also applies when reclaiming an interrupted copy after its lease expires. Earlier attempts still count toward the retry limit. This wait does not claim a file lease or spend a copy attempt. After storage recovers, normal checks resume. Persistent loss of all healthy storage keeps jobs waiting, so inspect retry counts and heartbeats together. Actual copy failures, insufficient capacity and partial-node failures still have bounded retries.

The admin console reads `GET /api/admin/admission` on refresh. It reports decisions by policy and outcome since the responding API process started, plus its current upload and download slot use. It is not a cluster-wide traffic total. An unavailable snapshot is not evidence of zero rejections.

The inventory summary counts `retained_evidence_objects` separately from orphans. Archived object keys recorded as previous repair locations must be reviewed under the evidence retention policy. See the recovery runbook for deriving observed recovery timings from drill evidence.

## Operator checks

Readiness requires the database migration revisions to match the Alembic heads shipped with the API. If readiness fails after deployment, compare the target database's current revisions with the deployed heads before routing traffic. Liveness remains independent of PostgreSQL.

The admin console uses `GET /api/admin/operations` for global active, retrying and dead job counts, corrupt replicas, pending uploads, waiting outbox rows and oldest due lag in seconds. If lag grows, check publisher and broker health. Review failed jobs and integrity audit records before retrying repairs.

## Availability during dependency failures

| Dependency | Expected behavior | Where to check |
| --- | --- | --- |
| PostgreSQL | Readiness fails. Database-backed authorization and metadata operations fail closed. Recognized connectivity, pool, lock and statement timeout failures return `503` with `Retry-After`. Check authoritative state before repeating a write with an ambiguous result. | `/api/health/ready` and backend logs keyed by request ID |
| Redis | The API sheds admission-controlled traffic with `503` and `Retry-After`. Health probes remain available. Rate exhaustion on a client bucket returns `429`. | `/api/health/dependencies` and `dfms_admission_decisions_total` |
| RabbitMQ | PostgreSQL retains unpublished intent. Synchronous requests whose durable work is recorded in the outbox can proceed when other dependencies are healthy. Background work can lag. | RabbitMQ service health, outbox age, dead-letter queue and PostgreSQL job status |
| etcd | The worker pauses leader-only maintenance when it loses coordination. Already dispatched jobs use PostgreSQL leases and can continue subject to their own dependencies. | etcd member health and worker logs |
| MinIO | Metadata-only operations can remain available. Uploads need eligible storage and verified bytes. Download availability depends on the last known replica state and whether a replica can be read. In replica mode an upload acknowledgment covers the primary verified write and durable metadata. Additional replicas are asynchronous, and file availability reports the current state. In cluster mode MinIO controls quorum and healing. | Storage health and last heartbeat in the admin console, worker logs and MinIO quorum or healing tools |

`/api/health/live` checks the API process. `/api/health/ready` checks the metadata database. `/api/health/dependencies` is available on the direct backend listener or Compose network and is blocked by Nginx. Its storage status reflects fresh heartbeats from configured endpoints and the configured replication target. Use MinIO's own tools for drive quorum or healing status.

The Compose gateway supplies the trusted client address for IP admission and audit records. Keep direct access to the backend restricted. Set `DFMS_TRUST_X_REAL_IP=false` if requests can reach the API directly from untrusted clients. The standalone API defaults to using the socket peer address.

## Validation before rollout

Run the backend test suite, build the frontend and validate each intended Compose combination using an appropriate environment template. Run overload, broker redelivery, etcd quorum loss, storage outages and backup restore in a separate project with disposable data. Retain request IDs, queue age, last recovered test marker and observed recovery times in the drill record.
