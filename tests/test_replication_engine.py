import hashlib
from collections.abc import Generator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import BinaryIO
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.database.base import Base
from backend.database.models import (
    FileMetadata,
    FileReplica,
    FileVersion,
    OutboxEvent,
    ReplicationJob,
    StorageNode,
    User,
)
from backend.engines.distribution import DistributionEngine
from backend.engines.files import FileEngine
from backend.engines.metadata import metadata_engine
from backend.engines.outbox import OutboxEngine
from backend.engines.replication import ReplicationEngine
from backend.engines.storage import ConfiguredStorageNode, StorageRegistry
from backend.messaging.rabbitmq import JobMessage
from backend.workers.outbox_publisher import OutboxDispatcher
from backend.workers.replication_worker import ReplicationWorker


CONTENT = b"durable verified replication"


class MemoryObjectReader(BytesIO):
    def release_conn(self) -> None:
        return None


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail_put = False

    def put_object(
        self,
        *,
        bucket: str,
        object_key: str,
        data: BinaryIO,
        size_bytes: int,
        content_type: str,
        checksum: str,
    ) -> None:
        if self.fail_put:
            raise OSError("temporary storage failure")
        content = data.read()
        assert len(content) == size_bytes
        self.objects[f"{bucket}/{object_key}"] = content
        assert content_type
        assert checksum

    def get_object(self, *, bucket: str, object_key: str) -> MemoryObjectReader:
        try:
            return MemoryObjectReader(self.objects[f"{bucket}/{object_key}"])
        except KeyError as exc:
            raise OSError("object is missing") from exc

    def remove_object(self, *, bucket: str, object_key: str) -> None:
        self.objects.pop(f"{bucket}/{object_key}", None)

    def health_check(self) -> None:
        return None

    def used_bytes(self, bucket: str) -> int:
        prefix = f"{bucket}/"
        return sum(
            len(content)
            for key, content in self.objects.items()
            if key.startswith(prefix)
        )


@dataclass
class ReplicationEnvironment:
    db: Session
    session_factory: sessionmaker[Session]
    distribution: DistributionEngine
    replication: ReplicationEngine
    file: FileMetadata
    nodes: list[StorageNode]
    stores: dict[str, MemoryObjectStore]
    storage: StorageRegistry
    job_id: UUID
    engine: object

    def add_node(self, name: str) -> StorageNode:
        node = self.distribution.register_node(
            self.db,
            node_name=name,
            node_address=f"{name}:9000",
            capacity_bytes=1024 * 1024,
        )
        self.distribution.record_heartbeat(
            self.db,
            node_id=node.node_id,
            status="healthy",
            latency_ms=1,
            used_bytes=0,
        )
        self.nodes.append(node)
        store = MemoryObjectStore()
        self.stores[name] = store
        configured = list(self.storage.configured_nodes)
        configured.append(
            ConfiguredStorageNode(
                node_name=name,
                node_address=f"{name}:9000",
                capacity_bytes=1024 * 1024,
                bucket="distributed-files",
                object_store=store,
            )
        )
        self.storage = StorageRegistry(configured)
        self.db.commit()
        return node

    def refresh_heartbeats(self, now: datetime) -> None:
        for node in self.nodes:
            node.last_heartbeat_at = now
        self.db.commit()

    def claim(self, now: datetime | None = None) -> UUID | None:
        job_id = self.replication.claim_next(self.db, now=now)
        self.db.commit()
        return job_id


