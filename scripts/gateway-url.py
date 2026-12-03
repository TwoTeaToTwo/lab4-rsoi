"""Resolve the external Ingress URL and wait until Gateway responds through it."""

import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request


def main() -> None:
    deadline = time.monotonic() + 180
    base_url = os.environ.get("GATEWAY_BASE_URL", "").rstrip("/")
    if not base_url and os.environ.get("INGRESS_HOST"):
        scheme = "https" if os.environ.get("INGRESS_TLS_SECRET") else "http"
        base_url = f"{scheme}://{os.environ['INGRESS_HOST']}"
    while not base_url and time.monotonic() < deadline:
        response = subprocess.run(
            ["kubectl", "get", "ingress", "gateway", "-n", os.environ["NAMESPACE"], "-o", "json"],
            check=True,
            capture_output=True,
            text=True,
        )
        addresses = (
            json.loads(response.stdout).get("status", {}).get("loadBalancer", {}).get("ingress", [])
        )
        if addresses:
            address = addresses[0].get("hostname") or addresses[0].get("ip")
            if address:
                base_url = f"http://[{address}]" if ":" in address else f"http://{address}"
        if not base_url:
            time.sleep(5)
    if any(ord(char) < 32 or ord(char) == 127 for char in base_url):
        raise SystemExit("GATEWAY_BASE_URL must not contain control characters")
    parsed = urllib.parse.urlsplit(base_url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.query
        or parsed.fragment
    ):
        raise SystemExit("Set GATEWAY_BASE_URL or wait for an external Ingress address")
    if parsed.username or parsed.password:
        raise SystemExit("GATEWAY_BASE_URL must not contain credentials")
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/manage/health", timeout=5) as response:
                if response.status == 200:
                    with open(os.environ["GITHUB_ENV"], "a") as output:
                        output.write(f"BASE_URL={base_url}\n")
                    print(f"Gateway is ready through Ingress: {base_url}")
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(5)
    raise SystemExit("Gateway did not become available through Ingress within 180 seconds")


if __name__ == "__main__":
    main()
