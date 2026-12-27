"""Encrypted, snapshot-consistent backups for the single logical MinIO cluster."""

import argparse
from datetime import datetime, timezone
import io
from itertools import batched
import json
import logging
import time
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import psycopg
from minio.error import S3Error
from psycopg import sql
from sqlalchemy.engine import make_url

if __package__:
    from .engines.storage import create_storage_registry
else:
    from engines.storage import create_storage_registry


CHUNK = 1024 * 1024
MAGIC = b"DFMS1"
MANIFEST = "manifest.json"
METADATA_DUMP = "metadata.dump"
VERSION_MEMBER = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
OBJECTS = """
    SELECT v.version_id, r.object_key, v.checksum, v.file_size
      FROM file_versions v JOIN files f USING (file_id)
      LEFT JOIN file_replicas r ON r.version_id = v.version_id AND r.status = 'VERIFIED'
      WHERE f.purged_at IS NULL ORDER BY v.version_id
"""
INVENTORY_CLASSIFICATION = """
    WITH listed AS (SELECT unnest(%s::text[]) AS object_key)
    SELECT listed.object_key,
           CASE
             WHEN listed.object_key IN (
                 SELECT details ->> 'previous_object_key'
                   FROM audit_logs WHERE action = 'replica_repaired'
             ) THEN 'retained_evidence'
             WHEN listed.object_key NOT LIKE 'files/%%'
              AND listed.object_key NOT LIKE 'upload-versions/%%'
              AND listed.object_key NOT LIKE 'upload-parts/%%' THEN NULL
             WHEN EXISTS (
                 SELECT 1 FROM file_replicas
                  WHERE object_key = listed.object_key AND status != 'DELETED'
             ) THEN NULL
             WHEN EXISTS (
                 SELECT 1 FROM upload_sessions
                  WHERE upload_id::text = split_part(listed.object_key, '/', 2)
                    AND state IN ('PENDING','COMMITTED','CANCELLED')
             ) THEN NULL
             ELSE 'orphan_candidate'
           END
      FROM listed
"""


def database_config():
    url = make_url(os.environ["DATABASE_URL"])
    return dict(host=url.host, port=url.port or 5432, user=url.username,
                password=url.password, dbname=url.database)


def pg_tool(command, db, *arguments):
    env = os.environ.copy()
    env.update(PGHOST=db["host"], PGPORT=str(db["port"]), PGUSER=db["user"],
               PGPASSWORD=db["password"], PGDATABASE=db["dbname"])
    subprocess.run([command, *arguments], env=env, check=True)


def crypt(source, target, key, decrypt=False):
    with source.open("rb") as inp, target.open("xb") as out:
        if decrypt:
            if inp.read(len(MAGIC)) != MAGIC:
                raise ValueError("Unknown archive format")
            nonce = inp.read(12)
            remaining = source.stat().st_size - len(MAGIC) - 12 - 16
            if remaining <= 0:
                raise ValueError("Truncated archive")
            inp.seek(-16, 2)
            mode = modes.GCM(nonce, inp.read(16))
            inp.seek(len(MAGIC) + 12)
            transform = Cipher(algorithms.AES(key), mode).decryptor()
        else:
            nonce = os.urandom(12)
            remaining = source.stat().st_size
            transform = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
            out.write(MAGIC + nonce)
        transform.authenticate_additional_data(MAGIC)
        while remaining:
            block = inp.read(min(CHUNK, remaining))
            if not block:
                raise ValueError("Truncated archive")
            out.write(transform.update(block))
            remaining -= len(block)
        out.write(transform.finalize())
        if not decrypt:
            out.write(transform.tag)


def read_object(store, bucket, object_key, expected_hash, size, destination=None):
    reader = store.get_object(bucket=bucket, object_key=object_key)
    digest = sha256()
    received = 0
    try:
        while block := reader.read(CHUNK):
            digest.update(block)
            received += len(block)
            if destination is not None:
                destination.write(block)
    finally:
        reader.close()
        reader.release_conn()
    if digest.hexdigest() != expected_hash or received != size:
        raise ValueError("Object length or SHA-256 mismatch")