@pytest.fixture
def replication_environment() -> Generator[ReplicationEnvironment, None, None]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = session_factory()
    distribution = DistributionEngine()
    replication = ReplicationEngine(
        distribution,
        heartbeat_ttl_seconds=120,
        lease_seconds=300,
    )
    owner = User(
        username="replica-owner",
        email="replica-owner@example.com",
        password_hash="not-used",
        role="viewer",
    )
    db.add(owner)
    db.flush()
    nodes: list[StorageNode] = []
    stores: dict[str, MemoryObjectStore] = {}
    configured_nodes: list[ConfiguredStorageNode] = []
    for index in range(1, 4):
        name = f"node-{index}"
        node = distribution.register_node(
            db,
            node_name=name,
            node_address=f"{name}:9000",
            capacity_bytes=1024 * 1024,
        )
        distribution.record_heartbeat(
            db,
            node_id=node.node_id,
            status="healthy",
            latency_ms=1,
            used_bytes=0,
        )
        store = MemoryObjectStore()
        nodes.append(node)
        stores[name] = store
        configured_nodes.append(
            ConfiguredStorageNode(
                node_name=name,
                node_address=f"{name}:9000",
                capacity_bytes=1024 * 1024,
                bucket="distributed-files",
                object_store=store,
            )
        )
    storage = StorageRegistry(configured_nodes)
    file_id = uuid4()
    stored = FileEngine(stores["node-1"]).store_content(
        file_id=file_id,
        version_number=1,
        source=BytesIO(CONTENT),
        content_type="text/plain",
    )
    file = metadata_engine.register_file(
        db,
        owner_id=owner.user_id,
        file_id=file_id,
        filename="replicated.txt",
        checksum=stored.checksum,
        file_size=stored.size_bytes,
        mime_type="text/plain",
    )
    file.upload_state = "UPLOADED"
    file.replication_factor = 3
    file.availability_state = "DEGRADED"
    file_version = db.scalar(
        select(FileVersion).where(FileVersion.file_id == file_id)
    )
    assert file_version is not None
    db.add(
        FileReplica(
            file_id=file_id,
            version_id=file_version.version_id,
            node_id=nodes[0].node_id,
            object_key=stored.object_key,
            checksum=stored.checksum,
            status="VERIFIED",
            checksum_verified_at=datetime.now(timezone.utc),
        )
    )
    job = replication.enqueue(
        db,
        file_id=file_id,
        version_id=file_version.version_id,
        target_count=3,
        idempotency_key=f"file:{file_id}:version:1:replicas:3",
    )
    db.commit()
    environment = ReplicationEnvironment(
        db=db,
        session_factory=session_factory,
        distribution=distribution,
        replication=replication,
        file=file,
        nodes=nodes,
        stores=stores,
        storage=storage,
        job_id=job.job_id,
        engine=engine,
    )
    try:
        yield environment
    finally:
        db.close()
        engine.dispose()


def _process_next(environment: ReplicationEnvironment) -> bool:
    job_id = environment.claim()
    assert job_id is not None
    return environment.replication.process(
        environment.db,
        job_id=job_id,
        storage=environment.storage,
    )


def _get_job(environment: ReplicationEnvironment, job_id: UUID) -> ReplicationJob:
    job = environment.db.get(ReplicationJob, job_id)
    assert job is not None
    return job


