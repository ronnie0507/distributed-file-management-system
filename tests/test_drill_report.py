import json

import pytest

from scripts.drill_report import build_report


@pytest.fixture
def restore_event():
    return {
        "event": "snapshot_restore_verified",
        "snapshot_at": "2026-12-26T12:15:00+00:00",
        "restore_started_at": "2026-12-26T12:35:00+00:00",
        "restore_finished_at": "2026-12-26T12:42:00+00:00",
        "restore_seconds": 420.125,
        "archive": "private-archive-name",
    }


def test_report_calculates_observed_loss_window_and_end_to_end_recovery(restore_event):
    report = build_report(restore_event, "2026-12-26T18:00:00+05:30", "2026-12-26T12:50:00Z")

    assert report["status"] == "complete"
    assert report["incident_at"] == "2026-12-26T12:30:00+00:00"
    assert report["rpo_seconds"] == 900
    assert report["rto_seconds"] == 1200
    assert report["restore_command_seconds"] == 420.125
    assert "private-archive-name" not in json.dumps(report)


def test_legacy_snapshot_preserves_available_rto_evidence(restore_event):
    restore_event["snapshot_at"] = None
    report = build_report(restore_event, "2026-12-26T12:30:00Z", "2026-12-26T12:50:00Z")

    assert report["status"] == "incomplete"
    assert report["missing_evidence"] == ["snapshot_at"]
    assert report["rpo_seconds"] is None
    assert report["rto_seconds"] == 1200


def test_missing_restore_event_cannot_be_replaced_with_operator_times():
    report = build_report(None, "2026-12-26T12:30:00Z", "2026-12-26T12:50:00Z")

    assert report["status"] == "incomplete"
    assert report["missing_evidence"] == ["snapshot_restore_verified_event"]
    assert report["rpo_seconds"] is None and report["rto_seconds"] is None


def test_report_rejects_validation_before_restore_completion(restore_event):
    report = build_report(restore_event, "2026-12-26T12:30:00Z", "2026-12-26T12:40:00Z")

    assert report["status"] == "invalid"
    assert report["rto_seconds"] is None
    assert report["invalid_evidence"] == ["validation_before_restore_finished"]
