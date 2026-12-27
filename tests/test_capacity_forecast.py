from collections.abc import Generator
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.database.base import Base
from backend.database.models import NodeHealth, StorageNode
from backend.engines.distribution import distribution_engine


@pytest.fixture
def capacity_node() -> Generator[tuple[Session, StorageNode], None, None]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        node = StorageNode(node_name="node-a", node_address="node-a:9000", status="healthy", capacity_bytes=900)
        db.add(node)
        db.flush()
        yield db, node
    engine.dispose()


@pytest.mark.parametrize(
    ("readings", "expected_daily", "expected_time"),
    [
        ((100, 200, 300), 28_800, 1_800),
        ((300, 200, 100), -28_800, None),
        ((900, 900, 900), 0, 0),
    ],
)
def test_capacity_forecast_from_recent_usage(
    capacity_node: tuple[Session, StorageNode],
    readings: tuple[int, int, int],
    expected_daily: float,
    expected_time: int | None,
) -> None:
    db, node = capacity_node
    now = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
    for elapsed, usage in zip((600, 300, 0), readings, strict=True):
        db.add(NodeHealth(
            node_id=node.node_id, status="healthy", used_bytes=usage,
            recorded_at=now - timedelta(seconds=elapsed),
        ))
    db.add_all([
        NodeHealth(node_id=node.node_id, status="offline", used_bytes=1000, recorded_at=now - timedelta(seconds=1)),
        NodeHealth(node_id=node.node_id, status="healthy", used_bytes=None, recorded_at=now - timedelta(seconds=2)),
        NodeHealth(node_id=node.node_id, status="healthy", used_bytes=1, recorded_at=now - timedelta(days=2)),
    ])
    db.flush()

    assert distribution_engine.capacity_forecast(
        db, node, now=now, heartbeat_cutoff=now - timedelta(minutes=1),
    ) == {
        "usage_growth_bytes_per_day": expected_daily,
        "estimated_seconds_to_full": expected_time,
        "capacity_sample_count": 3,
        "capacity_sampled_at": now,
    }
    stale = distribution_engine.capacity_forecast(
        db, node, now=now + timedelta(minutes=2), heartbeat_cutoff=now + timedelta(minutes=1),
    )
    assert stale["capacity_sample_count"] == 3
    assert stale["usage_growth_bytes_per_day"] is None
    assert stale["estimated_seconds_to_full"] is None


def test_capacity_forecast_suppresses_trends_from_short_sampling_spans(
    capacity_node: tuple[Session, StorageNode],
) -> None:
    db, node = capacity_node
    now = datetime(2026, 12, 26, tzinfo=timezone.utc)
    for seconds in (0, 10, 20):
        db.add(NodeHealth(
            node_id=node.node_id, status="healthy", used_bytes=100 - seconds,
            recorded_at=now - timedelta(seconds=seconds),
        ))
    db.flush()

    forecast = distribution_engine.capacity_forecast(
        db, node, now=now, heartbeat_cutoff=now - timedelta(minutes=1),
    )
    assert forecast["capacity_sample_count"] == 3
    assert forecast["usage_growth_bytes_per_day"] is None
    assert forecast["estimated_seconds_to_full"] is None
