"""Report Docker topology for the isolated DFMS verification project."""

import argparse
from datetime import datetime, timezone
import json
import re
import subprocess


PROJECT = "dfms-cluster-verification"
PROJECT_LABEL = "com.docker.compose.project"
DEFAULT_NETWORK = f"{PROJECT}_default"
WORKER_NETWORK = f"{PROJECT}_worker-internal"
MINIO_COMMAND = ["server", "http://minio-node-{1...4}/data"]
PERSISTENT = {
    "postgres": ("cluster_metadata", "/var/lib/postgresql/data"),
    "redis": ("redis_data", "/data"),
    "rabbitmq": ("rabbitmq_data", "/var/lib/rabbitmq"),
    **{f"etcd-{index}": (f"etcd_{index}_data", "/etcd-data") for index in range(1, 4)},
    **{f"minio-node-{index}": (f"cluster_drive_{index}", "/data") for index in range(1, 5)},
}
REQUIRED_NETWORKS = {
    **{service: {WORKER_NETWORK} if service.startswith("etcd-") or service == "rabbitmq"
       else {DEFAULT_NETWORK} for service in PERSISTENT},
    "storage-edge": {DEFAULT_NETWORK},
    "backend": {DEFAULT_NETWORK},
    "nginx": {DEFAULT_NETWORK},
    "replication-worker": {DEFAULT_NETWORK, WORKER_NETWORK},
}

CONTAINER_FORMAT = (
    '{"project":{{json (index .Config.Labels "com.docker.compose.project")}},'
    '"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
    '"running":{{json .State.Running}},"network_mode":{{json .HostConfig.NetworkMode}},'
    '"ports":{{json .HostConfig.PortBindings}},"publish_all":{{json .HostConfig.PublishAllPorts}},'
    '"networks":[{{range $name, $network := .NetworkSettings.Networks}}{{json $name}},{{end}}null],'
    '"mounts":[{{range .Mounts}}{"name":{{json .Name}},"type":{{json .Type}},'
    '"target":{{json .Destination}},"writable":{{json .RW}}},{{end}}null],'
    '"minio_distributed":{{eq (json .Config.Cmd) '
    + json.dumps(json.dumps(MINIO_COMMAND, separators=(",", ":"))) + '}}}'
)
VOLUME_FORMAT = (
    '{"name":{{json .Name}},"project":{{json (index .Labels "com.docker.compose.project")}},'
    '"volume":{{json (index .Labels "com.docker.compose.volume")}}}'
)
NETWORK_FORMAT = (
    '{"name":{{json .Name}},"project":{{json (index .Labels "com.docker.compose.project")}},'
    '"internal":{{json .Internal}}}'
)


def docker(*arguments):
    return subprocess.run(
        ["docker", *arguments], check=True, capture_output=True, text=True, encoding="utf-8", timeout=30,
    ).stdout


def inspect(kind, template, *names):
    return [json.loads(line) for line in docker(kind, "inspect", "--format", template, *names).splitlines()]


def verify(containers, volumes, worker_network):
    failures = []
    scoped_volumes = {row["name"]: row for row in volumes}
    worker_network_internal = worker_network == {"name": WORKER_NETWORK, "project": PROJECT, "internal": True}
    if not worker_network_internal:
        failures.append("The worker network is not project-owned and internal.")

    services = {}
    for container in containers:
        if container["project"] != PROJECT:
            raise ValueError("Unexpected project")
        service = container["service"]
        ports = container["ports"] or {}
        published = [(port, binding) for port, bindings in ports.items() for binding in bindings or []]
        observed_networks = set(filter(None, container["networks"]))
        if (container["network_mode"] not in (DEFAULT_NETWORK, WORKER_NETWORK)
                or observed_networks.difference((DEFAULT_NETWORK, WORKER_NETWORK))
                or container["publish_all"]):
            failures.append("A container has an unexpected network mode or publishes all ports.")
        if published and (
            service != "nginx"
            or any(port != "80/tcp" or binding["HostIp"] not in ("127.0.0.1", "::1")
                   for port, binding in published)
        ):
            failures.append("A container publishes an unexpected or non-loopback port.")
        if service in REQUIRED_NETWORKS:
            if service in services:
                failures.append(f"{service} has multiple containers.")
            services[service] = container

    evidence = {}
    for service, networks in REQUIRED_NETWORKS.items():
        container = services.get(service)
        if container is None:
            failures.append(f"{service} is missing.")
            continue
        if not container["running"]:
            failures.append(f"{service} is not running.")
        summary = {"running": container["running"]}
        if set(filter(None, container["networks"])) != networks:
            failures.append(f"{service} has unexpected network attachments.")
        else:
            summary["project_networks"] = sorted(networks)
        if service == "nginx" and not (container["ports"] or {}).get("80/tcp"):
            failures.append("nginx does not publish the web port on loopback.")
        if service in PERSISTENT:
            volume, target = PERSISTENT[service]
            name = f"{PROJECT}_{volume}"
            mount = {"name": name, "writable": True, "type": "volume", "target": target}
            if mount in container["mounts"] and scoped_volumes.get(name) == {
                "name": name, "project": PROJECT, "volume": volume,
            }:
                summary["data_volume"] = name
            else:
                failures.append(f"{service} lacks its expected writable project data volume.")
        if service.startswith("minio-node-"):
            summary["distributed_minio_command"] = container["minio_distributed"]
            if not container["minio_distributed"]:
                failures.append(f"{service} does not use the shared four-drive MinIO command.")
        evidence[service] = summary

    return {
        "status": "pass" if not failures else "fail",
        "project": PROJECT,
        "worker_network_internal": worker_network_internal,
        "services": evidence,
        "failures": sorted(set(failures)),
        "scope": "Container topology and named volumes within one Docker engine",
    }


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        ids = docker("container", "ls", "--all", "--quiet", "--no-trunc", "--filter",
                     f"label={PROJECT_LABEL}={PROJECT}").splitlines()
        if not ids or not all(re.fullmatch(r"[0-9a-f]{64}", container_id) for container_id in ids):
            raise ValueError("No verification containers found")
        containers = inspect("container", CONTAINER_FORMAT, *ids)
        names = sorted({f"{PROJECT}_{volume}" for volume, _ in PERSISTENT.values()})
        # List within the project first so missing expected volumes still produce a diagnostic report.
        available = set(docker("volume", "ls", "--quiet", "--filter",
                               f"label={PROJECT_LABEL}={PROJECT}").splitlines())
        candidates = [name for name in names if name in available]
        volumes = inspect("volume", VOLUME_FORMAT, *candidates) if candidates else []
        networks = inspect("network", NETWORK_FORMAT, WORKER_NETWORK)
        report = verify(containers, volumes, networks[0])
    except (OSError, ValueError, subprocess.SubprocessError, IndexError, KeyError):
        report = {"status": "error", "project": PROJECT, "message": "Docker topology evidence was unavailable."}
    report["recorded_at"] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