def backup(db, node, directory, archive, key):
    dump = directory / METADATA_DUMP
    bundle = directory / "snapshot.tar"
    with psycopg.connect(**db) as connection, tarfile.open(bundle, "w") as tar:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        snapshot, snapshot_at = connection.execute(
            "SELECT pg_export_snapshot(), statement_timestamp()"
        ).fetchone()
        pg_tool("pg_dump", db, "-Fc", "--no-owner", "--no-acl", "--snapshot", snapshot, "-f", str(dump))
        tar.add(dump, arcname=dump.name)
        count = 0
        total_bytes = 0
        with connection.cursor(name="versions") as cursor:
            cursor.execute(OBJECTS)
            for version, object_key, checksum, size in cursor:
                if object_key is None:
                    raise RuntimeError(f"Version {version} lacks a verified replica")
                path = directory / str(version)
                with path.open("xb") as destination:
                    read_object(node.object_store, node.bucket, object_key, checksum, size, destination)
                tar.add(path, arcname=path.name)
                path.unlink()
                count += 1
                total_bytes += size
        manifest = json.dumps({
            "snapshot_at": snapshot_at.astimezone(timezone.utc).isoformat(),
            "version_count": count,
            "object_bytes": total_bytes,
        }).encode("utf-8")
        member = tarfile.TarInfo(MANIFEST)
        member.size = len(manifest)
        tar.addfile(member, io.BytesIO(manifest))
    temp = archive.with_name(archive.name + "." + uuid4().hex + ".partial")
    try:
        crypt(bundle, temp, key)
        bundle.unlink()
        crypt(temp, bundle, key, decrypt=True)
        with tarfile.open(bundle) as tar:
            inspect_bundle(tar)
        # Atomic publication without replacing a previous backup.
        os.link(temp, archive)
    finally:
        temp.unlink(missing_ok=True)
    print(f"Encrypted and authenticated a PostgreSQL snapshot and {count} versions")


def inspect_bundle(tar):
    """Accept only regular files with unique, expected names. Older bundles omit the manifest."""
    members = {}
    for member in tar:
        if (not member.isfile() or member.name in members or member.size < 0
                or (member.name not in (METADATA_DUMP, MANIFEST) and not VERSION_MEMBER.fullmatch(member.name))):
            raise ValueError("Archive has an unexpected or duplicate member")
        members[member.name] = member
    dump = members.pop(METADATA_DUMP, None)
    if dump is None or dump.size == 0:
        raise ValueError("Archive lacks a metadata dump")
    manifest_file = members.pop(MANIFEST, None)
    snapshot_at = None
    if manifest_file is not None:
        if manifest_file.size > 4096:
            raise ValueError("Archive manifest is oversized")
        with tar.extractfile(manifest_file) as source:
            manifest = json.load(source)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("snapshot_at"), str):
            raise ValueError("Archive manifest lacks a snapshot timestamp")
        snapshot_time = datetime.fromisoformat(manifest["snapshot_at"])
        if snapshot_time.utcoffset() is None:
            raise ValueError("Archive snapshot timestamp must specify a timezone")
        snapshot_at = snapshot_time.astimezone(timezone.utc).isoformat()
        if (type(manifest.get("version_count")) is not int or manifest["version_count"] != len(members)
                or type(manifest.get("object_bytes")) is not int
                or manifest["object_bytes"] != sum(member.size for member in members.values())):
            raise ValueError("Archive manifest does not match the object inventory")
    return dump, members, snapshot_at


def verify_mappings(rows, members):
    """Match the full archived object inventory to the restored database before writing any objects."""
    remaining = set(members)
    for version, object_key, checksum, size in rows:
        name = str(version)
        if not object_key or name not in remaining or members[name].size != size:
            raise ValueError(f"Archive object mapping could not be verified for version {name}")
        if not re.fullmatch(r"[0-9a-f]{64}", checksum or ""):
            raise ValueError(f"Invalid stored checksum for version {name}")
        remaining.remove(name)
    if remaining:
        raise ValueError("Archive contains versions absent from restored metadata")


