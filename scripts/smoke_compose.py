"""Offline HTTP probe for an isolated Compose CI project; no provider or publishing calls."""

import argparse
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main():
    if os.environ.get("AW_ALLOW_ISOLATED_SMOKE") != "1":
        raise SystemExit("Use only in an isolated fixture project; set AW_ALLOW_ISOLATED_SMOKE=1")
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["initial", "restored"])
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    base = "http://127.0.0.1:8000"
    token = os.environ["AW_API_TOKEN"]

    def request(path, body=None, authorized=True):
        headers = {"Content-Type": "application/json"}
        if authorized:
            headers["Authorization"] = "Bearer " + token
        data = None if body is None else json.dumps(body).encode()
        with urlopen(Request(base + path, data=data, headers=headers), timeout=5) as response:
            return json.load(response)

    for attempt in range(30):
        try:
            health = request("/healthz")
            break
        except (URLError, OSError):
            if attempt == 29:
                raise
            time.sleep(1)
    assert health["environment"] == "fixture" and not health["external_side_effects"]
    try:
        request("/stages", authorized=False)
    except HTTPError as exc:
        assert exc.code == 401
    else:
        raise AssertionError("Unauthenticated request must be refused")
    if args.phase == "initial":
        spec = {"schedule_key": "isolated-compose-smoke", "objective": "offline container probe"}
        run = request("/runs", spec)
        assert request("/runs", spec)["run_id"] == run["run_id"]
        for _ in range(3):
            run = request(f"/runs/{run['run_id']}/advance", {})
        args.state.write_text(json.dumps(run))
    else:
        before = json.loads(args.state.read_text())
        run = request(f"/runs/{before['run_id']}")
        assert run == before
        first = run["tasks"][0]
        cached = request(f"/tasks/{first['task_id']}/execute", {})
        assert cached["output_refs"] == first["result"]["output_refs"]
    states = {task["stage_id"]: task["state"] for task in run["tasks"]}
    assert [states[f"WF0{i}"] for i in range(4)] == ["succeeded", "succeeded", "blocked", "planned"]
    assert run["status"] == "blocked"
    print(json.dumps({"phase": args.phase, "checks": "passed", "states": states}))


if __name__ == "__main__":
    main()
