#!/bin/bash
# One-time setup for the Standard deployment (docs/deploy.md). Safe to rerun: each step skips
# what exists. Needs the `cloud` lock. Builds and deploys are in scripts/deploy.sh.
#
# Created before this script by the orchestrator, checked here: APIs, budget, Artifact
# Registry repo `callie`, service account `callie-app` and its roles, the four secrets.
#
# Usage: deploy/gcloud/provision.sh [--reset-db-password]
set -euo pipefail
cd "$(dirname "$0")/../.."
source deploy/gcloud/env.sh

reset_password=false
[[ "${1:-}" == "--reset-db-password" ]] && reset_password=true

log "Checking what must already exist"
gcloud artifacts repositories describe "$REPO" --location="$REGION" --format='value(name)' >/dev/null
gcloud iam service-accounts describe "$SA" --format='value(email)' >/dev/null
for secret in "$SECRET_KEY_SECRET" "$DB_PASSWORD_SECRET" "$RESEND_KEY_SECRET" "$ANTHROPIC_KEY_SECRET"; do
  gcloud secrets versions describe latest --secret="$secret" --format='value(state)' >/dev/null
done

log "Cloud SQL $SQL_INSTANCE"
if gcloud sql instances describe "$SQL_INSTANCE" --format='value(state)' >/dev/null 2>&1; then
  echo "exists: $(gcloud sql instances describe "$SQL_INSTANCE" --format='value(state)')"
else
  gcloud sql instances create "$SQL_INSTANCE" \
    --database-version=POSTGRES_18 --edition=ENTERPRISE --tier=db-f1-micro \
    --region="$REGION" --storage-type=SSD --storage-size=10GB \
    --backup-start-time=10:00 --retained-backups-count=7 \
    --deletion-protection --assign-ip
fi
# No authorized networks: Cloud Run and the Auth Proxy connect through IAM, not by IP.
[[ -z "$(gcloud sql instances describe "$SQL_INSTANCE" \
  --format='value(settings.ipConfiguration.authorizedNetworks)')" ]] \
  || die "$SQL_INSTANCE has authorized networks; remove them"

log "Database $DB_NAME and user $DB_USER"
gcloud sql databases describe "$DB_NAME" --instance="$SQL_INSTANCE" --format='value(name)' \
  >/dev/null 2>&1 || gcloud sql databases create "$DB_NAME" --instance="$SQL_INSTANCE"
if gcloud sql users list --instance="$SQL_INSTANCE" --format='value(name)' | grep -qx "$DB_USER"; then
  action=update
  $reset_password || action=skip
else
  action=create
fi
if [[ "$action" != skip ]]; then
  # The password goes from Secret Manager to the API over a pipe, never as an argument.
  { gcloud auth print-access-token; gcloud secrets versions access latest --secret="$DB_PASSWORD_SECRET"; } \
    | python3 -I deploy/gcloud/sql_user.py "$PROJECT" "$SQL_INSTANCE" "$DB_USER" "$action"
else
  echo "user $DB_USER exists (pass --reset-db-password to set it from the secret again)"
fi

log "Worker firewall: SSH from IAP only, deny every other inbound packet"
gcloud compute firewall-rules describe callie-worker-iap-ssh >/dev/null 2>&1 \
  || gcloud compute firewall-rules create callie-worker-iap-ssh --network=default \
    --direction=INGRESS --action=ALLOW --rules=tcp:22 --source-ranges=35.235.240.0/20 \
    --target-tags=callie-worker --priority=900
# Beats the default network's allow-ssh and allow-rdp rules (priority 65534) for this VM.
gcloud compute firewall-rules describe callie-worker-deny-ingress >/dev/null 2>&1 \
  || gcloud compute firewall-rules create callie-worker-deny-ingress --network=default \
    --direction=INGRESS --action=DENY --rules=all --source-ranges=0.0.0.0/0 \
    --target-tags=callie-worker --priority=1000

log "Worker VM $WORKER_VM"
if gcloud compute instances describe "$WORKER_VM" --zone="$ZONE" --format='value(status)' >/dev/null 2>&1; then
  echo "exists: $(gcloud compute instances describe "$WORKER_VM" --zone="$ZONE" --format='value(status)')"
  # Keep the boot config in sync. It takes effect on the next boot.
  # OS Login keeps SSH keys on the user's profile, not in project-wide metadata.
  gcloud compute instances add-metadata "$WORKER_VM" --zone="$ZONE" --metadata=enable-oslogin=TRUE \
    --metadata-from-file=user-data=deploy/gcloud/worker-cloud-init.yaml >/dev/null
  echo "boot config synced; reboot to apply: gcloud compute instances reset $WORKER_VM --zone=$ZONE"
else
  # The image tag is set by scripts/deploy.sh; until then the worker waits.
  gcloud compute instances create "$WORKER_VM" --zone="$ZONE" \
    --machine-type=e2-micro --image-family=cos-stable --image-project=cos-cloud \
    --boot-disk-size=10GB --boot-disk-type=pd-standard \
    --service-account="$SA" --scopes=cloud-platform --tags=callie-worker \
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
    --metadata-from-file=user-data=deploy/gcloud/worker-cloud-init.yaml \
    --metadata="enable-oslogin=TRUE,google-logging-enabled=true,callie-project=$PROJECT,callie-sql-connection=$SQL_CONNECTION,callie-image=${IMAGE:-}"
fi

log "Done. Next: scripts/deploy.sh"
