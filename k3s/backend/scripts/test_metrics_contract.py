#!/usr/bin/env python3
"""Static contract checks for Backend's private Prometheus scrape endpoint."""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
BUILD_GRADLE = ROOT / "BE/build.gradle"
APPLICATION_YAML = ROOT / "BE/src/main/resources/application.yaml"
KUSTOMIZATION = ROOT / "k3s/backend/base/kustomization.yaml"
DEPLOYMENT = ROOT / "k3s/backend/base/deployment.yaml"
SERVICE = ROOT / "k3s/backend/base/service.yaml"
SERVICE_MONITOR = ROOT / "k3s/backend/base/servicemonitor.yaml"
INGRESS = ROOT / "k3s/backend/base/ingress.yaml"


def port(ports, name):
    return next(item for item in ports if item["name"] == name)


def main():
    build_gradle = BUILD_GRADLE.read_text(encoding="utf-8")
    application = yaml.safe_load(APPLICATION_YAML.read_text(encoding="utf-8"))
    kustomization = yaml.safe_load(KUSTOMIZATION.read_text(encoding="utf-8"))
    deployment = yaml.safe_load(DEPLOYMENT.read_text(encoding="utf-8"))
    service = yaml.safe_load(SERVICE.read_text(encoding="utf-8"))
    service_monitor = yaml.safe_load(SERVICE_MONITOR.read_text(encoding="utf-8"))
    ingress = yaml.safe_load(INGRESS.read_text(encoding="utf-8"))

    assert "io.micrometer:micrometer-registry-prometheus" in build_gradle
    assert application["management"]["server"]["port"] == 8081
    assert application["management"]["endpoints"]["web"]["exposure"]["include"] == "health,prometheus"
    assert application["management"]["endpoint"]["prometheus"]["enabled"] is True
    assert application["management"]["endpoint"]["health"]["probes"]["enabled"] is True
    assert "servicemonitor.yaml" in kustomization["resources"]

    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert port(container["ports"], "http")["containerPort"] == 8080
    assert port(container["ports"], "management")["containerPort"] == 8081
    readiness = container["readinessProbe"]["httpGet"]
    assert readiness == {"path": "/actuator/health/readiness", "port": "management"}

    assert port(service["spec"]["ports"], "http") == {
        "name": "http", "port": 8080, "targetPort": "http", "protocol": "TCP"
    }
    assert port(service["spec"]["ports"], "management") == {
        "name": "management", "port": 8081, "targetPort": "management", "protocol": "TCP"
    }

    assert service_monitor["apiVersion"] == "monitoring.coreos.com/v1"
    assert service_monitor["kind"] == "ServiceMonitor"
    assert service_monitor["metadata"]["name"] == "saddallar-backend"
    assert service_monitor["metadata"]["namespace"] == "saddallar"
    assert service_monitor["metadata"]["labels"]["release"] == "monitoring-agent"
    assert service_monitor["spec"]["selector"]["matchLabels"] == service["metadata"]["labels"]
    assert service_monitor["spec"]["endpoints"] == [{
        "port": "management", "path": "/actuator/prometheus", "interval": "30s"
    }]

    paths = ingress["spec"]["rules"][0]["http"]["paths"]
    assert all(path["backend"]["service"]["name"] == "backend-service" for path in paths)
    assert all(path["backend"]["service"]["port"] == {"number": 8080} for path in paths)

    print("Backend private management endpoint contract: PASS")


if __name__ == "__main__":
    main()
