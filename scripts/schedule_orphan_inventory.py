"""Report MinIO inventory counts from an existing DFMS cluster deployment."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time


REPO_ROOT = Path(__file__).resolve().parents[1]
COUNTS = ("versions_verified", "verification_failures", "orphan_candidates")
EVIDENCE_COUNT = "retained_evidence_objects"


def run_inventory(command):
    try:
        completed = subprocess.run(
            command, cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8",
        )
        if completed.returncode in (0, 2):
            report = json.loads(completed.stdout)
            if not isinstance(report, dict):
                return 1, {}
            fields = (*COUNTS, EVIDENCE_COUNT) if EVIDENCE_COUNT in report else COUNTS
            if all(type(report.get(key)) is int and report[key] >= 0 for key in fields):
                status = 2 if report["verification_failures"] or report["orphan_candidates"] else 0
                if completed.returncode == status:
                    return status, {key: report[key] for key in fields}
    except (OSError, ValueError):
        pass
    return 1, {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Name of an existing DFMS cluster Compose project")
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--interval-seconds", type=int, default=0, help="Time between runs. Zero runs once.")
    args = parser.parse_args()
    if args.interval_seconds < 0:
        parser.error("--interval-seconds must be nonnegative")

    command = [
        "docker", "compose", "--project-name", args.project, "--env-file", str(args.env_file.resolve()),
        "-f", "docker-compose.yml", "-f", "compose.cluster.yml", "-f", "compose.backup.yml",
        "run", "--rm", "--no-deps", "-T", "backup", "python", "-u", "recovery.py", "inventory", "--summary-only",
    ]
    while True:
        status, counts = run_inventory(command)
        print(json.dumps({
            "event": "orphan_inventory",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "status": ("clean", "failed", "findings")[status],
            **counts,
        }), flush=True)
        if args.interval_seconds == 0:
            return status
        time.sleep(args.interval_seconds)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
