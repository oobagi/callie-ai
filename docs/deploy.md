# Deploy

How Callie runs on Google Cloud. Jaden chose the Standard option on Dec 9: Cloud Run for the
web app, Cloud SQL for the database, and one free-tier VM for the worker. Choices and reasons
are in [Decisions](decisions.md#cloud).

Live at <https://callie-web-704484046063.us-central1.run.app>.

## Setup

- Project `csci565-jwatson2-f26`, Jaden's school account, $50 education credit.
- Every cloud command and script sets `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565`.
- Region `us-central1` for everything.

## What runs

| Piece | Choice |
| --- | --- |
| Image | One Docker image (nginx + Gunicorn on port 8080), built on Cloud Build for linux/amd64, tagged with the git SHA, stored in Artifact Registry repo `callie` (keeps the newest 5) |
| Web | Cloud Run service `callie-web`: 1 vCPU, 512 MiB, min and max 2 instances, request-based billing, public, default `run.app` URL over HTTPS, service account `callie-app` |
| Database | Cloud SQL `callie-db`: PostgreSQL 18, Enterprise, `db-f1-micro`, 10 GB SSD, automatic backups, deletion protection, public IP with no authorized networks. Cloud Run connects through its built-in Cloud SQL connection; the worker through the Auth Proxy. |
| Migrations | Cloud Run job `callie-migrate`, same image, runs `migrate` and `createcachetable` before each deploy |
| Worker | VM `callie-worker`: `e2-micro` (free tier), Container-Optimized OS, 10 GB standard disk, ephemeral external IP for outbound calls, no NAT. Runs the procrastinate worker and the Auth Proxy as two containers from cloud-init. Account `callie-app`. |
| Firewall | The worker takes SSH only from IAP (35.235.240.0/20); every other inbound packet is denied |
| Secrets | Secret Manager: `callie-secret-key`, `callie-db-password`, `callie-resend-api-key`, and `callie-anthropic-api-key`. Cloud Run reads them with `--set-secrets`; the VM reads them at boot through the metadata-server token. None in the image, metadata, repo, or logs. |
| Email | Reset email from `no-reply@callie.jadenwatson.me` through Resend's HTTP API (GCP blocks SMTP port 25). See [Email](#email). |

## Cost

List prices for `us-central1`, checked Dec 9, 2026 ([Sources](#sources)). One day is 24 hours.

| Line | Rate | Per day |
| --- | --- | --- |
| Cloud Run CPU, 2 idle min instances × 1 vCPU | $0.0000025 per vCPU-second idle | $0.43 |
| Cloud Run memory, 2 × 0.5 GiB | $0.0000025 per GiB-second | $0.22 |
| Cloud Run active time | CPU $0.000024 per vCPU-second while serving; about 1 busy hour a day | about $0.08 |
| Cloud Run requests | $0.40 per million | under $0.01 |
| Cloud SQL `db-f1-micro` | $0.0105 per hour | $0.25 |
| Cloud SQL 10 GB SSD | $0.000233 per GB-hour | $0.06 |
| Cloud SQL backups, about 1 GB | $0.00011 per GB-hour | under $0.01 |
| Worker `e2-micro` and 10 GB standard disk | Free tier: one `e2-micro` and 30 GB standard disk a month in `us-central1` | $0.00 |
| Worker external IP | $0.005 per hour (free tier is 1 hour a month) | $0.12 |
| Migrate job, about 1 minute per deploy | Cloud Run job rates | under $0.01 |
| Artifact Registry, 3 images | 0.5 GB free, then $0.10 per GB-month | under $0.01 |
| Secret Manager, 4 secrets | 6 versions free | $0.00 |
| Cloud Build, default machine | 2,500 build-minutes a month free | $0.00 |
| Budget, logs under 50 GB | free | $0.00 |
| **Total** | | **about $1.17** |

- If the free tier does not cover the VM, add $0.20 for the `e2-micro` and $0.01 for the disk.
- Thu Dec 10 to the end of Fri Dec 25 is about 16 days: about **$19** of the $50 credit.
- AI is separate; see [AI](ai.md#limits).

## Spending controls

- One budget on the billing account, scoped to the project, for $50. Email alerts at 25%, 50%,
  75%, 90%, and 100% of actual spend, plus 90% of forecast. A budget only warns; it does not stop
  spending.
- Max instances 2 caps Cloud Run. Cloud SQL stays on the smallest tier. Cloud Build uses the
  default machine, which the free tier covers.
- Nothing else gets created without Jaden's yes.
- At the 90% alert, run the teardown unless grading is still open; then tell Jaden and link
  Anwaar's $50 credit instead.

## First-time setup

Hold the `cloud` lock. The orchestrator already enabled the APIs and created the budget, the
`callie` registry, the `callie-app` service account and its roles, and the four bound secrets. Then:

```sh
deploy/gcloud/provision.sh
```

It skips anything that exists. It creates or checks Cloud SQL, the `callie` database and user
(password piped from the secret, never on a command line), the two worker firewall rules, and
the worker VM. Pass `--reset-db-password` after rotating the password secret.

## Deploy

Needs, on the machine that runs it: `gcloud` with a configuration named `csci565`, signed in as
an account with deploy rights on the project; `git` with `origin` pointing at GitHub; `curl`;
and `python3`. The first IAP SSH to the worker makes an SSH key and adds it to that account
through OS Login. The scripts set `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565` themselves
(`deploy/gcloud/env.sh`).

From a clean checkout, with the `cloud` lock:

```sh
scripts/deploy.sh               # deploys HEAD; it must be on origin/main
scripts/deploy.sh --sha <sha>   # any other commit on origin/main (short SHAs work)
```

It fetches `origin/main` and refuses a dirty tree or a commit not on it, then:

1. Builds the image on Cloud Build from the GitHub commit, tagged with the full SHA, and pushes
   it to Artifact Registry (skipped if the tag exists). The SHA is baked into the image as
   `GIT_SHA`.
2. Takes an on-demand Cloud SQL backup.
3. Runs migrations once (`callie-migrate` job: `migrate`, then `createcachetable`), then
   `load_seed`, which changes nothing when rerun.
4. Rolls out `callie-web` as revision `callie-web-<first 12 of the SHA>-<time>`. A new revision
   gets traffic only after its `/healthz/` startup probe passes, so the site stays up.
5. Points the worker VM at the same image and AI model (instance metadata) and restarts the
   worker over IAP SSH with OS Login. If SSH fails, it stops and starts the VM, which shuts the
   worker down cleanly. If `deploy/gcloud/worker-cloud-init.yaml` changed since the VM last got
   it (a SHA-256 in metadata), it syncs the file and stops and starts the VM instead, because
   the boot scripts are written only at boot. Each worker start deletes images no container
   is using before it pulls, so old images can't fill the 10 GB disk (that stopped all jobs on
   Dec 11).
6. Checks `https://<url>/healthz/` up to 6 times, 10 seconds apart, and fails if it never
   answers 200.

`deploy/smoke-test.sh` is not part of the deploy. CI runs it on every pull request against the
built image (health, static files, `/server_info/`, and 503 with the database stopped).

The worker VM reads its image from instance metadata and its secrets from Secret Manager each
time it starts. It waits, logging why, until the image has the `procrastinate` command (#7).

### Check a deploy

1. `https://callie-web-704484046063.us-central1.run.app/healthz/` answers 200.
2. `/server_info/` shows `git_sha` equal to the full SHA you deployed.
3. Reload `/server_info/` a few times. `instance` reads `callie-web-<sha>-<time>/<instance id>`,
   and two different instance ids show up, one per Cloud Run instance (#167). Images built
   before #167 show `localhost`.
4. The worker's logs show `callie-worker: starting <image>` with the same SHA:

   ```sh
   CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud compute ssh callie-worker --zone=us-central1-a \
     --tunnel-through-iap --command='sudo journalctl -u callie-worker -n 20'
   ```

## Server info

`/server_info/` (#50) answers JSON from an allowlist in `config/views.py`: the instance name,
`git_sha`, the server's location from an IP lookup, Django and Python versions, debug, hosts,
HTTPS and cookie settings, the session, cache and database engines, time zone, and installed
apps. The handout's example prints the whole settings object. Ours doesn't, because that
includes `SECRET_KEY`, the database password, and API keys, and the site is public. New fields
go on the allowlist only if they are safe to post publicly.

## Email

Password-reset email goes out through Resend from `no-reply@callie.jadenwatson.me`, using a
Resend account only for Callie (free tier: 100 emails a day, 3,000 a month). The domain is
verified in Resend. The key has sending access only and lives in Secret Manager as
`callie-resend-api-key`; `scripts/deploy.sh` binds it to the web service and migrate job as the
`RESEND_API_KEY` secret reference, and the worker reads it at boot like the other secrets. With
the key set, settings send through Resend's HTTP API; logs and errors never show the key or the
message. Reset links are `https://<site host>/accounts/password/reset/key/...`, single use, and
expire after 3 days (Django's default). Reset requests are limited to 5 a minute per email and
20 a minute per IP, counted in the database cache, so the limit holds across both web instances
and every Gunicorn worker.

The worker sends no email today. Its boot config picks up the key after
`deploy/gcloud/provision.sh` syncs it and the VM restarts
(`gcloud compute instances reset callie-worker --zone=us-central1-a`).

To rotate the key, see [Secrets](#secrets).

### Check a live reset

After a deploy, with the team test inbox:

1. Confirm the revision has the key by reference, not by value. This prints
   `callie-resend-api-key` and no key:

   ```sh
   CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud run services describe callie-web \
     --region=us-central1 --format='yaml(spec.template.spec.containers[0].env)' \
     | grep -A3 RESEND_API_KEY
   ```

2. Open `https://callie-web-704484046063.us-central1.run.app/accounts/password/reset/` and send
   a reset for the test inbox's account. The page says to check your email.
3. The email arrives from `no-reply@callie.jadenwatson.me`. Its link starts with
   `https://callie-web-704484046063.us-central1.run.app/accounts/password/reset/key/`.
4. Open the link, set a new password, and log in with it.
5. Open the same link again: the page says "Reset link expired".
6. Send a reset for an address with no account: the page and redirect match step 2.
7. Send 6 resets for one address within a minute: the sixth answers HTTP 429.
8. Search the last hour of logs for a Resend key (expect `0`), then find the send:

   ```sh
   CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud logging read --freshness=1h \
     'resource.type="cloud_run_revision" AND resource.labels.service_name="callie-web"' \
     --format='value(textPayload)' > /tmp/callie-logs.txt
   grep -cE 're_[A-Za-z0-9_]{16,}' /tmp/callie-logs.txt
   grep 'Resend accepted email' /tmp/callie-logs.txt
   ```

   Each send logs `Resend accepted email <id>`; Resend's dashboard shows the same id as
   delivered. A refused send logs `Resend refused an email: HTTP <code> <error name>`.

## Secrets

All four live only in Secret Manager in the project. Values never go in the repo, the image,
instance metadata, a command line, or logs.

| Secret | Read as | Used by |
| --- | --- | --- |
| `callie-secret-key` | `SECRET_KEY` | web, migrate job, worker |
| `callie-db-password` | `PGPASSWORD`; also the `callie` database user's password | web, migrate job, worker |
| `callie-resend-api-key` | `RESEND_API_KEY` | web, migrate job, worker |
| `callie-anthropic-api-key` | `ANTHROPIC_API_KEY` | web, migrate job, worker. Bound since #32; production runs `AI_MODEL` (chat) on `anthropic:claude-haiku-5-5` and `AI_PLAN_MODEL` (plans and reworks) on `anthropic:claude-sonnet-5-5`, set as `PROD_AI_MODEL` and `PROD_AI_PLAN_MODEL` in `deploy/gcloud/env.sh` ([AI](ai.md#default-model)). Workspace cap $10 a month, auto-reload off. |

Cloud Run reads `latest` when an instance starts; the worker reads `latest` each time its
service starts. To rotate one, with the `cloud` lock:

1. Write the new value to a file that holds only that value, outside the repo.
2. Add it as a new version, then delete the file:

   ```sh
   CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud secrets versions add <secret> --data-file=<file>
   ```

3. For `callie-db-password` only: set the database user's password from the secret.
   Connections that use the old password fail until step 4 finishes.

   ```sh
   deploy/gcloud/provision.sh --reset-db-password
   ```

4. Run `scripts/deploy.sh --sha <live sha>`, with the SHA `/server_info/` shows. It skips the
   build and makes a new revision, which reads the new version, and restarts
   the worker, which does too.
5. Disable the old version once the site works:
   `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud secrets versions disable <version> --secret=<secret>`.

A new `callie-secret-key` signs everyone out and voids open reset links.

## Management commands

Cloud Run has no shell into a running container. This runs one command as an execution of the
`callie-migrate` job, with the same image, database, and secrets, and prints its output:

```sh
scripts/prod-manage.sh showmigrations
```

### Demo AI access

Every household is on the free trial ([AI limits](ai.md#limits)). To give a demo account the
weekly limits, hold the `cloud` lock and use the user ID (Django admin, Users, shows it):

```sh
scripts/prod-manage.sh grant_demo_ai --user-id <id>
scripts/prod-manage.sh grant_demo_ai --user-id <id> --revoke
```

`--email <verified address>` works as a fallback, only for an address the user has verified.
The job's arguments stay in the Cloud Run execution history, so the address does too. Never put
it in the repo, an issue, or a PR.

It prints only the household and user IDs. `--revoke` puts the household back on the trial,
counting what it already used.

## Rollback

Each deploy is a new Cloud Run revision named `callie-web-<first 12 of the SHA>-<time>`. To send
all traffic back to an earlier commit's revision and point the worker at that image:

```sh
scripts/deploy.sh --rollback <sha>
```

Rollback reads the model settings from your checkout, not the target commit. Rolling back to a
commit from before live AI (#186) needs `PROD_AI_MODEL=test` in front, or that old code runs on
real models ([Turn live AI off](#turn-live-ai-off)).

By hand, if the script can't run (the worker keeps its image):

```sh
CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud run revisions list --service=callie-web --region=us-central1
CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud run services update-traffic callie-web \
  --region=us-central1 --to-revisions=<revision>=100
```

The registry keeps the newest 5 images, so rollback reaches the last 5 builds. Only revisions
from `scripts/deploy.sh` carry the SHA in their name. The next deploy sends traffic back to the
newest revision.

`--rollback` skips the clean-tree check, the build, the backup, and migrations. It moves web
traffic, points the worker at that commit's image and restarts it, then checks `/healthz/`.

### Turn live AI off

Chat and plans run on the worker, and a rollback keeps the worker on the production model. To stop
model calls without changing code, deploy or roll back with the test model:

```sh
PROD_AI_MODEL=test scripts/deploy.sh --rollback <live sha>
```

Callie then answers with canned test output. Run the same command without `PROD_AI_MODEL` to turn
it back on.

### Migrations

Rollback leaves the database as it is, so old code runs on the new schema. That is safe because,
since the site went live, every migration is additive only
([pipeline](pipeline.md#migration-train)): new tables, new nullable or defaulted columns, new
indexes. A drop or rename waits for a later deploy, after no live code uses the column.

If a migration itself must be undone:

1. Roll back the code first: `scripts/deploy.sh --rollback <last good sha>`.
2. Take a backup:
   `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud sql backups create --instance=callie-db`.
3. Reverse it with the migrate job, which still holds the newer image that knows the migration:

   ```sh
   scripts/prod-manage.sh migrate <app> <last good migration>
   ```

4. Revert the migration on `main` in a PR, so the next deploy does not apply it again.

Reversing a migration can delete data, so get Jaden's yes before step 3. Restore a Cloud SQL
backup only if the data itself is broken.

## Teardown

Only with Jaden's yes. After grading, and no later than Sat Dec 26, with
`CLOUDSDK_ACTIVE_CONFIG_NAME=csci565`. In this order:

```sh
gcloud run services delete callie-web --region=us-central1
gcloud run jobs delete callie-migrate --region=us-central1
gcloud compute instances delete callie-worker --zone=us-central1-a   # disk goes with it
gcloud compute firewall-rules delete callie-worker-iap-ssh callie-worker-deny-ingress
# Export a final dump first if wanted. Backups go with the instance.
gcloud sql instances patch callie-db --no-deletion-protection
gcloud sql instances delete callie-db
gcloud artifacts repositories delete callie --location=us-central1
gcloud secrets delete callie-secret-key
gcloud secrets delete callie-db-password
gcloud secrets delete callie-resend-api-key
gcloud secrets delete callie-anthropic-api-key
gcloud iam service-accounts delete callie-app@csci565-jwatson2-f26.iam.gserviceaccount.com
```

OS Login keeps the SSH key on the deployer's Google profile; remove it with
`gcloud compute os-login ssh-keys remove --key-file="$HOME/.ssh/google_compute_engine.pub"`. Check the
billing report the next day for anything left.

## Known gaps

- Cloud Build runs as the Compute Engine default service account, which has `roles/editor`.
- `callie-app` reads secrets and the registry with project-wide roles, not per secret or repo.

## Not chosen

- **Full** (load balancer, managed instance group of 2 `e2-small`, Cloud NAT, a domain with a
  managed certificate): about $2.05 a day, plus a domain and a certificate wait. It is the
  handout's Full Deployment; Standard is a Cloud Run hybrid, which is not, so Jaden tells the
  instructor.
- **Minimal** (Cloud Run with SQLite): about $0.35 a day, but procrastinate needs PostgreSQL and
  data is lost on every restart.

## Sources

- [Cloud Run pricing](https://cloud.google.com/run/pricing)
- [Cloud SQL pricing](https://cloud.google.com/sql/pricing)
- [Compute Engine VM pricing](https://cloud.google.com/products/compute/pricing/general-purpose)
- [Free tier](https://cloud.google.com/free)
- [Disk pricing](https://cloud.google.com/compute/disks-image-pricing)
- [IP address pricing](https://cloud.google.com/vpc/network-pricing)
- [Artifact Registry pricing](https://cloud.google.com/artifact-registry/pricing)
- [Secret Manager pricing](https://cloud.google.com/secret-manager/pricing)
- [Cloud Run secrets](https://cloud.google.com/run/docs/configuring/services/secrets)
- [Cloud Build pricing](https://cloud.google.com/build/pricing)
- [Resend send email API](https://resend.com/docs/api-reference/emails/send-email)
- [Resend quotas](https://resend.com/docs/knowledge-base/account-quotas-and-limits)
