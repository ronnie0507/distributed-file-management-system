# PostgreSQL point-in-time recovery

[`compose.pitr.yml`](../compose.pitr.yml) provisions a separate PostgreSQL 16 server with continuous WAL archiving and an isolated restore service. Use it as a standalone Compose file with a new project name. The primary has dedicated data and archive volumes and no published port. The restore service requires the `restore` profile, mounts the archive read-only, and uses a separate data volume with networking disabled.

PITR covers database state. Choose a matching object recovery point and verify file-version checksums and access before serving recovered DFMS metadata. Keep the paired PostgreSQL and MinIO workflow in the [disaster recovery runbook](disaster-recovery.md) for a coordinated snapshot. [PostgreSQL continuous archiving and PITR](https://www.postgresql.org/docs/16/continuous-archiving.html)

## Prepare an isolated primary and base backup

Create an ignored `.env.pitr-drill` file containing a disposable `DFMS_PITR_POSTGRES_PASSWORD`. The examples use the default `pitr_admin` user and `file_metadata` database. Use synthetic data for a drill. A separate staging rollout can populate this primary through a controlled migration or logical restore. This stack starts from a fresh PostgreSQL cluster.

```powershell
$pitr = @('-p', 'dfms-pitr-drill01', '--env-file', '.env.pitr-drill', '-f', 'compose.pitr.yml')
docker compose @pitr config --quiet
docker compose @pitr up -d --wait --build postgres-pitr
```

From a trusted operator shell in the repository, create a marker table and make a base backup. Run the backup tool as the `postgres` OS user against the primary's local socket. Use a new base backup ID each time. The tool takes a physical backup with streamed WAL, verifies its manifest and data with `pg_verifybackup`, and publishes it to `/pitr/base/<id>`. [PostgreSQL pg_basebackup](https://www.postgresql.org/docs/16/app-pgbasebackup.html) · [PostgreSQL pg_verifybackup](https://www.postgresql.org/docs/16/app-pgverifybackup.html)

```powershell
docker compose @pitr exec -T -u postgres postgres-pitr psql -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -c "CREATE TABLE pitr_drill_markers (label text PRIMARY KEY); INSERT INTO pitr_drill_markers VALUES ('base');"
docker compose @pitr exec -T -u postgres postgres-pitr dfms-pitr-basebackup drill_base_01
```

## Drill a recovery point

Apply a marker after the base backup and create a named restore point. Apply a later write that should be absent from the recovered database. Force a WAL segment switch on the drill primary and verify that the segment containing the restore point reached the archive. A `pg_stat_archiver` record and a published segment provide archival evidence. Replay proves archive continuity. [PostgreSQL backup control functions](https://www.postgresql.org/docs/16/functions-admin.html#FUNCTIONS-ADMIN-BACKUP)

```powershell
docker compose @pitr exec -T -u postgres postgres-pitr psql -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -c "INSERT INTO pitr_drill_markers VALUES ('before_target');"
$markerWal = docker compose @pitr exec -T -u postgres postgres-pitr psql -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -Atc "SELECT pg_walfile_name(pg_create_restore_point('before_later_write'));"
docker compose @pitr exec -T -u postgres postgres-pitr psql -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -c "INSERT INTO pitr_drill_markers VALUES ('after_target');"
docker compose @pitr exec -T -u postgres postgres-pitr psql -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -c "SELECT pg_switch_wal();"
docker compose @pitr exec -T -u postgres postgres-pitr psql -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -c "SELECT archived_count, last_archived_wal, last_archived_time, failed_count, last_failed_wal FROM pg_stat_archiver;"
docker compose @pitr exec -T -u postgres postgres-pitr test -f "/pitr/wal/$markerWal"
```

Check the exit code after each command. Repeat the archive file check until it succeeds. If archiving fails or the file stays absent, diagnose the archiver and available space before starting restore.

Set the recovery point in `.env.pitr-drill`. Use the selected base backup and either the restore point name shown below or `DFMS_PITR_TARGET_TIME` in UTC with whole seconds, such as `2026-12-26T12:00:00Z`. Select a target after the base backup has completed and within the available archived WAL. The server uses the base backup's timeline and pauses at its target for read-only validation. [PostgreSQL recovery target settings](https://www.postgresql.org/docs/16/runtime-config-wal.html#RUNTIME-CONFIG-WAL-RECOVERY-TARGET)

```dotenv
DFMS_PITR_BASE_ID=drill_base_01
DFMS_PITR_TARGET_NAME=before_later_write
```

Use a fresh restore data volume. The restore command verifies the base backup again and refuses a non-empty destination. Retain any failed target for diagnosis. Set `DFMS_PITR_RESTORE_TARGET` to a new suffix, such as `02`, to allocate another restore volume in the same project for a retry.

```powershell
docker compose @pitr --profile restore up -d --no-deps --build postgres-pitr-restore
docker compose @pitr --profile restore logs postgres-pitr-restore
docker compose @pitr --profile restore exec -T -u postgres postgres-pitr-restore psql -h /tmp -X -v ON_ERROR_STOP=1 -U pitr_admin -d file_metadata -c "SELECT pg_is_in_recovery(), pg_get_wal_replay_pause_state(), pg_last_xact_replay_timestamp(); SELECT label FROM pitr_drill_markers ORDER BY label;"
```

Require recovery to be active and `pg_get_wal_replay_pause_state()` to report `paused`. For the sample named target, expect exactly `base` and `before_target`. Inspect the drill primary separately to confirm `after_target` was committed there. For a timestamp drill, capture the transaction times on either side of the selected point. Record the base ID, target, archived WAL segment, database image version, replay result, last recovered marker, and elapsed time until validation. [PostgreSQL recovery control functions](https://www.postgresql.org/docs/16/functions-admin.html#FUNCTIONS-RECOVERY-CONTROL)

The isolated named-target drill on December 26, 2026 verified the physical backup, replayed WAL segment `000000010000000000000003`, and paused at `before_later_write`. The recovered database contained `base` and `before_target`. The later committed marker was absent.

## Operate the archive

- Schedule and verify base backups, then retain all WAL needed by each retained base to reach its promised recovery window. Set an alert for archive failures and stale archive timestamps during writes. Track space for WAL, backup generation and restore data separately. `DFMS_PITR_ARCHIVE_TIMEOUT` defaults to `60s`. Measure archive lag during drills to establish the actual database recovery point.
- Keep the physical backup and WAL in access-controlled, encrypted off-host storage with a tested copy-back procedure. The Compose volume is host-local. Retain source PostgreSQL major version, image configuration, and required extensions with the recovery record. Provision credentials separately from the archive.
- Approve a matched database and object recovery point, then reconcile object references and business state before cutover. The sample restore service is an inspection endpoint. Any promotion, application routing, replay of queued jobs or changes to a data-bearing volume belong to a separate cutover procedure.
