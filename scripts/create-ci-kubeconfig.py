"""Export the current cluster and CI account token without changing the user kubeconfig."""

import argparse
import base64
import json
import os
import subprocess
import time
from pathlib import Path


def kubectl_json(*args: str) -> dict:
    result = subprocess.run(["kubectl", *args], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"kubectl {' '.join(args)} failed; check your administrator context")
    return json.loads(result.stdout)


def private_file(path: Path, content: str) -> None:
    # Write credentials with restrictive permissions from the moment of creation.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(content)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output path OUTSIDE the Git repository")
    parser.add_argument("--namespace", default="flight-booking")
    args = parser.parse_args()
    target = args.output.expanduser().resolve()
    repository = Path(__file__).resolve().parents[1]
    if target.is_relative_to(repository):
        raise SystemExit(
            "Choose an output path outside the repository, such as ~/.kube/lab4-ci.json"
        )
    encoded_target = Path(str(target) + ".b64")
    if target.exists() or encoded_target.exists():
        raise SystemExit("Output already exists; choose a different filename")
    config = kubectl_json("config", "view", "--minify", "--flatten", "--raw", "-o", "json")
    cluster = config["clusters"][0]["cluster"]
    if not cluster.get("server", "").startswith("https://"):
        raise SystemExit("The current cluster must use an HTTPS API endpoint")
    if not cluster.get("certificate-authority-data") or cluster.get("insecure-skip-tls-verify"):
        raise SystemExit("The current kubeconfig must contain the cluster CA and verify TLS")
    token = ""
    for _ in range(30):
        secret = kubectl_json(
            "get", "secret", "github-actions-token", "-n", args.namespace, "-o", "json"
        )
        data = secret.get("data", {}).get("token")
        if data:
            token = base64.b64decode(data).decode()
            break
        time.sleep(2)
    if not token:
        raise SystemExit("Kubernetes did not populate github-actions-token within 60 seconds")
    result = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [{"name": "lab4", "cluster": cluster}],
        "users": [{"name": "github-actions", "user": {"token": token}}],
        "contexts": [
            {
                "name": "lab4-ci",
                "context": {
                    "cluster": "lab4",
                    "user": "github-actions",
                    "namespace": args.namespace,
                },
            }
        ],
        "current-context": "lab4-ci",
    }
    content = json.dumps(result, indent=2) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    private_file(target, content)
    private_file(encoded_target, base64.b64encode(content.encode()).decode() + "\n")
    print(f"Created CI kubeconfig: {target}")
    print(f"Put the contents of {encoded_target} in GitHub Secret KUBE_CONFIG_BASE64")
    print("Do not commit either credential file. Your existing kubeconfig is unchanged.")


if __name__ == "__main__":
    main()
