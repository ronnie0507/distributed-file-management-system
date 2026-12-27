import signal
from threading import Event, current_thread
from types import SimpleNamespace

import pytest

from backend.workers import outbox_publisher, replication_worker

from backend.workers.outbox_publisher import OutboxDispatcher
from backend.workers.replication_worker import ReplicationWorker


def test_outbox_can_stop_without_waiting_through_full_poll_interval(monkeypatch):
    class StopAfterWait(Event):
        def __init__(self):
            super().__init__()
            self.wait_intervals = []

        def wait(self, timeout=None):
            self.wait_intervals.append(timeout)
            self.set()
            return True

    stop = StopAfterWait()
    dispatcher = OutboxDispatcher(None, None, poll_interval_seconds=60)
    cycles = []
    monkeypatch.setattr(dispatcher, "run_once", lambda: cycles.append("polled"))

    dispatcher.run_forever(stop)

    assert cycles == ["polled"]
    assert stop.wait_intervals == [60]


def test_replication_shutdown_stops_outbox_and_releases_coordination(monkeypatch):
    coordination_started = Event()
    outbox_started = Event()
    outbox_finished = Event()
    closing_threads = []

    class Coordinator:
        def try_acquire_recovery_leadership(self):
            coordination_started.set()
            assert worker._stop_event.wait(timeout=3)
            return True

        def close(self):
            closing_threads.append(current_thread().name)

    class Broker:
        def consume_forever(self, _handler, *, stop_event):
            assert coordination_started.wait(timeout=3)
            assert outbox_started.wait(timeout=3)
            assert not stop_event.is_set()
            worker.request_stop()

    def outbox_poll(_dispatcher, stop_event):
        outbox_started.set()
        if stop_event.wait(timeout=3):
            outbox_finished.set()

    monkeypatch.setattr(OutboxDispatcher, "run_forever", outbox_poll)
    worker = ReplicationWorker(None, None, broker=Broker(), coordinator=Coordinator())

    worker.run_forever()

    assert closing_threads == ["etcd-coordination"]
    assert outbox_finished.is_set()


@pytest.mark.parametrize("worker_module", [outbox_publisher, replication_worker])
def test_worker_entrypoint_waits_for_shutdown_before_opening_dependencies(monkeypatch, worker_module):
    handlers = {}
    paused = []

    class ShutdownDuringWait(Event):
        def wait(self, timeout=None):
            assert timeout is None
            assert set(handlers) == {signal.SIGTERM, signal.SIGINT}
            paused.append(True)
            handlers[signal.SIGTERM](signal.SIGTERM, None)
            return self.is_set()

    def unexpected_dependency(*_args, **_kwargs):
        pytest.fail("Read-only worker attempted to initialize a dependency")

    monkeypatch.setenv("DFMS_RECOVERY_MODE", "read-only")
    monkeypatch.setattr(outbox_publisher, "Event", ShutdownDuringWait)
    monkeypatch.setattr(outbox_publisher, "signal", SimpleNamespace(
        signal=handlers.__setitem__, SIGTERM=signal.SIGTERM, SIGINT=signal.SIGINT,
    ))
    monkeypatch.setattr(worker_module, "get_session_factory", unexpected_dependency)
    monkeypatch.setattr(replication_worker, "create_storage_registry", unexpected_dependency)
    monkeypatch.setattr(outbox_publisher.RabbitMQConfig, "from_env", unexpected_dependency)

    worker_module.main()

    assert paused == [True]
