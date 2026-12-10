"""Create or update the Cloud SQL user without putting the password in any command line.

Reads two lines on stdin: an access token, then the password. Usage (see provision.sh):
  { gcloud auth print-access-token; gcloud secrets versions access latest --secret=...; } \
    | python3 -I deploy/gcloud/sql_user.py PROJECT INSTANCE USER create|update
"""

import json
import sys
import urllib.parse
import urllib.request

project, instance, user, action = sys.argv[1:5]
token = sys.stdin.readline().strip()
password = sys.stdin.read()
if not token or not password:
    sys.exit("missing token or password on stdin")

api = "https://sqladmin.googleapis.com/v1"
base = f"{api}/projects/{project}/instances/{instance}/users"
body = json.dumps({"name": user, "password": password}).encode()
if action == "create":
    request = urllib.request.Request(base, data=body, method="POST")
else:
    query = urllib.parse.urlencode({"name": user})
    request = urllib.request.Request(f"{base}?{query}", data=body, method="PUT")
request.add_header("Authorization", f"Bearer {token}")
request.add_header("Content-Type", "application/json")
with urllib.request.urlopen(request, timeout=60) as response:
    operation = json.load(response)
print(f"user {action}: operation {operation.get('name')} {operation.get('status')}")
