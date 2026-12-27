"""Measure recovery timing from a verified DFMS restore and operator timestamps."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path


def build_report(event, incident_at, validated_at):
    missing = []
    invalid = []

    def read_time(field, value):
        if value is None or value == "":
            missing.append(field)
            return None
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is not None:
                return parsed.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            pass
        invalid.append(field)
        return None

    incident = read_time("incident_at", incident_at)
    validated = read_time("validated_at", validated_at)
    snapshot = started = finished = restore_seconds = None
    if event is None:
        missing.append("snapshot_restore_verified_event")
    elif not isinstance(event, dict) or event.get("event") != "snapshot_restore_verified":
        invalid.append("snapshot_restore_verified_event")
    else:
        snapshot = read_time("snapshot_at", event.get("snapshot_at"))
        started = read_time("restore_started_at", event.get("restore_started_at"))
        finished = read_time("restore_finished_at", event.get("restore_finished_at"))
        elapsed = event.get("restore_seconds")
        if elapsed is None:
            missing.append("restore_seconds")
        elif ((type(elapsed) is int or (type(elapsed) is float and math.isfinite(elapsed)))
              and elapsed >= 0):
            restore_seconds = elapsed
        else:
            invalid.append("restore_seconds")

    def ordered(label, first, last):
        if first is None or last is None:
            return False
        if first > last:
            invalid.append(label)
            return False
        return True

    restore_ordered = ordered("restore_finished_before_start", started, finished)
    incident_precedes_restore = ordered("restore_started_before_incident", incident, started)
    snapshot_precedes_incident = ordered("snapshot_after_incident", snapshot, incident)
    validation_follows_restore = ordered("validation_before_restore_finished", finished, validated)
    rpo = rto = None
    if restore_ordered and incident_precedes_restore:
        if snapshot_precedes_incident:
            rpo = (incident - snapshot).total_seconds()
        if validation_follows_restore:
            rto = (validated - incident).total_seconds()

    return {
        "event": "recovery_drill_timing",
        "status": "invalid" if invalid else "incomplete" if missing else "complete",
        "incident_at": incident.isoformat() if incident else None,
        "validated_at": validated.isoformat() if validated else None,
        "snapshot_at": snapshot.isoformat() if snapshot else None,
        "restore_started_at": started.isoformat() if started else None,
        "restore_finished_at": finished.isoformat() if finished else None,
        "rpo_seconds": rpo,
        "rto_seconds": rto,
        "restore_command_seconds": restore_seconds,
        "missing_evidence": missing,
        "invalid_evidence": invalid,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore-event", type=Path, help="File containing the snapshot_restore_verified JSON line")
    parser.add_argument("--incident-at", help="Incident cutoff and declaration time, with timezone")
    parser.add_argument("--validated-at", help="Time core workflows passed, with timezone")
    args = parser.parse_args()
    event = None
    if args.restore_event is not None:
        try:
            event = json.loads(args.restore_event.read_text(encoding="utf-8-sig"))
            if event is None:
                event = {}
        except FileNotFoundError:
            event = None
        except (OSError, UnicodeError, ValueError):
            event = {}
    report = build_report(event, args.incident_at, args.validated_at)
    print(json.dumps(report, indent=2))
    return {"complete": 0, "incomplete": 1, "invalid": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
