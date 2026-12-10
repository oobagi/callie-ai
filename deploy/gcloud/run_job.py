"""Run one execution of a Cloud Run job with different arguments and wait for it.

`gcloud run jobs execute --args` fails on some gcloud versions (the API rejects a field they
send), so this calls the Run v2 API. Reads an access token on stdin.
Usage:
    gcloud auth print-access-token |
        python3 -I deploy/gcloud/run_job.py PROJECT REGION JOB ARG...
Prints the execution name. Exits 1 if the execution fails.
"""

import json
import sys
import time
import urllib.request

project, region, job, *args = sys.argv[1:]
token = sys.stdin.readline().strip()
api = "https://run.googleapis.com/v2"


def call(url, body=None):
    request = urllib.request.Request(url, data=body and json.dumps(body).encode())
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


operation = call(
    f"{api}/projects/{project}/locations/{region}/jobs/{job}:run",
    {"overrides": {"containerOverrides": [{"args": args}]}},
)
execution = operation.get("metadata", {}).get("name", "").rsplit("/", 1)[-1]
print(f"execution {execution} started", file=sys.stderr)
deadline = time.monotonic() + 30 * 60
while not operation.get("done"):
    if time.monotonic() > deadline:
        sys.exit(f"execution {execution} still running after 30 minutes")
    time.sleep(5)
    operation = call(f"{api}/{operation['name']}")
print(execution)
if "error" in operation:
    print(
        f"execution {execution} failed: {operation['error'].get('message')}",
        file=sys.stderr,
    )
    sys.exit(1)
print(f"execution {execution} succeeded", file=sys.stderr)
