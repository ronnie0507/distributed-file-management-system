# Distributed File Management System

DFMS keeps file metadata in PostgreSQL and versioned bytes in MinIO. Users
can resume uploads, share files, recover earlier versions and inspect activity.
Administrators can review accounts, capacity, request pressure and replica health.

[Quick start](#quick-start) · [Interface tour](#interface-tour) · [Architecture](#architecture) · [Disaster recovery](#disaster-recovery-architecture)

![DFMS homepage with a luminous file orbit and glass navigation](docs/screenshots/home.jpg)

## Interface tour

On the homepage, move the pointer to tilt the
file illustration and shift the light behind it. Scroll through **How it works**
to follow a file from a private workspace to verified copies and shared access.
The homepage and workspace have pause controls for decorative motion. DFMS
also respects the system’s reduced-motion preference.

The screenshots below use sample accounts, files and storage metrics.

### Workspace overview

Open a recent upload to inspect its details, or select a summary card to browse
files, folders, storage analytics or shared items. The overview shows recent
activity alongside storage by file type. When a workspace has more than 100
files, the storage summary labels the subset it analyzed.

![Workspace overview showing recent uploads, storage by type and activity](docs/screenshots/overview.jpg)

### My Files

Search by name, filter by type or switch between list and grid views.
Select a file to preview it, inspect its versions or manage sharing. On narrow
screens, file actions appear below each filename.

![My Files in list view with folders, filters, availability and file actions](docs/screenshots/files.jpg)

<details>
<summary>View the mobile file browser and sign-in screen</summary>

<img src="docs/screenshots/mobile.jpg" alt="Mobile file list with actions below each filename" width="320">

![Sign-in screen with account creation and password recovery](docs/screenshots/sign-in.jpg)

</details>

### Admin console

Check backend readiness, node capacity, replication jobs and transfer limits.
Expand **File integrity report** to see versions with missing, damaged or
insufficient copies. The report uses stored verification records. **Refresh**
updates the dashboard and user list, and a warning appears if cluster data
cannot be refreshed.

Admins can search across owners and filenames, page through results in groups
of 50, review audit events and manage user roles and sessions.

![Admin console showing storage health, job counts and request admission](docs/screenshots/admin.jpg)

## Project scope — distributed storage and file metadata management

### What makes DFMS distributed?

- **Storage** — In independent-node mode, one file version can have full copies
  on multiple MinIO nodes. The replication factor is a target. Each copy has
  its own location and verification state. In cluster mode, MinIO distributes
  data across drives behind one endpoint and DFMS tracks that endpoint.
- **Processing** — API requests and background copies run in separate processes.
  RabbitMQ delivers jobs. PostgreSQL leases and fencing tokens prevent a worker
  that lost its lease from finalizing stale work.
- **Coordination** — Three etcd members track leased storage membership and
  elect a recovery coordinator. Two members are needed for quorum. Loss of
  quorum pauses leader-only maintenance.
- **Boundary** — PostgreSQL is the central metadata authority. The local
  setup demonstrates distributed processes and storage on one host. It does
  not implement a sharded metadata database or automatic site failover.

### How does DFMS manage file metadata?

The API resolves a logical file ID to a version, then resolves that version to
a verified storage location. This separation lets users organize, search and
share files without copying their contents for each change.

| PostgreSQL records | What they answer |
| --- | --- |
| `files`, `folders`, `user_stars` | Who owns the file, what is it called, where does it appear, and what are its current version, size, upload state and availability? |
| `file_versions` | Which immutable revisions exist, when were they created and what size and SHA-256 digest should each have? |
| `file_replicas`, `storage_nodes`, `node_health` | Which node and object key hold each copy, was it verified and how recently was the node healthy? |
| `permissions`, `audit_logs` | Who has access, when does a grant expire and what actions were recorded? |
| `upload_sessions`, `legacy_upload_requests`, `replication_jobs`, `outbox_events` | Which transfers can resume, which requests already succeeded and which copies still need work? |

For example, renaming **Atlas.pdf** updates its display name while its file ID,
version checksum and stored bytes stay the same. Sharing adds a permission.
If one copy goes missing, the replica record identifies the affected version.
A worker can check another copy against that version's checksum, write a
replacement and update the location without changing the user's filename.

## How DFMS addresses common distributed storage failures

DFMS combines established storage techniques so operators can trace what
happened to a file, recover a verified copy and investigate the failure.
The project focuses on gaps that can arise when the upload API, metadata
database, message broker and object store fail independently.

| Industry challenge | How our DFMS addresses it |
| --- | --- |
| Silent data corruption | SHA-256 verification detects corrupted replicas and triggers repair. |
| Blind replication | Health-aware and capacity-aware node selection. |
| Loss of evidence during repair | Preserves corrupted objects for investigation in independent-replica mode. |
| Duplicate uploads during network failures | Idempotent and resumable uploads. |
| Metadata and storage inconsistency | Transactional outbox and orphan object detection. |
| Reactive storage management | Predicts when storage nodes may run out of capacity. |
| Cascading failures | Circuit breakers, rate limiting and backpressure. |
| Limited repair transparency | Auditable repair history and administrative monitoring. |

### Evidence-preserving self-healing compared with S3, Ceph and Swift

| Feature | Amazon S3 | Ceph | OpenStack Swift | Your DFMS |
|---|---|---|---|---|
| Corruption detection | ✅ | ✅ | ✅ | ✅ |
| Self-healing | ✅ | ✅ Configurable | ✅ | ✅ |
| Preserves corrupted copies for investigation | Not publicly documented | Not standard behaviour | ✅ | ✅ |
| Explicit audit linking damaged and repaired objects | Not publicly documented | Not standard behaviour | Unverified | ✅ |

The comparison covers the public repair workflows described below and DFMS
in independent-replica mode. A documentation gap leaves internal behaviour unknown.

- **Amazon S3** checks data integrity and repairs lost redundancy. Its [data protection guide](https://docs.aws.amazon.com/AmazonS3/latest/userguide/DataDurability.html) does not describe customer access to damaged physical replicas or a repair log linking those replicas to their replacements.
- **Ceph** marks inconsistent copies in replicated pools as missing for recovery. The [Ceph Pacific repair guide](https://docs.ceph.com/en/pacific/rados/operations/pg-repair/) describes configurable automatic repair but does not specify a quarantine or linked audit record.
- **OpenStack Swift** [quarantines corrupt files](https://docs.openstack.org/swift/latest/overview_architecture.html#auditors) and replaces them through replication. This is an existing example of preserving damaged copies during repair.

### What makes DFMS evidence-preserving self-healing different?

DFMS combines three steps in one application-level workflow.

1. **Preserve** — Retain the corrupted object under its original key.
2. **Repair** — Create a replacement under a new key and verify its SHA-256 digest before switching to it.
3. **Trace** — Record both object keys, the file version, node ID and repair job in a single `replica_repaired` audit event.

An operator can use that event to find both copies and investigate the
damage while users continue to access the repaired file. This link between
the file's repair history and the retained bytes is the key distinction.

#### Example and limits

Suppose one copy of **Atlas.pdf** fails its SHA-256 check. In independent-node
mode, the [replication worker](backend/engines/replication.py) can repair it
from another verified copy. It writes the replacement under a new object key
and checks the result against the version's stored digest before switching
the replica record.

Retaining the old object consumes storage and requires
operator review. The old object has no write protection against later changes.
In cluster mode, MinIO manages drive-level healing internally.

### Other failure scenarios

| What can go wrong? | How DFMS responds | Remaining limitation |
| --- | --- | --- |
| An upload succeeds but the client loses the response. | The client can retry with the same upload operation ID or legacy idempotency key to avoid creating a duplicate. | A new identifier can represent a new upload. |
| The API commits metadata just before the broker goes offline. | PostgreSQL saves the pending replication event in the same transaction. The outbox publisher can deliver it when the broker recovers. | Copies may remain pending during the outage. |
| An interrupted operation leaves an object with no matching metadata. | The recovery inventory reports potential orphans for review against file records and repair history. | An unmatched key alone does not prove the object is safe to delete. |
| A storage node stops responding or approaches capacity. | Placement checks recent heartbeats and reserved capacity. The admin console estimates time to capacity from usage trends. | Estimates depend on declared capacity and recent growth. They cannot guarantee physical disk space. |

These controls use established industry practices. The project's contribution
is connecting them in one file management workflow with an audit trail.
The single-host deployment cannot demonstrate survival of a host or site
failure. See [resilience status](docs/resilience-status.md) for implementation
details and [recovery drills](docs/disaster-recovery.md) for validation steps.

## Architecture

```mermaid
flowchart LR
  UI[React client] --> Edge[Nginx] --> API[FastAPI]
  UI --> Auth[Firebase Authentication]
  API -->|verify identity| Auth
  API -->|sessions, metadata, jobs and outbox| PG[(PostgreSQL)]
  API -->|rate limits| Redis
  API -->|file bytes| Storage[(MinIO)]
  PG --> Publisher[Outbox publisher] --> MQ[RabbitMQ]
  MQ --> Worker[Replication worker]
  Worker --> PG
  Worker --> Storage
```

1. The API checks access and upload limits before accepting bytes. Resumable
   transfers use owner-scoped operation IDs. Legacy uploads can supply an
   `Idempotency-Key` to retry an uncertain result.
2. After verification, one database transaction records the version, its
   storage mapping and the work needed to replicate it. The outbox publisher
   uses broker confirms. Workers use leases, manual acknowledgments and retries.
3. Placement considers heartbeat freshness, capacity and reserve space.
   Independent replicas can be repaired from verified copies under fresh keys,
   preserving suspect bytes for review. Operators must review orphan reports
   before cleanup.

The default Compose topology uses separate MinIO instances. The cluster overlay
exposes a four-drive distributed MinIO deployment as **one logical endpoint**.
Three application replicas and four cluster drives are different storage models.
Both local configurations share a host and can fail together.

## Security and operational controls

- Firebase verifies identity. The backend checks roles, session validity,
  ownership and share permissions including expiry and revocation. The client
  holds access tokens in memory and uses an HttpOnly refresh cookie.
- PostgreSQL row-level policies use transaction-local user and session context.
  Provision the restricted API role as described in the [isolation guide](docs/resilience-status.md#api-isolation-on-postgresql).
  The backend remains trusted. Keep database and object endpoints private.
- Nginx limits request sizes and traffic. Redis token buckets, bounded transfer
  slots and optional per-user upload byte budgets control overload. Separate
  liveness, readiness and dependency checks help diagnose failures.
- SHA-256 checks detect changed content. The admin integrity report checks
  recorded replica state. Run inventory to check actual bytes. Audit events
  record operations including repair key changes.
- Use HTTPS outside localhost, supply credentials through private deployment
  configuration and store recovery keys separately from backup archives.

## Disaster recovery architecture

| Recovery path | Coverage | Validation |
| --- | --- | --- |
| Coordinated cluster backup | Optional backup overlay encrypts a logical PostgreSQL dump and verified bytes for every non-purged version from the same snapshot. | Restore into isolated volumes and check version counts, sizes, hashes and permissions. Restart interrupted uploads. |
| PostgreSQL point-in-time recovery | Separate PostgreSQL 16 stack archives WAL and takes physical base backups. | Replay to the chosen point in isolation and reconcile with matching MinIO objects before serving files. |

Keep writers and workers paused during validation. Use
`DFMS_RECOVERY_MODE=read-only` for API inspection. Check job and outbox state
before resuming delivery. The recorded local logical restore covered two files
and six versions. Off-site retention, independent failure domains, recovery
time and acceptable data loss still need deployment-specific testing.

See the [restore runbook](docs/disaster-recovery.md), [WAL replay procedure](docs/postgres-pitr.md)
and [resilience inventory](docs/resilience-status.md) for commands and limitations.

## Implementation history

## Phase 1 - Foundation

- [x] Architecture and engine responsibilities
- [x] PostgreSQL metadata schema
- [x] Docker Compose infrastructure
- [x] API specification and failure-handling design
- [x] FastAPI project skeleton

## Phase 2 - Networking and API

- [x] Nginx reverse proxy and request limits
- [x] Modular FastAPI route structure
- [x] Structured validation and HTTP errors
- [x] Planned file and node API endpoints
- [x] Focused API tests
- [ ] Verify each deployment against the topology and recovery runbooks

## Phase 3 - Engine Development

- [x] Metadata ORM models and database session factory
- [x] Owner-scoped metadata operations and upload-state transitions
- [x] Initial immutable file version recorded with metadata
- [x] Argon2 password hashing, signed JWTs, and file-role authorization
- [x] Authenticated file metadata, upload, download, and soft-delete API
- [x] MinIO streaming content with SHA-256 and a 25 MiB limit
- [x] Storage-node registration, health reporting, and deterministic replica targets
- [x] SHA-256-verified replication across independent storage endpoints
- [x] Durable replication jobs, bounded retries, and restart-safe leases
- [x] Availability states and verified-replica download failover
- [x] Health-based recovery and replacement-node repair
- [ ] Live PostgreSQL/MinIO integration verification

## Phase 5 - Coordination and Reliable Processing

- [x] Transactional outbox for durable job publication
- [x] RabbitMQ durable queues, publisher confirms, manual acknowledgements, and dead-letter routing
- [x] Fenced PostgreSQL job and per-file work leases for multi-worker execution
- [x] Leased etcd storage membership and recovery-coordinator election
- [x] Reconciliation, integrity verification, replica repair, and soft-delete cleanup jobs
- [x] Unit coverage for duplicate delivery, retry, lease takeover, broker failure, and quorum loss
- [ ] Live PostgreSQL/RabbitMQ/etcd integration verification

## Quick start

Prerequisites: Docker Desktop, Docker Compose, Python 3.11+, and Git.

```powershell
Copy-Item .env.example .env
```

Set `JWT_SECRET_KEY` and the database, storage, RabbitMQ, and etcd credentials in
`.env` to unique values before starting the services. Values in `.env.example`
are local-only placeholders, not production credentials. The etcd root password
and application service-account password must be different.

```powershell
docker compose up --build
```

### Firebase sign-in

Set `FIREBASE_PROJECT_ID` and `FIREBASE_API_KEY` in the ignored `.env` file from
the same Firebase project. Rename any old VITE_FIREBASE_API_KEY entry,
rebuild the web and API services, and retire previously distributed keys after
checking other clients. Use HTTPS outside localhost. The API handles passwords
and reset requests server-side and verifies ID tokens against
Firebase's public signing certificates, so normal sign-in does not require a
service-account key. Optionally set `FIREBASE_SERVICE_ACCOUNT_JSON` (or
`GOOGLE_APPLICATION_CREDENTIALS`) to enable revoked-token checks. Never commit
service-account credentials.

### Frontend workspaces

Open [the local gateway](http://localhost:8080) with the default Compose
settings. After Firebase sign-in, DFMS sends administrators to `/admin` and
viewers, editors and managers to `/app`. The API enforces permissions on
each request.

| Route | What you can do |
| --- | --- |
| `/`, `/login` | Explore the storage workflow, sign in, register or request a password reset. |
| `/app`, `/app/files` | Review activity, organize folders, preview files and restore versions. |
| `/app/recent`, `/app/starred`, `/app/shared` | Return to recent files, favorites and files shared with you. |
| `/app/uploads`, `/app/trash` | Track transfers, retry failed uploads and recover deleted files. |
| `/app/analytics`, `/app/activity` | Explore storage usage, upload trends and recorded actions. |
| `/app/settings` | Review your profile and manage your session. |
| `/admin` | Monitor storage and jobs, search across accounts and manage users as an administrator. |

### Local services

Compose initializes the legacy schema for a new PostgreSQL volume, then runs the
Alembic upgrades before starting the API and worker. The worker publishes
transactional outbox events to RabbitMQ and consumes durable jobs. A leased etcd
election selects one worker for health refresh and periodic reconciliation;
PostgreSQL remains authoritative for files, replicas, jobs, and worker fencing.
The worker provisions configured node records and checksum-verifies legacy
objects on node 1 for upgrade compatibility.

The local stack exposes:

- Nginx gateway: `http://localhost:8080`
- FastAPI documentation: `http://localhost:8000/docs`
- Gateway health endpoint: `http://localhost:8080/api/health`
- PostgreSQL: `localhost:5432`
- Redis: `localhost:6379`

RabbitMQ, etcd, and MinIO endpoints have no published host ports. RabbitMQ and
the three etcd members use a worker-only internal Compose network; the etcd
bootstrap creates a root account and a separate least-privilege worker account.
MinIO nodes have separate persistent volumes. Node 1 reuses the previous
`minio_data` volume; nodes 2 and 3 use new volumes. The three etcd members and
storage containers still share one Docker host/daemon, so this is a development
simulation, not physical fault tolerance. Three etcd members require two for
quorum; losing quorum pauses leader-only maintenance, while workers continue
processing already-published jobs using PostgreSQL fencing.

The default replication factor and active storage-node count are both three.
The optional fourth MinIO endpoint is a spare with its own volume. To activate
it for replacement-node recovery, set `STORAGE_NODE_COUNT=4` in `.env` and run
`docker compose --profile spare up --build`. With only three active nodes,
service remains readable from survivors but is `DEGRADED` until the failed node
recovers or a replacement is activated.

Replication failures are recorded in PostgreSQL `replication_jobs` and replica
state/error fields. Admins can retry a dead job with
`POST /api/nodes/replication-jobs/{job_id}/retry`. The worker claims jobs using
PostgreSQL row locks, expiring leases, and fencing tokens. Job delivery is
at-least-once: the outbox relay marks an event published only after a RabbitMQ
confirm, and a crash between broker confirmation and the database update can
publish a duplicate. Consumers deduplicate through the PostgreSQL job row and
per-file lease. Bounded job attempts end in the database `DEAD` state and
dead-letter queue; outbox publication retries during a broker outage.

Stop with `docker compose down`. Add `-v` only when intentionally deleting
development data.

Public registration creates viewer accounts only. To administer storage nodes,
promote a trusted account directly in PostgreSQL:

```sql
UPDATE users SET role = 'admin' WHERE email = 'trusted-admin@example.com';
```

Local validation uses SQLite and in-memory storage adapters:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m compileall -q backend tests
docker compose --env-file .env.example config --quiet
```

These checks do not replace live integration tests. If the Docker daemon is
unavailable, Compose startup, PostgreSQL migrations, RabbitMQ delivery, etcd
leases/election, and real multi-node transfers remain unverified.

## Resilience and recovery

See the [resilience inventory](docs/resilience-status.md) for health checks,
admission behavior and current architecture coverage. The [disaster recovery
runbook](docs/disaster-recovery.md) covers encrypted cluster backups, isolated
restores and the evidence to retain from each drill.
Use the [PostgreSQL PITR guide](docs/postgres-pitr.md) for verified physical
backups and WAL replay in a separate Compose project.

## Repository layout

See [docs/folder-structure.md](docs/folder-structure.md) for the target structure
and ownership split.