def restore(db, node, directory, archive, key, target):
    started = datetime.now(timezone.utc)
    start_time = time.monotonic()
    if not re.fullmatch(r"dfms_restore_[a-z0-9]{6,24}", target) or target == db["dbname"]:
        raise ValueError("Use a new database name like dfms_restore_drill01")
    bucket = target.replace("_", "-")
    if bucket == node.bucket:
        raise ValueError("Restore must use a bucket separate from the configured bucket")
    store = node.object_store
    bundle = directory / "snapshot.tar"
    crypt(archive, bundle, key, decrypt=True)
    with tarfile.open(bundle) as tar:
        dump_member, members, snapshot_at = inspect_bundle(tar)
        if store.bucket_exists(bucket):
            raise ValueError("Restore bucket exists")
        dump = directory / METADATA_DUMP
        with tar.extractfile(dump_member) as src, dump.open("xb") as dst:
            shutil.copyfileobj(src, dst, CHUNK)
        with psycopg.connect(**db, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(target)))
        target_db = dict(db, dbname=target)
        pg_tool("pg_restore", target_db, "-d", target, "--no-owner", "--no-acl",
                "--single-transaction", "--exit-on-error", str(dump))
        with psycopg.connect(**target_db) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            with connection.cursor(name="validate_versions") as cursor:
                cursor.execute(OBJECTS)
                verify_mappings(cursor, members)
            connection.execute("UPDATE refresh_sessions SET revoked_at = now() WHERE revoked_at IS NULL")
            connection.execute("UPDATE upload_sessions SET state = 'EXPIRED' WHERE state IN ('PENDING','CANCELLED')")
            store.create_bucket(bucket)
            with connection.cursor(name="restore_versions") as cursor:
                cursor.execute(OBJECTS)
                for version, object_key, checksum, size in cursor:
                    with tar.extractfile(members[str(version)]) as data:
                        store.put_object(bucket=bucket, object_key=object_key, data=data,
                                         size_bytes=size, checksum=checksum, content_type="application/octet-stream")
                    read_object(store, bucket, object_key, checksum, size)
    return {
        "event": "snapshot_restore_verified",
        "archive": archive.name,
        "snapshot_at": snapshot_at,
        "restore_started_at": started.isoformat(),
        "restore_finished_at": datetime.now(timezone.utc).isoformat(),
        "restore_seconds": round(time.monotonic() - start_time, 3),
        "database": target,
        "bucket": bucket,
        "versions_verified": len(members),
        "object_bytes_verified": sum(member.size for member in members.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore", "inventory", "schedule"))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--target", default="")
    parser.add_argument("--isolated", action="store_true", help="Confirm both restore endpoints are isolated from live traffic")
    parser.add_argument("--summary-only", action="store_true", help="Emit aggregate inventory counts without object details")
    args = parser.parse_args()
    if args.summary_only and args.operation != "inventory":
        parser.error("--summary-only is valid only for inventory")
    if args.operation == "restore" and not args.isolated:
        parser.error("Restore requires --isolated and separate PostgreSQL and MinIO infrastructure")
    if args.summary_only:
        logging.disable(logging.CRITICAL)
    try:
        nodes = create_storage_registry().configured_nodes
        if len(nodes) != 1 or nodes[0].node_name != "minio-cluster":
            parser.error("Requires compose.cluster.yml with a single logical MinIO cluster")
        db = database_config()
        if args.operation == "inventory":
            inventory(db, nodes[0], summary_only=args.summary_only)
            return
    except Exception:
        if not args.summary_only:
            raise
        parser.exit(1, "Inventory failed before a complete report was available.\n")
    if not args.archive or not args.key_file:
        parser.error("Provide --archive and --key-file")
    key = bytes.fromhex(args.key_file.read_text().strip())
    if len(key) != 32:
        parser.error("Key must contain 32 bytes in hexadecimal")
    if args.operation == "schedule":
        interval = int(os.getenv("BACKUP_INTERVAL_SECONDS", "86400"))
        if interval < 60 or not args.archive.is_dir():
            parser.error("Supply a backup directory and an interval of at least 60 seconds")
        while True:
            name = datetime.now(timezone.utc).strftime("dfms-%Y%m%dT%H%M%SZ.dfms")
            try:
                with TemporaryDirectory() as temp:
                    backup(db, nodes[0], Path(temp), args.archive / name, key)
            except Exception:
                logging.exception("Backup failed")
                time.sleep(min(300, interval))
            else:
                time.sleep(interval)
    with TemporaryDirectory() as temp:
        if args.operation == "backup":
            backup(db, nodes[0], Path(temp), args.archive, key)
        else:
            evidence = restore(db, nodes[0], Path(temp), args.archive, key, args.target)
            print(json.dumps(evidence))


def inventory(db, node, *, summary_only=False):
    """Report candidates only. An object can appear before its transaction commits."""
    with psycopg.connect(**db) as connection:
        missing, candidates, checked, retained = 0, 0, 0, 0
        for version, object_key, checksum, size in connection.execute(OBJECTS):
            if not object_key:
                missing += 1
                if not summary_only:
                    print(f"Missing verified mapping for {version}")
                continue
            try:
                read_object(node.object_store, node.bucket, object_key, checksum, size)
            except (S3Error, ValueError) as exc:
                missing += 1
                if not summary_only:
                    print(f"Version {version} failed verification ({type(exc).__name__})")
            else:
                checked += 1
        for names in batched(node.object_store.object_keys(node.bucket), 500):
            # Check audit evidence and active references in the same database snapshot.
            for name, classification in connection.execute(INVENTORY_CLASSIFICATION, (list(names),)):
                if classification == "retained_evidence":
                    retained += 1
                elif classification == "orphan_candidate":
                    if not summary_only:
                        print("Unreferenced object candidate", name)
                    candidates += 1
        if summary_only:
            print(json.dumps({
                "versions_verified": checked,
                "verification_failures": missing,
                "orphan_candidates": candidates,
                "retained_evidence_objects": retained,
            }))
        else:
            print(
                f"Checked {checked} versions, {missing} verification failures, "
                f"{candidates} orphan candidates, {retained} retained evidence objects"
            )
        if missing or candidates:
            raise SystemExit(2)


if __name__ == "__main__":
    main()
