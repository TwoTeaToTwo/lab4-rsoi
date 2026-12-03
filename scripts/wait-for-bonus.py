"""Wait for Bonus reads to recover through Gateway before running restoration tests."""

import argparse
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", type=Path, help="Newman exported environment")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise SystemExit("Timeout must be finite and positive")
    values = {
        item["key"]: item.get("value", "")
        for item in json.loads(args.environment.read_text())["values"]
        if item.get("enabled", True)
    }
    base_url = os.environ.get("BASE_URL") or values.get("baseUrl", "")
    username = values.get("username", "")
    if not isinstance(base_url, str) or not isinstance(username, str) or not username:
        raise SystemExit("Run success/step1 first: the exported environment must contain username")
    base_url = base_url.rstrip("/")
    parsed = urllib.parse.urlsplit(base_url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or any(ord(char) < 32 or ord(char) == 127 for char in base_url)
    ):
        raise SystemExit("BASE_URL/baseUrl must be an HTTP(S) URL without credentials or query")
    request = urllib.request.Request(
        f"{base_url}/api/v1/privilege", headers={"X-User-Name": username}
    )
    deadline = time.monotonic() + args.timeout
    last_error = "no response"
    print(
        "Waiting for Bonus reads through Gateway (including Circuit Breaker recovery)", flush=True
    )
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            with urllib.request.urlopen(request, timeout=min(5, remaining)) as response:
                if response.status == 200:
                    print("Bonus reads through Gateway are available")
                    return
                raise SystemExit(f"Unexpected Bonus probe status: HTTP {response.status}")
        except urllib.error.HTTPError as error:
            last_error = f"HTTP {error.code}"
            if not 500 <= error.code < 600:
                raise SystemExit(f"Bonus recovery probe failed: {last_error}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            last_error = "connection error or timeout"
        time.sleep(max(0, min(1, deadline - time.monotonic())))
    raise SystemExit(
        f"Bonus reads did not recover within {args.timeout:g}s; last error: {last_error}"
    )


if __name__ == "__main__":
    main()
