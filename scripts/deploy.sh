#!/bin/bash
# Deploy Callie to the Standard setup in docs/deploy.md. Needs the `cloud` lock.
#
#   scripts/deploy.sh                  deploy HEAD (must be on origin/main)
#   scripts/deploy.sh --sha <commit>   deploy another commit on origin/main
#   scripts/deploy.sh --rollback <sha> send all traffic back to that commit's revision
#
# Steps: build the image on Cloud Build (skipped if the tag exists), take a Cloud SQL backup,
# run migrations once with the callie-migrate job, load the seed, roll out callie-web, then
# point the worker VM at the same image. Secrets stay in Secret Manager; nothing here prints one.
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/gcloud/env.sh

mode=deploy
ref=HEAD
while [[ $# -gt 0 ]]; do
  case "$1" in
    --sha) ref="$2"; shift 2 ;;
    --rollback) mode=rollback; ref="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

git fetch --quiet origin main
sha=$(git rev-parse --verify "$ref^{commit}") || die "no such commit: $ref"
image="$IMAGE_BASE:$sha"
project_number=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
service_host="$SERVICE-$project_number.$REGION.run.app"
# Revisions are named callie-web-<first 12 of the SHA>-<time>. Cloud Run records image digests,
# not tags, so rollback finds a commit's revision by this name.
revision_prefix="$SERVICE-${sha:0:12}-"

point_worker() {
  log "Worker VM: switch to $image"
  gcloud compute instances add-metadata "$WORKER_VM" --zone="$ZONE" \
    --metadata="callie-image=$image,callie-ai-model=$PROD_AI_MODEL,callie-ai-plan-model=$PROD_AI_PLAN_MODEL" \
    >/dev/null
  # The VM writes its scripts from cloud-init at boot, so a changed cloud-init file needs a
  # reboot, not a service restart. Its hash in metadata says whether the VM has this one.
  local init=deploy/gcloud/worker-cloud-init.yaml want have
  want=$(shasum -a 256 "$init" | cut -c1-64)
  have=$(gcloud compute instances describe "$WORKER_VM" --zone="$ZONE" \
    --format='value(metadata.items.callie-init-sha256)' 2>/dev/null || true)
  if [[ "$want" != "$have" ]]; then
    echo "cloud-init changed; rebooting the worker to apply it"
    gcloud compute instances add-metadata "$WORKER_VM" --zone="$ZONE" \
      --metadata="callie-init-sha256=$want" --metadata-from-file=user-data="$init" >/dev/null
    gcloud compute instances stop "$WORKER_VM" --zone="$ZONE" >/dev/null
    gcloud compute instances start "$WORKER_VM" --zone="$ZONE" >/dev/null
  elif ! gcloud compute ssh "$WORKER_VM" --zone="$ZONE" --tunnel-through-iap --quiet \
      --command='sudo systemctl restart callie-worker.service' 2>/dev/null; then
    # stop is a clean shutdown: systemd stops the worker, which gets SIGTERM to drain.
    echo "SSH failed; stopping and starting the VM instead"
    gcloud compute instances stop "$WORKER_VM" --zone="$ZONE" >/dev/null
    gcloud compute instances start "$WORKER_VM" --zone="$ZONE" >/dev/null
  fi
}

check_health() {
  local url="https://$service_host/healthz/" code
  for _ in 1 2 3 4 5 6; do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$url" || true)
    echo "$url -> $code"
    [[ "$code" == 200 ]] && return 0
    sleep 10
  done
  die "health check failed"
}

if [[ "$mode" == rollback ]]; then
  log "Rollback to $sha"
  revision=$(gcloud run revisions list --service="$SERVICE" --region="$REGION" \
    --sort-by='~metadata.creationTimestamp' --format='value(metadata.name)' \
    | grep -m1 "^$revision_prefix" || true)
  [[ -n "$revision" ]] || die "no $SERVICE revision named $revision_prefix*"
  gcloud run services update-traffic "$SERVICE" --region="$REGION" --to-revisions="$revision=100"
  point_worker
  check_health
  log "Traffic is on $revision. Migrations were not rolled back."
  exit 0
fi

log "Checking the commit"
[[ -z "$(git status --porcelain)" ]] || die "working tree is dirty; commit or stash first"
git merge-base --is-ancestor "$sha" origin/main || die "$sha is not on origin/main"
echo "deploying $sha"

log "Image $image"
if gcloud artifacts docker images describe "$image" >/dev/null 2>&1; then
  echo "already built"
