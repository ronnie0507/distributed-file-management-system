import hashlib
from io import BytesIO
from typing import BinaryIO
from uuid import uuid4

import pytest
from urllib3.exceptions import EmptyPoolError, MaxRetryError, NewConnectionError, ReadTimeoutError

from backend.engines.files import ChecksumMismatchError, FileEngine, FileTooLargeError, MinioObjectStore


class MemoryObjectReader(BytesIO):
    def read(self, size: int | None = -1, /) -> bytes:
        return super().read(-1 if size is None else size)

    def release_conn(self) -> None:
        return None


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.metadata: dict[str, tuple[str, str]] = {}
        self.corrupt_writes = False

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
        content = data.read()
        assert len(content) == size_bytes
        if self.corrupt_writes:
            content += b"corruption"
        self.objects[f"{bucket}/{object_key}"] = content
        self.metadata[object_key] = (content_type, checksum)

    def get_object(self, *, bucket: str, object_key: str) -> MemoryObjectReader:
        return MemoryObjectReader(self.objects[f"{bucket}/{object_key}"])

    def remove_object(self, *, bucket: str, object_key: str) -> None:
        self.objects.pop(f"{bucket}/{object_key}", None)


def test_store_content_streams_to_object_store_with_sha256() -> None:
    store = MemoryObjectStore()
    engine = FileEngine(store)
    file_id = uuid4()
    content = b"file-engine-content"

    stored = engine.store_content(
        file_id=file_id,
        version_number=2,
        source=BytesIO(content),
        content_type="application/octet-stream",
    )

    expected_checksum = hashlib.sha256(content).hexdigest()
    assert stored.checksum == expected_checksum
    assert stored.size_bytes == len(content)
    assert stored.object_key == f"files/{file_id}/versions/2/{expected_checksum}"
    assert store.objects[f"distributed-files/{stored.object_key}"] == content
    assert store.metadata[stored.object_key] == (
        "application/octet-stream",
        expected_checksum,
    )


def test_store_content_ignores_client_content_type() -> None:
    store = MemoryObjectStore()
    engine = FileEngine(store)

    stored = engine.store_content(
        file_id=uuid4(),
        version_number=1,
        source=BytesIO(b"untrusted content type"),
        content_type="text/html",
    )

    assert stored.content_type == "application/octet-stream"
    assert store.metadata[stored.object_key][0] == "application/octet-stream"


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("report.pdf", "report.pdf"),
        (r"C:\fakepath\report.pdf", "report.pdf"),
        ("../secret.txt", None),
        ("folder/../secret.txt", None),
        ("", None),
        ("bad\x00name.txt", None),
    ],
)
def test_sanitize_filename(filename: str, expected: str | None) -> None:
    if expected is None:
        with pytest.raises(ValueError):
            FileEngine.sanitize_filename(filename)
    else:
        assert FileEngine.sanitize_filename(filename) == expected


def test_store_content_rejects_empty_file() -> None:
    engine = FileEngine(MemoryObjectStore())

    with pytest.raises(ValueError, match="must not be empty"):
        engine.store_content(
            file_id=uuid4(),
            version_number=1,
            source=BytesIO(b""),
            content_type=None,
        )


def test_store_content_enforces_size_limit_before_storage() -> None:
    store = MemoryObjectStore()
    engine = FileEngine(store, max_file_size_bytes=4)

    with pytest.raises(FileTooLargeError):
        engine.store_content(
            file_id=uuid4(),
            version_number=1,
            source=BytesIO(b"12345"),
            content_type="text/plain",
        )

    assert store.objects == {}


def test_store_content_rejects_and_cleans_up_corrupted_write() -> None:
    store = MemoryObjectStore()
    store.corrupt_writes = True
    engine = FileEngine(store)

    with pytest.raises(ChecksumMismatchError):
        engine.store_content(
            file_id=uuid4(),
            version_number=1,
            source=BytesIO(b"valid input"),
            content_type="text/plain",
        )

    assert store.objects == {}


def test_store_content_requires_positive_version() -> None:
    engine = FileEngine(MemoryObjectStore())

    with pytest.raises(ValueError, match="version_number"):
        engine.store_content(
            file_id=uuid4(),
            version_number=0,
            source=BytesIO(b"data"),
            content_type="text/plain",
        )


@pytest.mark.parametrize("stored", [b"ab", b"abcd" * 100])
def test_open_verified_content_bounds_read_and_rejects_size_mismatch(
    stored: bytes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = MemoryObjectStore()
    reader = MemoryObjectReader(stored)
    original_read = reader.read
    bytes_read = 0
    released = False

    def read(size: int) -> bytes:
        nonlocal bytes_read
        content = original_read(size)
        bytes_read += len(content)
        assert bytes_read <= 4
        return content

    def release_conn() -> None:
        nonlocal released
        released = True

    monkeypatch.setattr(store, "get_object", lambda **_kwargs: reader)
    monkeypatch.setattr(reader, "read", read)
    monkeypatch.setattr(reader, "release_conn", release_conn)
    with pytest.raises(ChecksumMismatchError, match="size"):
        FileEngine(store).open_verified_content(
            "stored", hashlib.sha256(stored).hexdigest(), expected_size=3,
        )
    assert reader.closed and released


def test_minio_connection_checkout_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    store = MinioObjectStore(endpoint="storage.invalid:9000", access_key="test", secret_key="test")
    manager = store._client._http
    pool = manager.connection_from_url("http://storage.invalid:9000")
    queue = pool.pool
    checkout = queue.get
    for _ in range(queue.maxsize):
        checkout(block=False)

    def exhausted_checkout(block: bool, timeout: float | None = None):
        assert block
        assert timeout is not None and 0 < timeout <= 3
        return checkout(block=False)

    with monkeypatch.context() as patches:
        patches.setattr(queue, "get", exhausted_checkout)
        with pytest.raises(EmptyPoolError):
            store.health_check()


def test_minio_transport_retries_only_one_connection_failure() -> None:
    store = MinioObjectStore(endpoint="storage.invalid:9000", access_key="test", secret_key="test")
    pool = store._client._http.connection_from_url("http://storage.invalid:9000")
    retries = pool.retries
    connect_error = NewConnectionError(pool, "simulated connection failure")
    next_attempt = retries.increment("PUT", "/", error=connect_error, _pool=pool)
    assert next_attempt.total == 0
    with pytest.raises(MaxRetryError):
        next_attempt.increment("PUT", "/", error=connect_error, _pool=pool)
    with pytest.raises(MaxRetryError):
        retries.increment("GET", "/", error=ReadTimeoutError(pool, "/", "simulated read timeout"), _pool=pool)
    assert not retries.is_retry("GET", 503, has_retry_after=True)
