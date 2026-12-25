"""Standard-library node reporter. Run with python3 -m backend.agent."""
import argparse
import json
import os
import shutil
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


def metrics(scope, root):
    reading = {"scope": scope}
    try:
        disk = shutil.disk_usage(root)
        reading.update(disk_total=disk.total, disk_used=disk.used)
    except OSError:
        pass
    if scope == "host":
        try:
            values = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                name, _, value = line.partition(":")
                if name in {"MemTotal", "MemAvailable"}:
                    values[name] = int(value.split()[0]) * 1024
            if values.keys() >= {"MemTotal", "MemAvailable"}:
                reading.update(memory_total=values["MemTotal"], memory_used=values["MemTotal"] - values["MemAvailable"])
        except (OSError, ValueError):
            pass
        try:
            reading["load_1m"] = os.getloadavg()[0]
        except OSError:
            pass
    return reading


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--scope", choices=["host", "container"], default="host")
    args = parser.parse_args()
    token = os.environ.get("HUB_NODE_TOKEN")
    if not token or args.interval < 1:
        parser.error("Set HUB_NODE_TOKEN and use a positive interval")
    opener = build_opener(NoRedirect)
    while True:
        request = Request(f"{args.hub.rstrip('/')}/api/agent/{args.node}", method="POST",
                          data=json.dumps(metrics(args.scope, "/")).encode(),
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=10):
                pass
        except HTTPError as exc:
            print(f"Report rejected (HTTP {exc.code})", flush=True)
            if exc.code in (401, 403, 404):
                return
        except (URLError, OSError):
            print("Could not reach hub", flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