else
  gcloud builds submit --no-source --region="$REGION" --config=deploy/gcloud/cloudbuild.yaml \
    --substitutions="_GIT_SHA=$sha,_IMAGE=$IMAGE_BASE"
fi

log "Cloud SQL backup before migrating"
gcloud sql backups create --instance="$SQL_INSTANCE" --description="before deploy ${sha:0:12}"

# Same settings for the job and the service. libpq reads PGHOST (the Cloud SQL socket
# directory Cloud Run mounts) and PGPASSWORD, so DATABASE_URL carries neither.
# RESEND_API_KEY makes settings send reset email through Resend (EMAIL_BACKEND is the fallback).
# ANTHROPIC_API_KEY is read by PydanticAI's Anthropic provider for AI_MODEL and AI_PLAN_MODEL.
secrets="SECRET_KEY=$SECRET_KEY_SECRET:latest,PGPASSWORD=$DB_PASSWORD_SECRET:latest"
secrets="$secrets,RESEND_API_KEY=$RESEND_KEY_SECRET:latest"
secrets="$secrets,ANTHROPIC_API_KEY=$ANTHROPIC_KEY_SECRET:latest"
common=(--region="$REGION" --image="$image" --service-account="$SA"
  --set-cloudsql-instances="$SQL_CONNECTION" --set-secrets="$secrets" --cpu=1 --memory=512Mi)
env_file=$(mktemp)
trap 'rm -f "$env_file"' EXIT

write_env() {
  local hosts="$1" origins
  # shellcheck disable=SC2086 # split the comma list into words on purpose
  origins=$(printf 'https://%s,' ${hosts//,/ })
  cat > "$env_file" <<EOF
DATABASE_URL: "$WEB_DATABASE_URL"
PGHOST: "/cloudsql/$SQL_CONNECTION"
DEBUG: "False"
ALLOWED_HOSTS: "$hosts"
CSRF_TRUSTED_ORIGINS: "${origins%,}"
TRUST_X_FORWARDED_PROTO: "True"
SECURE_SSL_REDIRECT: "True"
SECURE_HSTS_SECONDS: "3600"
WEB_CONCURRENCY: "2"
AI_MODEL: "$PROD_AI_MODEL"
AI_PLAN_MODEL: "$PROD_AI_PLAN_MODEL"
EMAIL_BACKEND: "django.core.mail.backends.dummy.EmailBackend"
DEFAULT_FROM_EMAIL: "$FROM_EMAIL"
SITE_URL: "https://$service_host"
EOF
}

log "Migrations (job $MIGRATE_JOB)"
write_env "$service_host"
gcloud run jobs deploy "$MIGRATE_JOB" "${common[@]}" --env-vars-file="$env_file" \
  --args=migrate --max-retries=0 --task-timeout=15m --quiet
gcloud run jobs execute "$MIGRATE_JOB" --region="$REGION" --wait

log "Seed"
# load_seed is idempotent (#23). Images from before #23 skip it.
gcloud auth print-access-token | python3 -I deploy/gcloud/run_job.py "$PROJECT" "$REGION" \
  "$MIGRATE_JOB" bash -c 'if python manage.py help load_seed >/dev/null 2>&1; then
    exec python manage.py load_seed
  else
    echo "load_seed is not in this image yet"
  fi' >/dev/null

log "Web service $SERVICE"
# Cloud Run serves two URLs; allow both. The second exists only after the first deploy.
hosts="$service_host"
other=$(gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)' \
  2>/dev/null | sed 's#https://##' || true)
if [[ -n "$other" && "$other" != "$service_host" ]]; then hosts="$hosts,$other"; fi
write_env "$hosts"
gcloud run deploy "$SERVICE" "${common[@]}" --env-vars-file="$env_file" \
  --port=8080 --min-instances=2 --max-instances=2 --cpu-throttling --concurrency=40 \
  --timeout=120 --allow-unauthenticated --quiet --revision-suffix="${sha:0:12}-$(date +%s)" \
  --startup-probe=httpGet.path=/healthz/,httpGet.port=8080,periodSeconds=2,timeoutSeconds=2,failureThreshold=30
gcloud run services update-traffic "$SERVICE" --region="$REGION" --to-latest --quiet >/dev/null
other=$(gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)' \
  | sed 's#https://##')
if [[ ",$hosts," != *",$other,"* ]]; then
  write_env "$hosts,$other"
  gcloud run services update "$SERVICE" --region="$REGION" --env-vars-file="$env_file" --quiet \
    --revision-suffix="${sha:0:12}-$(date +%s)"
fi

point_worker
check_health
log "Deployed $sha"
