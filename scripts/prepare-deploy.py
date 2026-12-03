"""Prepare runner credentials and Kubernetes Secrets without printing their contents."""

import base64
import json
import os
import re
import subprocess
from pathlib import Path

_secret_values: set[str] = set()


def failure_hint(stderr: str) -> str:
    message = stderr.lower()
    if "forbidden" in message:
        return (
            "API access denied (Forbidden): reapply deploy/ci-access.yaml using your admin context."
        )
    if "unauthorized" in message or "provide credentials" in message:
        return "CI token rejected: verify the ServiceAccount token and update KUBE_CONFIG_BASE64."
    if "x509" in message or "certificate" in message:
        return (
            "TLS verification failed: verify the cluster CA and API address in the CI kubeconfig."
        )
    if any(text in message for text in ("timeout", "timed out", "deadline exceeded")):
        return (
            "API connection timed out: check public API access "
            "and security groups for GitHub runners."
        )
    if "no such host" in message:
        return "API hostname cannot be resolved: verify the server address in the CI kubeconfig."
    if "connection refused" in message or "no route to host" in message:
        return "Cannot connect to the API endpoint: check its address and cluster networking."
    return "Check the CI kubeconfig, cluster availability and access permissions."


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise SystemExit(f"Required GitHub Secret is missing: {name}")
    return value


def kubectl_json(*args: str) -> dict:
    command = ["kubectl", "--request-timeout=20s", *args]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        raise SystemExit(
            f"Kubernetes command timed out: kubectl {' '.join(args)}\n"
            "Check public API access and security groups for GitHub runners."
        ) from None
    if result.returncode:
        hint = failure_hint(result.stderr)
        details = ""
        # Do not expose kubeconfig/Secret parsing errors: they can contain credentials.
        if args[:2] not in (("config", "view"), ("get", "secret")):
            details = result.stderr.strip()
            for value in sorted(_secret_values, key=len, reverse=True):
                if value:
                    details = details.replace(value, "***")
            details = "\n" + details[:2000] if details else ""
        raise SystemExit(f"Kubernetes command failed: kubectl {' '.join(args)}\n{hint}{details}")
    return json.loads(result.stdout)


def apply(kind: str, name: str, data: dict | None = None, secret_type: str = "Opaque") -> None:
    namespace = os.environ["NAMESPACE"]
    obj = {"apiVersion": "v1", "kind": kind, "metadata": {"name": name}}
    if kind == "Secret":
        obj["metadata"]["namespace"] = namespace
        obj["type"] = secret_type
        obj["stringData"] = data
    result = subprocess.run(
        [
            "kubectl",
            "--request-timeout=20s",
            "apply",
            "--server-side",
            "--field-manager=github-actions",
            "-f",
            "-",
        ],
        input=json.dumps(obj),
        text=True,
        capture_output=True,
    )
    if result.returncode:
        # Do not echo API errors that could contain a submitted Secret payload.
        raise SystemExit(f"Failed to apply {kind} {name}. {failure_hint(result.stderr)}")
    print(f"Configured {kind} {name}")


