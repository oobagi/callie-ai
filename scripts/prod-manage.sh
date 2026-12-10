#!/bin/bash
# Run one Django management command on production and print its output.
#   scripts/prod-manage.sh showmigrations accounts
#   scripts/prod-manage.sh run_rotation_task
# Cloud Run has no shell into a running container, so this runs the command as one execution
# of the callie-migrate job: same image, database, and secrets as the web service.
# Needs the `cloud` lock when the command changes data.
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/gcloud/env.sh

[[ $# -gt 0 ]] || die "usage: scripts/prod-manage.sh <command> [args...]"
args="python@@manage.py"
for arg in "$@"; do
  [[ "$arg" != *@@* ]] || die "arguments cannot contain @@"
  args="$args@@$arg"
done

execution=$(gcloud run jobs execute "$MIGRATE_JOB" --region="$REGION" --wait \
  --args="^@@^$args" --format='value(metadata.name)') || status=$?
execution=${execution:-$(gcloud run jobs executions list --job="$MIGRATE_JOB" --region="$REGION" \
  --limit=1 --format='value(metadata.name)')}
# Logs reach Cloud Logging a few seconds after the job ends.
sleep 10
gcloud logging read --order=asc --freshness=1h --format='value(textPayload)' \
  "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"$MIGRATE_JOB\" AND labels.\"run.googleapis.com/execution_name\"=\"$execution\""
exit "${status:-0}"
