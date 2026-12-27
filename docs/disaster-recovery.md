# DFMS disaster recovery

## Backup scope

The optional `compose.backup.yml` overlay runs `backend/recovery.py` against the single logical MinIO cluster in `compose.cluster.yml`. Each archive contains a PostgreSQL logical dump and the verified bytes for every file version whose file has not been purged. The dump and object inventory use the same PostgreSQL snapshot. Temporary upload parts are outside the backup, so in-progress uploads must restart after recovery. A backup fails if a required version lacks a verified replica or its bytes fail the size or SHA-256 check.

New archives include the snapshot timestamp, version count and total object bytes in the authenticated bundle. Earlier `DFMS1` archives remain readable and report a null snapshot timestamp.

| Domain | Current coverage | Remaining deployment work |
| --- | --- | --- |
| PostgreSQL | Snapshot-consistent logical dump of the application database. Separate [PITR tooling](postgres-pitr.md) provides verified physical base backups and WAL replay. | Deploy and schedule the physical backup workflow, protect off-site copies and validate server-role provisioning |
| MinIO | Verified bytes for versions referenced in the snapshot | Independent off-site copies, bucket policy and identity recovery, and retention for deletion or corruption incidents |
| RabbitMQ | Application jobs and outbox records in PostgreSQL | Export broker definitions, inventory recoverable jobs and validate replay before workers resume |
| etcd | Cluster bootstrap configuration in source | Decide which state must survive a disaster and test supported snapshot restore where required |
| Identity and configuration | Application records and versioned deployment configuration | Protected key, credential and Firebase configuration recovery with separate drill identities |
| Incident evidence | Structured restore verification and application logs | Centralized, access-controlled storage and retention policy |

## Backup operation

Use the cluster deployment's `.env` file and Compose project. Set `DFMS_BACKUP_DIR` to an existing, access-controlled destination that supports hard links and `DFMS_BACKUP_KEY_FILE` to a protected file containing 32 key bytes in hexadecimal. Keep a recoverable copy of the key separate from the archives. Use a protected container host for temporary plaintext archive data and reserve space for the complete bundle.

```powershell
$stack = @('-p', 'dfms-cluster', '--env-file', '.env.cluster', '-f', 'docker-compose.yml', '-f', 'compose.cluster.yml', '-f', 'compose.backup.yml')
docker compose @stack config --quiet
docker compose @stack up -d --build backup
docker compose @stack logs backup
```

Substitute the existing cluster's actual project and environment file. `BACKUP_INTERVAL_SECONDS` defaults to 86400. Track the most recent successfully published archive and alert on missed backups. Set retention and establish protected off-site copies before treating the scheduled output as site recovery coverage. Keep at least one previously validated generation available when pruning.

## Scheduled orphan inventory

Build the backup image with the current code before scheduling reports. From the repository root, run the optional inventory reporter against the existing single logical MinIO cluster. Substitute the same Compose project and environment file used by the cluster. A daily interval is shown below. Omit `--interval-seconds` to run once, including from an external scheduler.

```powershell
docker compose @stack build backup
python scripts/schedule_orphan_inventory.py --project dfms-cluster --env-file .env.cluster --interval-seconds 86400
```

Each completed check emits one JSON line with its status and aggregate counts for verified versions, verification failures, and orphan candidates. Reports exclude object keys, filenames, and credentials. A one-off check exits `0` for a clean report, `2` for findings, or `1` when it could not complete. The loop waits until each scan finishes before scheduling the next one. Run a single scheduler during a low-traffic window, since checksum verification reads stored objects.

Treat orphan results as candidates for investigation. An upload can be between its storage write and metadata commit during the scan. The inventory only reads metadata and stored objects. Confirm authoritative file, replica and upload state, and apply the required grace period before any separately authorized remediation. Track failed or missed reports alongside findings.

## Isolated restore drill

1. Choose a permitted archive copy and a new Compose project for the drill. Prepare a separate, ignored environment file such as `.env.drill` with disposable PostgreSQL and MinIO credentials, an existing archive directory, and access to the appropriate archive key. For `DATABASE_URL`, use the drill project's `postgres` hostname and its bootstrap `POSTGRES_DB` value. Set `MINIO_BUCKET` to a bootstrap bucket name distinct from the new restore bucket. Check that shell environment variables do not override the drill settings. Use project-scoped volumes with no shared binds or external volumes from the source stack.
2. Start only the drill's PostgreSQL and MinIO services. Keep the gateway, API and workers stopped until the restored data has passed verification.

   ```powershell
   $drill = @('-p', 'dfms-restore-drill01', '--env-file', '.env.drill', '-f', 'docker-compose.yml', '-f', 'compose.cluster.yml', '-f', 'compose.backup.yml')
   docker compose @drill config --quiet
   docker compose @drill up -d --wait postgres storage-edge
   docker compose @drill ps
   ```

