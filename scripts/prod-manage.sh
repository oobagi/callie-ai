#!/bin/bash
# Run one Django management command on production and print its output.
#   scripts/prod-manage.sh showmigrations accounts
# Cloud Run has no shell into a running container, so this runs the command as one execution
# of the callie-migrate job: same image, database, and secrets as the web service.
# Needs the `cloud` lock when the command changes data.
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/gcloud/env.sh

[[ $# -gt 0 ]] || die "usage: scripts/prod-manage.sh <command> [args...]"
status=0
execution=$(gcloud auth print-access-token \
  | python3 -I deploy/gcloud/run_job.py "$PROJECT" "$REGION" "$MIGRATE_JOB" python manage.py "$@") \
  || status=$?
[[ -n "$execution" ]] || exit 1
# Logs reach Cloud Logging a few seconds after the job ends.
sleep 15
gcloud logging read --order=asc --freshness=1h --format='value(textPayload)' \
  "resource.type=\"cloud_run_job\" AND labels.\"run.googleapis.com/execution_name\"=\"$execution\""
exit "$status"