def test_replication_verifies_sha256_on_three_distinct_nodes(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment

    assert _process_next(environment)

    replicas = list(
        environment.db.scalars(
            select(FileReplica).where(FileReplica.file_id == environment.file.file_id)
        )
    )
    assert len(replicas) == 3
    assert {replica.node_id for replica in replicas} == {
        node.node_id for node in environment.nodes
    }
    assert {replica.status for replica in replicas} == {"VERIFIED"}
    assert {replica.checksum for replica in replicas} == {
        hashlib.sha256(CONTENT).hexdigest()
    }
    assert environment.file.availability_state == "AVAILABLE"


def test_unhealthy_node_is_not_selected_for_replication(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    environment.distribution.record_heartbeat(
        environment.db,
        node_id=environment.nodes[2].node_id,
        status="offline",
        latency_ms=None,
        used_bytes=None,
    )
    environment.db.commit()

    assert not _process_next(environment)

    assert environment.db.scalar(
        select(func.count()).select_from(FileReplica).where(
            FileReplica.node_id == environment.nodes[2].node_id
        )
    ) == 0
    assert _get_job(environment, environment.job_id).status == "RETRY"


def test_partial_replication_failure_retries_without_losing_valid_replicas(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    targets = environment.distribution.select_targets(
        environment.db,
        file_id=environment.file.file_id,
        replica_count=3,
    )
    failing_target = next(node for node in targets if node.node_id != environment.nodes[0].node_id)
    environment.stores[failing_target.node_name].fail_put = True

    assert not _process_next(environment)
    assert environment.db.scalar(
        select(func.count()).select_from(FileReplica).where(
            FileReplica.status == "VERIFIED"
        )
    ) == 2
    assert _get_job(environment, environment.job_id).status == "RETRY"

    environment.stores[failing_target.node_name].fail_put = False
    job = _get_job(environment, environment.job_id)
    job.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    environment.db.commit()

    assert _process_next(environment)
    assert _get_job(environment, environment.job_id).status == "COMPLETED"


def test_duplicate_jobs_are_idempotent(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    job = _get_job(environment, environment.job_id)
    duplicate = environment.replication.enqueue(
        environment.db,
        file_id=job.file_id,
        version_id=job.version_id,
        target_count=job.target_count,
        idempotency_key=job.idempotency_key,
    )

    assert duplicate.job_id == job.job_id
    assert environment.db.scalar(select(func.count()).select_from(ReplicationJob)) == 1
    assert environment.db.scalar(select(func.count()).select_from(OutboxEvent)) == 1


def test_outbox_publication_uses_expiring_fenced_claims(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    outbox = OutboxEngine(lease_seconds=10)
    started = datetime.now(timezone.utc)

    first = outbox.claim_next(environment.db, now=started)
    assert first is not None
    environment.db.commit()
    replacement = outbox.claim_next(
        environment.db,
        now=started + timedelta(seconds=11),
    )
    assert replacement is not None
    environment.db.commit()

    assert not outbox.mark_published(
        environment.db,
        claim=first,
        now=started + timedelta(seconds=12),
    )
    assert outbox.mark_published(
        environment.db,
        claim=replacement,
        now=started + timedelta(seconds=12),
    )
    environment.db.commit()
    event = environment.db.scalar(select(OutboxEvent))
    assert event is not None
    assert event.status == "PUBLISHED"
    assert event.lock_token is None


def test_outbox_releases_failed_publish_for_bounded_backoff(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    outbox = OutboxEngine()
    now = datetime.now(timezone.utc)
    claim = outbox.claim_next(environment.db, now=now)
    assert claim is not None
    environment.db.commit()

    assert outbox.release_for_retry(
        environment.db,
        claim=claim,
        error="broker unavailable",
        now=now,
    )
    environment.db.commit()
    event = environment.db.get(OutboxEvent, claim.event_id)
    assert event is not None
    assert event.status == "PENDING"
    assert event.lock_token is None
    assert event.last_error == "broker unavailable"
    available_at = event.available_at
    if available_at.tzinfo is None:
        available_at = available_at.replace(tzinfo=timezone.utc)
    assert available_at > now


def test_dispatcher_marks_event_published_only_after_confirm(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment

    class Publisher:
        def __init__(self) -> None:
            self.published: list[dict] = []

        def publish(self, **kwargs) -> None:
            self.published.append(kwargs)

    publisher = Publisher()
    dispatcher = OutboxDispatcher(
        environment.session_factory,
        publisher,
        poll_interval_seconds=0.1,
    )

    assert dispatcher.run_once()

    environment.db.expire_all()
    event = environment.db.scalar(select(OutboxEvent))
    assert event is not None
    assert event.status == "PUBLISHED"
    assert publisher.published[0]["event_id"] == event.event_id


def test_dispatcher_keeps_event_pending_when_broker_is_unavailable(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment

    class OfflinePublisher:
        def publish(self, **_kwargs) -> None:
            raise OSError("broker unavailable")

    dispatcher = OutboxDispatcher(
        environment.session_factory,
        OfflinePublisher(),
        poll_interval_seconds=0.1,
    )

    assert dispatcher.run_once()

    environment.db.expire_all()
    event = environment.db.scalar(select(OutboxEvent))
    assert event is not None
    assert event.status == "PENDING"
    assert event.attempt_count == 1
    assert event.last_error == "broker unavailable"


def test_outbox_reconciliation_recovers_jobs_without_events(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    job = environment.db.get(ReplicationJob, environment.job_id)
    assert job is not None
    environment.db.query(OutboxEvent).delete()
    job.dispatch_generation = 0
    environment.db.commit()

    assert OutboxEngine().reconcile_jobs(environment.db) == 1
    environment.db.commit()

    event = environment.db.scalar(select(OutboxEvent))
    assert event is not None
    assert event.job_id == job.job_id
    assert event.status == "PENDING"


def test_stale_worker_cannot_update_job_after_lease_takeover(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    started = datetime.now(timezone.utc)
    first_token = environment.replication.claim_job(
        environment.db,
        job_id=environment.job_id,
        now=started,
    )
    environment.db.commit()
    restarted_at = started + timedelta(seconds=301)
    environment.refresh_heartbeats(restarted_at)
    replacement_token = environment.replication.claim_job(
        environment.db,
        job_id=environment.job_id,
        now=restarted_at,
    )
    environment.db.commit()

    assert first_token is not None
    assert replacement_token is not None
    assert first_token != replacement_token
    assert not environment.replication.process(
        environment.db,
        job_id=environment.job_id,
        storage=environment.storage,
        lock_token=first_token,
    )
    job = environment.db.get(ReplicationJob, environment.job_id)
    assert job is not None
    assert job.status == "PROCESSING"
    assert job.lock_token == replacement_token


def test_jobs_for_one_file_are_serialized_and_waiting_work_is_woken(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    version = environment.db.scalar(
        select(FileVersion).where(FileVersion.file_id == environment.file.file_id)
    )
    assert version is not None
    verification = environment.replication.enqueue(
        environment.db,
        file_id=environment.file.file_id,
        version_id=version.version_id,
        target_count=1,
        idempotency_key=f"file:{environment.file.file_id}:verify:serialized",
        job_type="VERIFY",
    )
    first_event = environment.db.scalar(
        select(OutboxEvent).where(OutboxEvent.job_id == environment.job_id)
    )
    assert first_event is not None
    first_event.status = "PUBLISHED"
    first_event.published_at = datetime.now(timezone.utc)
    environment.db.commit()

    now = datetime.now(timezone.utc)
    replication_token = environment.replication.claim_job(
        environment.db,
        job_id=environment.job_id,
        now=now,
    )
    environment.db.commit()
    waiting_token = environment.replication.claim_job(
        environment.db,
        job_id=verification.job_id,
        now=now + timedelta(seconds=1),
    )
    environment.db.commit()

    assert replication_token is not None
    assert waiting_token is None
    assert _get_job(environment, verification.job_id).last_error == (
        "Waiting for another background job on this file"
    )
    assert environment.replication.process(
        environment.db,
        job_id=environment.job_id,
        storage=environment.storage,
        lock_token=replication_token,
    )
    environment.db.expire_all()

    waiting_job = environment.db.get(ReplicationJob, verification.job_id)
    assert waiting_job is not None
    assert waiting_job.status == "RETRY"
    available_at = waiting_job.available_at
    if available_at.tzinfo is None:
        available_at = available_at.replace(tzinfo=timezone.utc)
    assert available_at <= datetime.now(timezone.utc)
    waiting_token = environment.replication.claim_job(
        environment.db,
        job_id=verification.job_id,
    )
    environment.db.commit()
    assert waiting_token is not None


def test_worker_duplicate_delivery_is_idempotent(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    event = environment.db.scalar(select(OutboxEvent))
    assert event is not None
    worker = ReplicationWorker(
        environment.session_factory,
        environment.storage,
        engine=environment.replication,
    )
    message = JobMessage(
        event_id=event.event_id,
        job_id=environment.job_id,
        event_key=event.event_key,
        payload=event.payload,
    )

    worker._handle_job_message(message)
    worker._handle_job_message(message)

    environment.db.expire_all()
    job = environment.db.get(ReplicationJob, environment.job_id)
    assert job is not None
    assert job.status == "COMPLETED"
    assert job.attempt_count == 1
    assert environment.db.scalar(
        select(func.count()).select_from(FileReplica).where(
            FileReplica.status == "VERIFIED"
        )
    ) == 3


def test_integrity_verification_marks_corruption_and_queues_repair(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    source = environment.db.scalar(
        select(FileReplica).where(FileReplica.node_id == environment.nodes[0].node_id)
    )
    assert source is not None
    environment.stores["node-1"].objects[
        f"distributed-files/{source.object_key}"
    ] = b"corrupted"
    version = environment.db.scalar(
        select(FileVersion).where(FileVersion.file_id == environment.file.file_id)
    )
    assert version is not None
    verification = environment.replication.enqueue(
        environment.db,
        file_id=environment.file.file_id,
        version_id=version.version_id,
        target_count=1,
        idempotency_key=f"file:{environment.file.file_id}:verify:test",
        job_type="VERIFY",
    )
    environment.db.commit()
    token = environment.replication.claim_job(
        environment.db,
        job_id=verification.job_id,
    )
    environment.db.commit()
    assert token is not None

    assert environment.replication.process(
        environment.db,
        job_id=verification.job_id,
        storage=environment.storage,
        lock_token=token,
    )

    assert source.status == "CORRUPT"
    assert _get_job(environment, verification.job_id).status == "COMPLETED"
    assert environment.db.scalar(
        select(func.count())
        .select_from(ReplicationJob)
        .where(ReplicationJob.job_type == "REPLICATE")
    ) == 1


def test_cleanup_job_deletes_objects_only_after_purge(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    source = environment.db.scalar(
        select(FileReplica).where(FileReplica.node_id == environment.nodes[0].node_id)
    )
    version = environment.db.scalar(
        select(FileVersion).where(FileVersion.file_id == environment.file.file_id)
    )
    assert source is not None and version is not None
    environment.file.deleted_at = datetime.now(timezone.utc)
    environment.file.purged_at = environment.file.deleted_at
    cleanup = environment.replication.enqueue(
        environment.db,
        file_id=environment.file.file_id,
        version_id=version.version_id,
        target_count=1,
        idempotency_key=f"file:{environment.file.file_id}:cleanup:test",
        job_type="CLEANUP",
    )
    environment.db.commit()
    token = environment.replication.claim_job(
        environment.db,
        job_id=cleanup.job_id,
    )
    environment.db.commit()
    assert token is not None

    assert environment.replication.process(
        environment.db,
        job_id=cleanup.job_id,
        storage=environment.storage,
        lock_token=token,
    )

    assert source.status == "DELETED"
    assert (
        f"distributed-files/{source.object_key}"
        not in environment.stores["node-1"].objects
    )
    assert _get_job(environment, cleanup.job_id).status == "COMPLETED"


def test_dead_job_can_be_retried_explicitly(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    job = _get_job(environment, environment.job_id)
    job.status = "DEAD"
    job.attempt_count = job.max_attempts
    job.last_error = "node unavailable"
    environment.db.commit()

    retried = environment.replication.retry_dead_job(
        environment.db,
        job_id=environment.job_id,
    )
    environment.db.commit()

    assert retried is not None
    assert retried.status == "PENDING"
    assert retried.attempt_count == 0
    assert retried.last_error is None


def test_expired_job_lease_is_reclaimed_after_worker_restart(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    started = datetime.now(timezone.utc)
    first_claim = environment.claim(now=started)

    assert first_claim == environment.job_id
    assert environment.replication.claim_next(
        environment.db,
        now=started + timedelta(seconds=10),
    ) is None
    environment.db.rollback()
    restarted_at = started + timedelta(seconds=301)
    environment.refresh_heartbeats(restarted_at)
    restarted_claim = environment.replication.claim_next(
        environment.db,
        now=restarted_at,
    )
    environment.db.commit()

    assert restarted_claim == environment.job_id
    assert restarted_claim is not None
    assert _get_job(environment, environment.job_id).attempt_count == 2


def test_duplicate_reconciliation_does_not_duplicate_jobs(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment

    assert environment.replication.reconcile_under_replicated(environment.db) == 1
    assert environment.replication.reconcile_under_replicated(environment.db) == 1

    assert environment.db.scalar(select(func.count()).select_from(ReplicationJob)) == 1


def test_node_failure_marks_file_degraded_and_replacement_repairs_replica(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    assert _process_next(environment)
    failed_node = environment.nodes[0]
    environment.distribution.record_heartbeat(
        environment.db,
        node_id=failed_node.node_id,
        status="offline",
        latency_ms=None,
        used_bytes=None,
    )
    environment.add_node("node-4")

    assert environment.replication.reconcile_under_replicated(environment.db) == 1
    assert environment.file.availability_state == "DEGRADED"
    assert _process_next(environment)

    replicas = list(
        environment.db.scalars(
            select(FileReplica).where(
                FileReplica.version_id
                == environment.db.scalar(
                    select(ReplicationJob.version_id).where(
                        ReplicationJob.job_id == environment.job_id
                    )
                ),
                FileReplica.status == "VERIFIED",
            )
        )
    )
    assert environment.file.availability_state == "AVAILABLE"
    assert any(replica.node_id == environment.nodes[3].node_id for replica in replicas)


def test_corrupt_source_replica_is_not_used_for_recovery(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    source_replica = environment.db.scalar(
        select(FileReplica).where(FileReplica.node_id == environment.nodes[0].node_id)
    )
    assert source_replica is not None
    object_id = f"distributed-files/{source_replica.object_key}"
    environment.stores["node-1"].objects[object_id] = b"corrupted"

    assert not _process_next(environment)

    assert source_replica.status == "CORRUPT"
    assert environment.file.availability_state == "UNAVAILABLE"
    assert _get_job(environment, environment.job_id).status == "RETRY"


def test_database_failure_after_copy_leaves_job_recoverable(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    failed_once = False

    def fail_commit_after_target_write(session: Session) -> None:
        nonlocal failed_once
        if not failed_once and any(
            key.startswith("distributed-files/")
            for name, store in environment.stores.items()
            if name != "node-1"
            for key in store.objects
        ):
            failed_once = True
            raise RuntimeError("simulated database commit failure")

    event.listen(environment.db, "before_commit", fail_commit_after_target_write)
    claimed = environment.claim()
    assert claimed == environment.job_id
    assert claimed is not None
    with pytest.raises(RuntimeError, match="simulated database commit failure"):
        environment.replication.process(
            environment.db,
            job_id=claimed,
            storage=environment.storage,
        )
    event.remove(environment.db, "before_commit", fail_commit_after_target_write)
    environment.db.rollback()

    assert any(
        store.objects
        for name, store in environment.stores.items()
        if name != "node-1"
    )
    assert _get_job(environment, environment.job_id).status == "PROCESSING"

    restarted_at = datetime.now(timezone.utc) + timedelta(seconds=301)
    environment.refresh_heartbeats(restarted_at)
    restarted_claim = environment.replication.claim_next(
        environment.db,
        now=restarted_at,
    )
    environment.db.commit()
    assert restarted_claim == environment.job_id
    assert restarted_claim is not None
    assert environment.replication.process(
        environment.db,
        job_id=restarted_claim,
        storage=environment.storage,
    )


def test_worker_backfills_legacy_content_only_after_checksum_validation(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    source_replica = environment.db.scalar(
        select(FileReplica).where(
            FileReplica.node_id == environment.nodes[0].node_id
        )
    )
    assert source_replica is not None
    environment.db.delete(source_replica)
    environment.db.commit()
    worker = ReplicationWorker(
        environment.session_factory,
        environment.storage,
        engine=environment.replication,
    )

    worker._backfill_legacy_replicas(environment.db)

    replica = environment.db.scalar(
        select(FileReplica).where(
            FileReplica.node_id == environment.nodes[0].node_id
        )
    )
    assert replica is not None
    assert replica.status == "VERIFIED"
    assert replica.checksum == hashlib.sha256(CONTENT).hexdigest()


def test_periodic_scheduler_respects_backlog_and_reuses_completed_jobs(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    db = environment.db
    scheduler = ReplicationEngine(maintenance_batch_size=1, maintenance_max_pending_per_type=1)
    now = datetime.now(timezone.utc)

    assert scheduler.schedule_maintenance(db, now=now) == 2
    scheduled = db.scalars(
        select(ReplicationJob).where(ReplicationJob.idempotency_key.startswith("maintenance:"))
    ).all()
    assert {job.job_type for job in scheduled} == {"RECONCILE", "VERIFY"}
    assert scheduler.schedule_maintenance(db, now=now + timedelta(days=1)) == 0

    reconcile = next(job for job in scheduled if job.job_type == "RECONCILE")
    reconcile.status = "COMPLETED"
    reconcile.updated_at = now
    event = db.scalar(select(OutboxEvent).where(OutboxEvent.job_id == reconcile.job_id))
    event.status = "PUBLISHED"
    event.published_at = now
    db.commit()

    assert scheduler.schedule_maintenance(db, now=now + timedelta(seconds=59)) == 0
    assert scheduler.schedule_maintenance(db, now=now + timedelta(seconds=61)) == 1
    assert reconcile.status == "PENDING"
    assert reconcile.dispatch_generation == 2
    assert db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.job_id == reconcile.job_id,
    )) == 1
    assert db.scalar(select(func.count()).select_from(ReplicationJob)) == 3


def test_confirmed_stale_periodic_job_recovers_without_another_broker_event(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    db = environment.db
    scheduler = environment.replication
    now = datetime.now(timezone.utc)
    scheduler.schedule_maintenance(db, now=now)
    job = db.scalar(select(ReplicationJob).where(ReplicationJob.job_type == "VERIFY"))
    event = db.scalar(select(OutboxEvent).where(OutboxEvent.job_id == job.job_id))
    event.status = "PUBLISHED"
    event.published_at = now - timedelta(minutes=10)
    db.commit()

    assert OutboxEngine().reconcile_jobs(db, now=now) == 0
    assert scheduler.claim_job(db, job_id=job.job_id, now=now, dispatch_event_key="old-event") is None
    claim = scheduler.claim_stale_periodic_job(db, now=now)
    assert claim == (job.job_id, job.lock_token)
    db.commit()
    job_id, token = claim
    assert scheduler.process(db, job_id=job_id, storage=environment.storage, lock_token=token, now=now)
    assert job.status == "COMPLETED"
    assert job.dispatch_generation == 1
    assert db.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.job_id == job_id)) == 1


def test_outbox_redispatch_limits_repair_rows_per_pass(
    replication_environment: ReplicationEnvironment,
) -> None:
    environment = replication_environment
    db = environment.db
    now = datetime.now(timezone.utc)
    original_job = _get_job(environment, environment.job_id)
    for suffix in ("a", "b", "c"):
        created = environment.replication.enqueue(
            db, file_id=original_job.file_id, version_id=original_job.version_id,
            target_count=1, job_type="RECONCILE", idempotency_key=f"legacy:{suffix}",
        )
        event = db.scalar(select(OutboxEvent).where(OutboxEvent.job_id == created.job_id))
        event.status = "PUBLISHED"
        event.published_at = now - timedelta(minutes=10)
    db.commit()

    outbox = OutboxEngine()
    assert [outbox.reconcile_jobs(db, now=now, limit=1) for _ in range(4)] == [1, 1, 1, 0]
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 7


def test_repair_preserves_corrupt_evidence(replication_environment):
    from backend.database.models import AuditLog

    env = replication_environment
    assert _process_next(env)
    replica = env.db.scalar(select(FileReplica).where(FileReplica.node_id == env.nodes[0].node_id))
    original = replica.object_key
    store = env.stores["node-1"].objects
    store[f"distributed-files/{original}"] = b"evidence"
    replica.status = "CORRUPT"
    env.replication.enqueue(
        env.db, file_id=env.file.file_id, version_id=replica.version_id,
        target_count=3, idempotency_key="repair-quarantined-copy",
    )
    env.db.commit()
    assert _process_next(env)
    assert replica.status == "VERIFIED" and replica.object_key != original
    assert store[f"distributed-files/{original}"] == b"evidence"
    assert store[f"distributed-files/{replica.object_key}"] == CONTENT
    event = env.db.scalar(select(AuditLog).where(AuditLog.action == "replica_repaired"))
    assert event.details["previous_object_key"] == original
    assert event.details["replacement_object_key"] == replica.object_key


def test_cold_start_defers_replication_without_spending_attempts(replication_environment):
    env = replication_environment
    job = _get_job(env, env.job_id)
    now = datetime.now(timezone.utc) + timedelta(seconds=1)
    for node in env.nodes:
        node.last_heartbeat_at = now - timedelta(hours=1)
    env.db.commit()
    for generation in range(job.max_attempts + 1):
        previous = job.dispatch_generation
        assert env.replication.claim_job(env.db, job_id=job.job_id, now=now) is None
        env.db.commit()
        assert job.status == "RETRY" and job.attempt_count == 0
        assert env.file.work_lock_token is None and job.lock_token is None
        assert job.dispatch_generation == previous + 1
        event = env.db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_key == f"job:{job.job_id}:dispatch:{job.dispatch_generation}"))
        assert event and event.available_at.replace(tzinfo=timezone.utc) > now
        now = job.available_at.replace(tzinfo=timezone.utc) + timedelta(seconds=1)
    for node in env.nodes:
        node.last_heartbeat_at = now
    env.db.commit()
    token = env.replication.claim_job(env.db, job_id=job.job_id, now=now)
    env.db.commit()
    assert token and job.attempt_count == 1
    assert env.replication.process(env.db, job_id=job.job_id, storage=env.storage, lock_token=token, now=now)
    assert job.status == "COMPLETED"


def test_expired_copy_waits_for_storage_before_using_last_attempt(replication_environment):
    env = replication_environment
    job = _get_job(env, env.job_id)
    started = datetime.now(timezone.utc)
    job.max_attempts = 2
    assert env.claim(now=started) == job.job_id
    old_token = job.lock_token
    previous = job.dispatch_generation

    # Both the worker lease and the last storage heartbeat expired during downtime.
    restart = started + timedelta(seconds=301)
    assert env.replication.claim_job(env.db, job_id=job.job_id, now=restart) is None
    env.db.commit()
    assert job.status == "RETRY" and job.attempt_count == 1
    assert job.lock_token is None and job.locked_until is None
    assert env.file.work_lock_token is None and env.file.work_locked_until is None
    assert job.dispatch_generation == previous + 1
    due = job.available_at.replace(tzinfo=timezone.utc)
    assert 30 <= (due - restart).total_seconds() <= 40
    assert not env.replication.process(
        env.db, job_id=job.job_id, storage=env.storage, lock_token=old_token, now=restart,
    )

    env.refresh_heartbeats(due)
    assert env.claim(now=due) == job.job_id
    assert job.attempt_count == 2 and job.lock_token != old_token
    assert env.replication.process(
        env.db, job_id=job.job_id, storage=env.storage, lock_token=job.lock_token, now=due,
    )
    assert job.status == "COMPLETED"
