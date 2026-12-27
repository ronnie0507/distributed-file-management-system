from contextlib import nullcontext
from datetime import datetime
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tarfile
from types import SimpleNamespace
from uuid import UUID

from cryptography.exceptions import InvalidTag
import pytest

from backend import recovery
from backend.recovery import CHUNK, crypt


VERSION = UUID("3505bf15-50a7-4563-ae0a-edefe51d39ef")
CONTENTS = b"known file contents"
MAPPING = (VERSION, "version/object", sha256(CONTENTS).hexdigest(), len(CONTENTS))
SNAPSHOT = "2026-12-26T12:00:00+00:00"


def add_member(tar, name, contents):
    member = tarfile.TarInfo(name)
    member.size = len(contents)
    tar.addfile(member, io.BytesIO(contents))


def make_archive(tmp_path, key, *, manifest=None, duplicate=False):
    bundle = tmp_path / "bundle.tar"
    with tarfile.open(bundle, "w") as tar:
        add_member(tar, recovery.METADATA_DUMP, b"test database dump")
        add_member(tar, str(VERSION), CONTENTS)
        if duplicate:
            add_member(tar, str(VERSION), CONTENTS)
        if manifest is not None:
            add_member(tar, recovery.MANIFEST, json.dumps(manifest).encode())
    archive = tmp_path / "snapshot.dfms"
    crypt(bundle, archive, key)
    return archive


class ObjectReader(io.BytesIO):
    def release_conn(self):
        pass


class DrilledStore:
    def __init__(self):
        self.buckets = {}

    def bucket_exists(self, bucket):
        return bucket in self.buckets

    def create_bucket(self, bucket):
        self.buckets[bucket] = {}

    def put_object(self, *, bucket, object_key, data, **kwargs):
        self.buckets[bucket][object_key] = data.read()

    def get_object(self, *, bucket, object_key):
        return ObjectReader(self.buckets[bucket][object_key])


def stub_database(monkeypatch, rows):
    statements = []

    class Cursor:
        def execute(self, query):
            assert query == recovery.OBJECTS

        def __iter__(self):
            return iter(rows)

    class Connection:
        def execute(self, statement):
            query = statement.as_string() if hasattr(statement, "as_string") else statement
            statements.append(query)
            if query.startswith("SELECT pg_export_snapshot()"):
                return SimpleNamespace(fetchone=lambda: ("test-snapshot", datetime.fromisoformat(SNAPSHOT)))

        def cursor(self, *, name):
            return nullcontext(Cursor())

    monkeypatch.setattr(recovery.psycopg, "connect", lambda **db: nullcontext(Connection()))

    def pg_tool(command, db, *arguments):
        if command == "pg_dump":
            assert arguments[arguments.index("--snapshot") + 1] == "test-snapshot"
            Path(arguments[-1]).write_bytes(b"test database dump")

    monkeypatch.setattr(recovery, "pg_tool", pg_tool)
    return statements


def test_backup_authentication_detects_modified_archive(tmp_path):
    data = os.urandom(CHUNK + 9)
    key = os.urandom(32)
    original = tmp_path / "snapshot"
    encrypted = tmp_path / "encrypted"
    original.write_bytes(data)
    crypt(original, encrypted, key)
    assert encrypted.read_bytes() != data
    restored = tmp_path / "restored"
    crypt(encrypted, restored, key, decrypt=True)
    assert restored.read_bytes() == data
    with pytest.raises(FileExistsError):
        crypt(original, encrypted, key)
    damaged = bytearray(encrypted.read_bytes())
    damaged[100] ^= 1
    encrypted.write_bytes(damaged)
    with pytest.raises(InvalidTag):
        crypt(encrypted, tmp_path / "invalid", key, decrypt=True)


def test_backup_publishes_a_manifest_for_the_exported_snapshot(tmp_path, monkeypatch):
    key = os.urandom(32)
    work = tmp_path / "work"
    work.mkdir()
    archive = tmp_path / "snapshot.dfms"
    store = DrilledStore()
    store.buckets["source"] = {MAPPING[1]: CONTENTS}
    stub_database(monkeypatch, [MAPPING])

    recovery.backup({"dbname": "postgres"}, SimpleNamespace(bucket="source", object_store=store),
                    work, archive, key)

    authenticated_bundle = tmp_path / "snapshot.tar"
    crypt(archive, authenticated_bundle, key, decrypt=True)
    with tarfile.open(authenticated_bundle) as tar:
        _, members, snapshot_at = recovery.inspect_bundle(tar)
        assert snapshot_at == SNAPSHOT
        assert members[str(VERSION)].size == len(CONTENTS)
        assert set(members) == {str(VERSION)}


