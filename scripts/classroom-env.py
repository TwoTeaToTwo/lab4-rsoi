"""Pass Kubernetes test settings across the legacy Classroom environment filter."""

import argparse
import json
import os
import subprocess
from pathlib import Path


VARIABLES = (
    "BASE_URL",
    "KUBECONFIG",
    "VARIANT",
    "DEPLOYMENT_NAME",
    "NAMESPACE",
    "K8S_WAIT_TIMEOUT",
)
DEFAULTS = {
    "VARIANT": "v1",
    "DEPLOYMENT_NAME": "bonus-service",
    "NAMESPACE": "flight-booking",
    "K8S_WAIT_TIMEOUT": "180s",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run", "cleanup"))
    args = parser.parse_args()
    # HOME is retained by education/autograding@v1; RUNNER_TEMP is not.
    path = Path.home() / ".lab4-classroom-env.json"
    if args.command == "cleanup":
        path.unlink(missing_ok=True)
        return 0
    if args.command == "prepare":
        values = {name: os.environ.get(name) or DEFAULTS.get(name, "") for name in VARIABLES}
        for name, value in values.items():
            if not value:
                raise SystemExit(f"{name} is required for Classroom tests")
        kubeconfig = Path(values["KUBECONFIG"])
        if not kubeconfig.is_absolute() or not kubeconfig.is_file():
            raise SystemExit("KUBECONFIG must point to an existing absolute file")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w") as stream:
                json.dump(values, stream)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return 0
    if not path.is_file():
        raise SystemExit("Classroom test settings are missing; run the prepare step first")
    try:
        values = json.loads(path.read_text())
    finally:
        path.unlink(missing_ok=True)
    if not isinstance(values, dict) or set(values) != set(VARIABLES):
        raise SystemExit("Invalid Classroom test settings")
    if any(not isinstance(value, str) or not value for value in values.values()):
        raise SystemExit("Invalid Classroom test settings")
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            "bash",
            str(root / "scripts/test-script.sh"),
            values["VARIANT"],
            values["DEPLOYMENT_NAME"],
            values["NAMESPACE"],
        ],
        cwd=root,
        env={**os.environ, **values},
        check=False,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