def main() -> None:
    credentials = {
        name: required(name)
        for name in (
            "KUBE_CONFIG_BASE64",
            "DOCKERHUB_USERNAME",
            "DOCKERHUB_TOKEN",
            "POSTGRES_PASSWORD",
            "BONUS_DB_PASSWORD",
            "FLIGHT_DB_PASSWORD",
            "TICKET_DB_PASSWORD",
            "RABBITMQ_USERNAME",
            "RABBITMQ_PASSWORD",
            "RABBITMQ_ERLANG_COOKIE",
        )
    }
    _secret_values.update(credentials.values())
    if not re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", os.environ["NAMESPACE"]):
        raise SystemExit("NAMESPACE must be a Kubernetes namespace name")
    if len(os.environ["NAMESPACE"]) > 63:
        raise SystemExit("NAMESPACE must be at most 63 characters")
    cookie = credentials["RABBITMQ_ERLANG_COOKIE"]
    if len(cookie) < 20 or not re.fullmatch(r"[A-Za-z0-9]+", cookie):
        raise SystemExit("RABBITMQ_ERLANG_COOKIE must contain at least 20 alphanumeric characters")
    config_path = Path(os.environ["KUBECONFIG"])
    try:
        decoded = base64.b64decode(
            "".join(credentials["KUBE_CONFIG_BASE64"].split()), validate=True
        )
    except ValueError:
        raise SystemExit("KUBE_CONFIG_BASE64 is not valid base64") from None
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.touch(mode=0o600)
    config_path.chmod(0o600)
    config_path.write_bytes(decoded)
    config = kubectl_json("config", "view", "--raw", "-o", "json")
    for user in config.get("users", []):
        for key in ("token", "client-key-data", "client-certificate-data"):
            if user["user"].get(key):
                _secret_values.add(user["user"][key])
        if any(
            key in user["user"]
            for key in ("exec", "auth-provider", "tokenFile", "client-certificate", "client-key")
        ):
            raise SystemExit(
                "CI kubeconfig must be self-contained (token or embedded certificates), "
                "without yc/exec or local paths"
            )
    for cluster in config.get("clusters", []):
        if "certificate-authority" in cluster["cluster"]:
            raise SystemExit("Embed certificate-authority-data in the CI kubeconfig")
    kubectl_json("get", "namespace", "default", "-o", "json")
    storage = kubectl_json("get", "storageclasses", "-o", "json")["items"]
    storage_class = os.environ.get("STORAGE_CLASS", "")
    if storage_class:
        if not any(item["metadata"]["name"] == storage_class for item in storage):
            raise SystemExit("Configured STORAGE_CLASS does not exist")
    elif not any(
        item["metadata"].get("annotations", {}).get("storageclass.kubernetes.io/is-default-class")
        == "true"
        for item in storage
    ):
        raise SystemExit("Set STORAGE_CLASS or configure a default StorageClass")
    classes = kubectl_json("get", "ingressclasses", "-o", "json")["items"]
    ingress_class = os.environ.get("INGRESS_CLASS", "")
    if ingress_class:
        if not any(item["metadata"]["name"] == ingress_class for item in classes):
            raise SystemExit("Configured INGRESS_CLASS does not exist")
    elif not any(
        item["metadata"].get("annotations", {}).get("ingressclass.kubernetes.io/is-default-class")
        == "true"
        for item in classes
    ):
        raise SystemExit("Set INGRESS_CLASS or configure a default IngressClass")
    apply("Namespace", os.environ["NAMESPACE"])
    apply("Secret", "postgres", {"postgres-password": credentials["POSTGRES_PASSWORD"]})
    for service in ("bonus", "flight", "ticket"):
        apply(
            "Secret",
            f"{service}-service",
            {"database-password": credentials[f"{service.upper()}_DB_PASSWORD"]},
        )
    apply(
        "Secret",
        "gateway",
        {
            "rabbitmq-username": credentials["RABBITMQ_USERNAME"],
            "rabbitmq-password": credentials["RABBITMQ_PASSWORD"],
            "rabbitmq-erlang-cookie": cookie,
        },
    )
    username, token = credentials["DOCKERHUB_USERNAME"], credentials["DOCKERHUB_TOKEN"]
    auth = base64.b64encode(f"{username}:{token}".encode()).decode()
    docker_config = {"auths": {"https://index.docker.io/v1/": {"auth": auth}}}
    apply(
        "Secret",
        "registry",
        {".dockerconfigjson": json.dumps(docker_config)},
        "kubernetes.io/dockerconfigjson",
    )
    work = Path(os.environ["RUNNER_TEMP"])
    infra = {
        name: {"persistence": {"storageClass": storage_class}} for name in ("postgres", "rabbitmq")
    }
    (work / "infrastructure-values.json").write_text(json.dumps(infra))
    ingress = {"className": ingress_class, "host": os.environ.get("INGRESS_HOST", "")}
    tls_secret = os.environ.get("INGRESS_TLS_SECRET", "")
    if tls_secret:
        if not ingress["host"]:
            raise SystemExit("INGRESS_HOST is required when using INGRESS_TLS_SECRET")
        kubectl_json("get", "secret", tls_secret, "-n", os.environ["NAMESPACE"], "-o", "json")
        ingress["tls"] = [{"secretName": tls_secret, "hosts": [ingress["host"]]}]
    (work / "gateway-values.json").write_text(json.dumps({"ingress": ingress}))


if __name__ == "__main__":
    main()
