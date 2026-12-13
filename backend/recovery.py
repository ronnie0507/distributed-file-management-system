"""Encrypted, snapshot-consistent backups for the single logical MinIO cluster."""

import argparse
from datetime import datetime, timezone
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
OBJECTS = """
    SELECT v.version_id, r.object_key, v.checksum, v.file_size
      FROM file_versions v JOIN files f USING (file_id)
      LEFT JOIN file_replicas r ON r.version_id = v.version_id AND r.status = 'VERIFIED'
      WHERE f.purged_at IS NULL ORDER BY v.version_id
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
    dump = directory / "metadata.dump"
    bundle = directory / "snapshot.tar"
    with psycopg.connect(**db) as connection, tarfile.open(bundle, "w") as tar:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        snapshot = connection.execute("SELECT pg_export_snapshot()").fetchone()[0]
        pg_tool("pg_dump", db, "-Fc", "--no-owner", "--no-acl", "--snapshot", snapshot, "-f", str(dump))
        tar.add(dump, arcname=dump.name)
        count = 0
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
    temp = archive.with_name(archive.name + "." + uuid4().hex + ".partial")
    try:
        crypt(bundle, temp, key)
        bundle.unlink()
        crypt(temp, bundle, key, decrypt=True)
        # Atomic publication without replacing a previous backup.
        os.link(temp, archive)
    finally:
        temp.unlink(missing_ok=True)
    print(f"Encrypted and authenticated a PostgreSQL snapshot and {count} versions")


def restore(db, node, directory, archive, key, target):
    if not re.fullmatch(r"dfms_restore_[a-z0-9]{6,24}", target) or target == db["dbname"]:
        raise ValueError("Use a new database name like dfms_restore_drill01")
    bucket = target.replace("_", "-")
    store = node.object_store
    if store.bucket_exists(bucket):
        raise ValueError("Restore bucket exists")
    bundle = directory / "snapshot.tar"
    crypt(archive, bundle, key, decrypt=True)
    with tarfile.open(bundle) as tar:
        dump = directory / "metadata.dump"
        with tar.extractfile("metadata.dump") as src, dump.open("xb") as dst:
            shutil.copyfileobj(src, dst, CHUNK)
        with psycopg.connect(**db, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(target)))
        target_db = dict(db, dbname=target)
        pg_tool("pg_restore", target_db, "-d", target, "--no-owner", "--no-acl",
                "--single-transaction", "--exit-on-error", str(dump))
        store.create_bucket(bucket)
        with psycopg.connect(**target_db) as connection:
            connection.execute("UPDATE refresh_sessions SET revoked_at = now() WHERE revoked_at IS NULL")
            connection.execute("UPDATE upload_sessions SET state = 'EXPIRED' WHERE state IN ('PENDING','CANCELLED')")
            count = 0
            with connection.cursor(name="restore_versions") as cursor:
                cursor.execute(OBJECTS)
                for version, object_key, checksum, size in cursor:
                    with tar.extractfile(str(version)) as data:
                        store.put_object(bucket=bucket, object_key=object_key, data=data,
                                         size_bytes=size, checksum=checksum, content_type="application/octet-stream")
                    read_object(store, bucket, object_key, checksum, size)
                    count += 1
    print(f"Verified {count} versions in database {target} and bucket {bucket}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore", "inventory", "schedule"))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--target", default="")
    args = parser.parse_args()
    nodes = create_storage_registry().configured_nodes
    if len(nodes) != 1 or nodes[0].node_name != "minio-cluster":
        parser.error("Requires compose.cluster.yml with a single logical MinIO cluster")
    db = database_config()
    if args.operation == "inventory":
        inventory(db, nodes[0])
        return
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
            restore(db, nodes[0], Path(temp), args.archive, key, args.target)


def inventory(db, node):
    """Report candidates only. An object can appear before its transaction commits."""
    with psycopg.connect(**db) as connection:
        missing, candidates, checked = 0, 0, 0
        for version, object_key, checksum, size in connection.execute(OBJECTS):
            if not object_key:
                missing += 1
                print(f"Missing verified mapping for {version}")
                continue
            try:
                read_object(node.object_store, node.bucket, object_key, checksum, size)
            except (S3Error, ValueError) as exc:
                missing += 1
                print(f"Version {version} failed verification ({type(exc).__name__})")
            else:
                checked += 1
        for name in node.object_store.object_keys(node.bucket):
            if not name.startswith(("files/", "upload-versions/", "upload-parts/")):
                continue
            if connection.execute("SELECT 1 FROM file_replicas WHERE object_key = %s AND status != 'DELETED'", (name,)).fetchone():
                continue
            upload_id = name.split("/")[1]
            if connection.execute("SELECT 1 FROM upload_sessions WHERE upload_id::text = %s AND state IN ('PENDING','COMMITTED','CANCELLED')", (upload_id,)).fetchone():
                continue
            print("Unreferenced object candidate", name)
            candidates += 1
        print(f"Checked {checked} versions, {missing} verification failures, {candidates} orphan candidates")
        if missing or candidates:
            raise SystemExit(2)


if __name__ == "__main__":
    main()
