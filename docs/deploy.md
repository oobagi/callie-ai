# Deploy

How Callie runs on Google Cloud. Jaden chose the Standard option on Dec 9: Cloud Run for the
web app, Cloud SQL for the database, and one free-tier VM for the worker. Choices and reasons
are in [Decisions](decisions.md#cloud). #50 adds the scripts and the setup, deploy, and rollback
steps.

## Setup

- Project `csci565-jwatson2-f26`, Jaden's school account, $50 education credit.
- Every cloud command and script sets `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565`.
- Region `us-central1` for everything.

## What runs

| Piece | Choice |
| --- | --- |
| Image | One Docker image (nginx + Gunicorn on port 8080), built on Cloud Build for linux/amd64, tagged with the git SHA, stored in Artifact Registry repo `callie` (keeps 3) |
| Web | Cloud Run service `callie-web`: 1 vCPU, 512 MiB, min and max 2 instances, request-based billing, public, default `run.app` URL over HTTPS, service account `callie-app` |
| Database | Cloud SQL `callie-db`: PostgreSQL 18, Enterprise, `db-f1-micro`, 10 GB SSD, automatic backups, deletion protection, public IP with no authorized networks. Cloud Run connects through its built-in Cloud SQL connection; the worker through the Auth Proxy. |
| Migrations | Cloud Run job `callie-migrate`, same image, runs `migrate` and `createcachetable` before each deploy |
| Worker | VM `callie-worker`: `e2-micro` (free tier), Container-Optimized OS, 10 GB standard disk, ephemeral external IP for outbound calls, no NAT. Runs the procrastinate worker and the Auth Proxy as two containers from cloud-init. Account `callie-app`. |
| Firewall | The worker takes SSH only from IAP (35.235.240.0/20); every other inbound packet is denied |
| Secrets | Secret Manager: `callie-secret-key`, `callie-db-password`. Cloud Run reads them with `--set-secrets`; the VM reads them at boot through the metadata-server token. None in the image, metadata, repo, or logs. |
| Email | None yet: no domain, so no sending domain. Reset email is dropped (#61). |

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
| Secret Manager, 2 secrets | 6 versions free | $0.00 |
| Cloud Build, default machine | 2,500 build-minutes a month free | $0.00 |
| Budget, logs under 50 GB | free | $0.00 |
| **Total** | | **about $1.17** |

- If the free tier does not cover the VM, add $0.20 for the `e2-micro` and $0.01 for the disk.
- Thu Dec 10 to the end of Fri Dec 25 is about 16 days: about **$19** of the $50 credit.
- AI is separate; see [AI](ai.md#limits).

## Spending controls

- One budget on the billing account, scoped to the project, for $50. Email alerts at 50%, 75%,
  90%, and 100% of actual spend, plus 100% of forecast. A budget only warns; it does not stop
  spending.
- Max instances 2 caps Cloud Run. Cloud SQL stays on the smallest tier. Cloud Build uses the
  default machine, which the free tier covers.
- Nothing else gets created without Jaden's yes.
- At the 90% alert, run the teardown unless grading is still open; then tell Jaden and link
  Anwaar's $50 credit instead.

## Rollback

Each deploy is a new Cloud Run revision. Rolling back sends all traffic to an earlier revision:

```sh
CLOUDSDK_ACTIVE_CONFIG_NAME=csci565 gcloud run services update-traffic callie-web \
  --region=us-central1 --to-revisions=<revision>=100
```

Migrations do not roll back, so each migration must work with the code before it. Restore a
Cloud SQL backup only if data itself is broken.

## Teardown

After grading, and no later than Sat Dec 26. In this order:

1. Cloud Run service `callie-web` and job `callie-migrate`.
2. VM `callie-worker` (its disk goes with it) and the firewall rules `callie-worker-iap-ssh` and
   `callie-worker-deny-ingress`.
3. Export a final database dump if wanted, turn off deletion protection, delete `callie-db`. Its
   backups go with it.
4. Artifact Registry repo `callie`, the secrets, and the service account `callie-app`.
5. Check the billing report the next day for anything left.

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
- [Cloud Build pricing](https://cloud.google.com/build/pricing)