3. Verify the four MinIO members are online and able to form a write quorum. Select a fresh target name matching `dfms_restore_[a-z0-9]{6,24}`. The restore uses the same name with hyphens for the bucket. `--isolated` confirms that the operator has checked both endpoints. Replace the sample archive name with the approved copy's name.

   ```powershell
   docker compose @drill run --rm --no-deps --build -T backup python -u recovery.py restore --isolated --archive /backup/dfms-20261226T120000Z.dfms --key-file /run/secrets/backup_key --target dfms_restore_drill01
   ```

4. Require exit code zero and save the `snapshot_restore_verified` JSON line with the drill record. The CLI verifies archive authenticity, validates the object inventory against the restored database, and reads back every version to check size and checksum. It revokes restored refresh sessions and expires unfinished upload sessions. On failure, keep the environment isolated and inspect the error. The target can contain a partial restore and must remain out of service. Use a fresh target for a retry and clean up failed drill resources after evidence is collected.
5. Point a drill-only API at the new database and bucket, using isolated identity configuration and signing keys. Start with `DFMS_RECOVERY_MODE=read-only` and keep workers stopped. Application writes return HTTP 503 in this mode. Existing users can still sign in, refresh, log out, and exercise permitted reads. Verify schema access with the intended role, compare file and permission counts, test owner and share access, test denial to an unrelated account, and download representative current and historical versions. Change to `DFMS_RECOVERY_MODE=normal` and recreate the drill backend for a new test upload and download. For worker recovery, verify broker definitions and review pending jobs and outbox state before starting one worker in the isolated stack.
6. Record the incident cutoff and declaration time, the last recovered test marker, and the time when core workflows passed. Cross-check the recovered state against the marker and generate the timing report below.

### Recovery timing evidence

Save the single `snapshot_restore_verified` JSON line from step 4 in a UTF-8 file. Supply the incident or simulated drill start as the cutoff and declaration time. Supply the time when core workflows passed in the isolated environment as the validation time. Use timestamps with an explicit timezone. The values below are examples.

```powershell
python scripts/drill_report.py --restore-event restore-event.json --incident-at 2026-12-26T12:30:00Z --validated-at 2026-12-26T12:50:00Z
```

The report records the measured snapshot age at the incident cutoff as `rpo_seconds` and the end-to-end time from incident declaration to validation as `rto_seconds`. `restore_command_seconds` measures the restore command alone. The result describes the observed drill and includes no target or service commitment. For an older archive without a verified snapshot timestamp, `rpo_seconds` is null. Missing or conflicting evidence produces an `incomplete` or `invalid` report. The CLI exits `0` for complete evidence, `1` for incomplete evidence, and `2` for invalid evidence. Retain the report and marker evidence without credentials or user file contents.

### Read-only drill checks

Set `DFMS_RECOVERY_MODE=read-only` before starting the API and workers. Recreate services when changing modes. Workers started in recovery mode pause before processing jobs. Stop any previously running writers separately. Only existing linked identities can sign in with their stored roles. Sessions and audit records still require database writes.

With heartbeats paused, recovery downloads may try stale nodes still marked healthy with verified replicas. DFMS checks the entire object's length and SHA-256 before returning any range. Inspect `replica_integrity_failed` audit entries by request or job ID. Recovery reads preserve replica, heartbeat and availability metadata even when bytes fail verification.

## Incident recovery and cutover

- Assign an incident lead and identify whether the failure affects a process, node, data set, site or credentials. Preserve logs and mount mappings. Freeze writes and destructive maintenance when data integrity is uncertain. Verify the actual active database and storage volumes before changing credentials or deployment configuration.
- Select the latest known-good recovery point from validated archives and restore on clean infrastructure. Recover identity, storage configuration and required coordination state before opening traffic. Review queued work against PostgreSQL job and outbox state. During suspected corruption, preserve the original object or volume and verify a separate recovered copy before serving it.
- Require snapshot and workflow validation before cutover. Enable verified reads first, then controlled writes, then workers and bulk traffic. Track authorization failures, request errors, queue age and storage integrity. Keep original volumes and known-good backups until recovery is signed off.

Record deployment-specific recovery objectives after isolated end-to-end drills with representative data. Repeat after changes to storage topology, schema compatibility or backup tooling.
