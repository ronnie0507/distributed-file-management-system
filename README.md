# Distributed File Management System

DFMS keeps file metadata in PostgreSQL and versioned bytes in MinIO. Users
can resume uploads, share files, recover earlier versions and inspect activity.
Administrators can review accounts, capacity, request pressure and replica health.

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
- [ ] Live PostgreSQL/MinIO integration verification (Docker engine unavailable)

## Phase 5 - Coordination and Reliable Processing

- [x] Transactional outbox for durable job publication
- [x] RabbitMQ durable queues, publisher confirms, manual acknowledgements, and dead-letter routing
- [x] Fenced PostgreSQL job and per-file work leases for multi-worker execution
- [x] Leased etcd storage membership and recovery-coordinator election
- [x] Reconciliation, integrity verification, replica repair, and soft-delete cleanup jobs
- [x] Unit coverage for duplicate delivery, retry, lease takeover, broker failure, and quorum loss
- [ ] Live PostgreSQL/RabbitMQ/etcd integration verification (Docker engine unavailable)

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

Set `FIREBASE_PROJECT_ID` and the `VITE_FIREBASE_*` client values in `.env`
from the same Firebase project. The backend verifies ID tokens against
Firebase's public signing certificates, so normal sign-in does not require a
service-account key. Optionally set `FIREBASE_SERVICE_ACCOUNT_JSON` (or
`GOOGLE_APPLICATION_CREDENTIALS`) to enable revoked-token checks. Never commit
service-account credentials.

### Frontend workspaces

The React frontend provides protected `/app` and `/admin` workspaces. After
Firebase authentication, the backend-returned DFMS role determines the
destination: administrators go to `/admin`; viewer, editor, and manager roles
go to `/app`. Both workspaces use the authenticated file APIs. The user
workspace supports file listing, search, upload, download, deletion, and version
history; the admin workspace also displays system-wide files and storage-node
health. API authorization remains enforced by the backend.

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
