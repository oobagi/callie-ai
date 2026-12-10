# Shared names for the gcloud scripts. Sourced, not run.
# Every gcloud call uses the course configuration (docs/pipeline.md, rule 4).
export CLOUDSDK_ACTIVE_CONFIG_NAME=csci565
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

PROJECT=csci565-jwatson2-f26
REGION=us-central1
ZONE=us-central1-a
REPO=callie
IMAGE_BASE="$REGION-docker.pkg.dev/$PROJECT/$REPO/callie"
SERVICE=callie-web
MIGRATE_JOB=callie-migrate
SQL_INSTANCE=callie-db
SQL_CONNECTION="$PROJECT:$REGION:$SQL_INSTANCE"
DB_NAME=callie
DB_USER=callie
SA="callie-app@$PROJECT.iam.gserviceaccount.com"
WORKER_VM=callie-worker
SECRET_KEY_SECRET=callie-secret-key
DB_PASSWORD_SECRET=callie-db-password
# Sending-only Resend key for reset email (docs/deploy.md#email).
RESEND_KEY_SECRET=callie-resend-api-key
# Anthropic key for Callie's model calls, and the production model for chat and plans
# (docs/ai.md#provider-evaluation). Local and CI stay on AI_MODEL=test. To switch live AI off,
# run a deploy or rollback with PROD_AI_MODEL=test (docs/deploy.md#rollback).
ANTHROPIC_KEY_SECRET=callie-anthropic-api-key
PROD_AI_MODEL=${PROD_AI_MODEL:-anthropic:claude-haiku-5-5}
FROM_EMAIL=no-reply@callie.jadenwatson.me
# Database password reaches libpq as PGPASSWORD and the socket as PGHOST, so no URL holds it.
WEB_DATABASE_URL="postgres://$DB_USER@/$DB_NAME"

log() { printf '\n==> %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
