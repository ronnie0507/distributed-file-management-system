import json

import pytest

from scripts import verify_topology as topology


@pytest.fixture
def cluster():
    containers = []
    volumes = []
    for service, networks in topology.REQUIRED_NETWORKS.items():
        mounts = []
        if service in topology.PERSISTENT:
            volume, target = topology.PERSISTENT[service]
            name = f"{topology.PROJECT}_{volume}"
            mounts.append({"name": name, "writable": True, "type": "volume", "target": target})
            volumes.append({"name": name, "project": topology.PROJECT, "volume": volume})
        containers.append({
            "project": topology.PROJECT,
            "service": service,
            "running": True,
            "network_mode": sorted(networks)[0],
            "networks": list(networks),
            "ports": {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18080"}]} if service == "nginx" else {},
            "publish_all": False,
            "mounts": mounts,
            "minio_distributed": service.startswith("minio-node-"),
        })
    return containers, volumes, {"name": topology.WORKER_NETWORK, "project": topology.PROJECT, "internal": True}


def test_valid_topology_emits_only_redacted_evidence(cluster):
    report = topology.verify(*cluster)

    assert report["status"] == "pass"
    assert report["services"]["postgres"]["data_volume"] == f"{topology.PROJECT}_cluster_metadata"
    assert "18080" not in json.dumps(report)
    assert "Env" not in topology.CONTAINER_FORMAT
    assert "Source" not in topology.CONTAINER_FORMAT


def test_topology_flags_storage_and_exposure_drift(cluster):
    containers, _, worker_network = cluster
    services = {container["service"]: container for container in containers}
    services["minio-node-1"]["mounts"].clear()
    services["minio-node-1"]["minio_distributed"] = False
    services["nginx"]["ports"]["80/tcp"][0]["HostIp"] = "0.0.0.0"
    worker_network["internal"] = False

    report = topology.verify(*cluster)

    assert report["status"] == "fail"
    assert len(report["failures"]) == 4
    assert "0.0.0.0" not in json.dumps(report)


def test_foreign_project_evidence_is_rejected(cluster):
    containers, _, _ = cluster
    containers[0]["project"] = "other-project"

    with pytest.raises(ValueError, match="Unexpected project"):
        topology.verify(*cluster)