@pytest.mark.parametrize("legacy", [False, True])
def test_restore_verifies_objects_and_returns_evidence(tmp_path, monkeypatch, legacy):
    key = os.urandom(32)
    manifest = {"snapshot_at": SNAPSHOT, "object_bytes": len(CONTENTS), "version_count": 1}
    archive = make_archive(tmp_path, key, manifest=None if legacy else manifest)
    work = tmp_path / "work"
    work.mkdir()
    store = DrilledStore()
    statements = stub_database(monkeypatch, [MAPPING])

    evidence = recovery.restore({"dbname": "postgres"}, SimpleNamespace(bucket="live-data", object_store=store),
                                work, archive, key, "dfms_restore_drill01")

    assert evidence["event"] == "snapshot_restore_verified"
    assert evidence["snapshot_at"] == (None if legacy else SNAPSHOT)
    assert evidence["versions_verified"] == 1
    assert evidence["object_bytes_verified"] == len(CONTENTS)
    assert evidence["restore_seconds"] >= 0
    assert store.buckets == {"dfms-restore-drill01": {MAPPING[1]: CONTENTS}}
    assert any("UPDATE refresh_sessions" in statement for statement in statements)
    assert any("UPDATE upload_sessions" in statement for statement in statements)


@pytest.mark.parametrize("rows", [[], [MAPPING, MAPPING], [(*MAPPING[:3], 0)]])
def test_restore_refuses_metadata_mismatches_before_creating_bucket(tmp_path, monkeypatch, rows):
    key = os.urandom(32)
    archive = make_archive(tmp_path, key)
    work = tmp_path / "work"
    work.mkdir()
    store = DrilledStore()
    stub_database(monkeypatch, rows)

    with pytest.raises(ValueError, match="metadata|mapping"):
        recovery.restore({"dbname": "postgres"}, SimpleNamespace(bucket="live-data", object_store=store),
                         work, archive, key, "dfms_restore_drill01")
    assert store.buckets == {}


def test_duplicate_archive_member_is_rejected_before_database_use(tmp_path, monkeypatch):
    key = os.urandom(32)
    archive = make_archive(tmp_path, key, duplicate=True)
    work = tmp_path / "work"
    work.mkdir()
    store = DrilledStore()
    statements = stub_database(monkeypatch, [MAPPING])

    with pytest.raises(ValueError, match="duplicate member"):
        recovery.restore({"dbname": "postgres"}, SimpleNamespace(bucket="live-data", object_store=store),
                         work, archive, key, "dfms_restore_drill01")
    assert statements == []
    assert store.buckets == {}


def test_inventory_summary_omits_object_keys_and_identifiers(monkeypatch, capsys):
    orphan_key = "upload-parts/hidden-id/hidden-object"
    retained_key = "files/private-version/old-object"

    def execute(query, arguments=()):
        if query == recovery.OBJECTS:
            return [(VERSION, None, MAPPING[2], len(CONTENTS))]
        assert query == recovery.INVENTORY_CLASSIFICATION
        assert arguments == ([orphan_key, retained_key],)
        return [(orphan_key, "orphan_candidate"), (retained_key, "retained_evidence")]

    monkeypatch.setattr(recovery.psycopg, "connect", lambda **db: nullcontext(SimpleNamespace(execute=execute)))
    store = SimpleNamespace(object_keys=lambda bucket: iter([orphan_key, retained_key]))
    node = SimpleNamespace(bucket="private-bucket", object_store=store)

    with pytest.raises(SystemExit, match="2"):
        recovery.inventory({}, node, summary_only=True)

    assert json.loads(capsys.readouterr().out) == {
        "versions_verified": 0,
        "verification_failures": 1,
        "orphan_candidates": 1,
        "retained_evidence_objects": 1,
    }


def test_inventory_retained_evidence_is_not_an_orphan_finding(monkeypatch, capsys):
    evidence = "quarantine/private-version/previous-object"

    def execute(query, arguments=()):
        if query == recovery.OBJECTS:
            return []
        assert query == recovery.INVENTORY_CLASSIFICATION
        assert arguments == ([evidence],)
        return [(evidence, "retained_evidence")]

    monkeypatch.setattr(recovery.psycopg, "connect", lambda **db: nullcontext(SimpleNamespace(execute=execute)))
    node = SimpleNamespace(bucket="private-bucket", object_store=SimpleNamespace(object_keys=lambda bucket: iter([evidence])))
    recovery.inventory({}, node)

    output = capsys.readouterr().out
    assert "0 orphan candidates, 1 retained evidence objects" in output
    assert evidence not in output


@pytest.mark.parametrize("evidence_count", [None, 3])
def test_inventory_scheduler_accepts_old_and_new_summaries(monkeypatch, evidence_count):
    from scripts import schedule_orphan_inventory

    summary = {"versions_verified": 2, "verification_failures": 0, "orphan_candidates": 0}
    if evidence_count is not None:
        summary["retained_evidence_objects"] = evidence_count
    completed = SimpleNamespace(stdout=json.dumps(summary), returncode=0)
    monkeypatch.setattr(schedule_orphan_inventory.subprocess, "run", lambda *_args, **_kwargs: completed)

    assert schedule_orphan_inventory.run_inventory(["unused"]) == (0, summary)
