# Deploy

How Callie runs on Google Cloud. Choices and their reasons are in
[Decisions](decisions.md#cloud). #50 adds the deploy script steps; #50 and #51 add the
`/server_info/` redaction note.

Nothing here exists yet. Every resource waits for Jaden's yes on its batch.

## Setup

- Project `csci565-jwatson2-f26`, Jaden's school account, $50 education credit.
- Every cloud command and script sets `CLOUDSDK_ACTIVE_CONFIG_NAME=csci565`. That gcloud
  configuration does not exist on the Mac yet (checked Dec 9), so Jaden creates it and logs in
  before batch 1.
- Region `us-central1`. Cloud SQL and the app servers share it.

## What runs

| Piece | Choice |
| --- | --- |
| Image | One Docker image (nginx + Gunicorn), built on Cloud Build for linux/amd64, stored in Artifact Registry repo `callie` |
| App servers | Regional managed instance group `callie-mig`, 2 × `e2-small` (2 shared vCPU, 2 GB), Container-Optimized OS, 10 GB balanced boot disk, no external IP |
| Per VM | Three containers started by cloud-init: `web` (nginx + Gunicorn on port 80), `worker` (procrastinate), `cloud-sql-proxy` |
| Worker | The procrastinate worker runs on both VMs. procrastinate locks jobs in PostgreSQL, so two workers never run the same job. The daily periodic task is deferred once. |
| Database | Cloud SQL PostgreSQL 18, Enterprise edition, `db-f1-micro`, 10 GB SSD, automatic backups, deletion protection, public IP with no authorized networks, reached only through the Auth Proxy |
| Secrets | Secret Manager. The VM service account reads them at boot. Nothing secret in instance metadata, the image, or the repo. |
| Front door | Global external Application Load Balancer on a reserved global static IP, Google-managed certificate, HTTP to HTTPS redirect, backend timeout 120 s |
| Egress | Cloud NAT for outbound calls (AI provider, email). Private Google Access on the subnet so image pulls skip NAT. |
| Email | Resend over SMTP: `smtp.resend.com`, port 587, STARTTLS, user `resend`, password is the API key. Django's built-in SMTP backend, no new package. |
| Domain | Bought by Jaden at Porkbun; apex A record points at the static IP |

## Cost

Prices are list prices for `us-central1`, checked Dec 9, 2026 (links in [Sources](#sources)).
One day is 24 hours.

| Line | Rate | Per day |
| --- | --- | --- |
| 2 app servers, `e2-small` | $0.016753 per hour each | $0.80 |
| 2 boot disks, 10 GB balanced | $0.000137 per GB-hour | $0.07 |
| Load balancer, 2 forwarding rules (443 and the 80 redirect) | $0.025 per hour covers the first 5 | $0.60 |
| Load balancer data | $0.008 per GB in and out, about 1 GB a day | $0.02 |
| Static IP | Free while on a forwarding rule; $0.01 per hour while reserved and unused | $0.00 |
| Cloud NAT | $0.0014 per VM-hour, $0.005 per NAT IP-hour, $0.045 per GB (about 1 GB a day) | $0.23 |
| Cloud SQL `db-f1-micro` | $0.0105 per hour | $0.25 |
| Cloud SQL 10 GB SSD | $0.000233 per GB-hour | $0.06 |
| Cloud SQL backups, about 2 GB | $0.00011 per GB-hour | $0.01 |
| Artifact Registry, about 1.5 GB | 0.5 GB free, then $0.10 per GB-month | under $0.01 |
| Secret Manager, about 10 versions | 6 free, then $0.06 per version-month | $0.01 |
| Cloud Build | 2,500 build-minutes a month free | $0.00 |
| Managed certificate, budget, logs under 50 GB | free | $0.00 |
| **Total** | | **about $2.05** |

- **Through Dec 25:** Thu Dec 10 09:00 to the end of Fri Dec 25 is about 15.6 days, so about
  **$32** of the $50 credit.
- **Domain:** $11.81 for a year of `.com` at Porkbun, paid by Jaden, not from the credit.
- **Email:** Resend free plan, $0.
- **AI:** separate; see [AI](ai.md#limits).
- **If money runs short:** drop to 2 × `e2-micro` (1 GB) only if a VM stays under about 700 MB
  in use; that saves $0.40 a day.

## Spending controls

- One budget on the billing account, scoped to the project, for $50. Email alerts at 50%, 75%,
  90%, and 100% of actual spend, plus 100% of forecast. A budget only warns; it does not stop
  spending.
- At the 90% alert, run the teardown unless grading is still open; then tell Jaden and link
  Anwaar's $50 credit instead.
- Delete test resources the same hour. Keep at most 3 images (Artifact Registry cleanup policy).

## Teardown

After grading, and no later than Sat Dec 26. In this order:

1. Forwarding rules, target proxies, URL maps, certificate, backend service, health check.
2. Instance group, then the instance template.
3. Cloud NAT and its router; firewall rules.
4. Release the static IP (an unused one costs $0.24 a day).
5. Export a final database dump if wanted, turn off deletion protection, delete Cloud SQL.
6. Delete the Artifact Registry repo and the secrets.
7. Check the billing report the next day for anything left.

## Thursday Dec 10 timeline

| Time (Pacific) | Step | Who |
| --- | --- | --- |
| 08:30 | Create the `csci565` gcloud config and log in; confirm billing is linked; create the budget; buy the domain; sign up for Resend | Jaden |
| 09:00 | Yes on batch 1; #48 runs (Cloud SQL usually takes 5 to 15 minutes to create) | Jaden, then agent |
| As soon as the IP exists | Add the apex A record at Porkbun; add Resend's DNS records | Jaden |
| 10:30 | Yes on batch 2; #49 creates the certificate first so it provisions while the servers come up | Jaden, then agent |
| 12:00 | Decide Full or a fallback (below) | Jaden |
| 18:00 | Last merge | |
| 18:30 | Deploy | agent |
| 19:30 | Hosted acceptance (#51) | agent, humans |

The certificate turns ACTIVE only after the domain resolves to the load balancer IP. Google's
docs say provisioning can take up to 60 minutes, the load balancer can take another 30 minutes
to serve it, and DNS changes typically spread in a few hours. So the A record goes in the moment
the IP exists, about 90 minutes before the servers are up.

## Fallbacks

Decide at noon Thursday. Stay on Full if batch 1 is done and both servers are HEALTHY behind the
load balancer by then; the certificate may still be provisioning.

| Option | What | Per day | Through Dec 25 | Time to stand up | Course |
| --- | --- | --- | --- | --- | --- |
| Full (plan) | Load balancer, 2 VMs, Cloud SQL, domain, HTTPS | about $2.05 | about $32 | about 4 hours plus certificate wait | Matches the approved proposal |
| Standard | Cloud Run, min and max instances 2 (request-based, 1 vCPU, 512 MB), Cloud SQL from batch 1, worker on one `e2-small` VM with its own IP | about $1.50 | about $24 | about 2 hours, reuses batch 1 | Allowed by the revised handout, but not Full; differs from the proposal, so Jaden tells the instructor |
| Minimal | Cloud Run, min and max 1, SQLite in the container | about $0.35 | about $6 | about 30 minutes | Allowed, but procrastinate needs PostgreSQL, so AI jobs and rotation stop without code changes, and data is lost on every restart. Last resort only. |

- Standard puts the worker on a VM because request-based Cloud Run throttles CPU between
  requests; an always-on Cloud Run instance costs about $1.73 a day per vCPU.
- Every option still needs a verified sending domain for reset email, so buy the domain either
  way.

## Approval batches

Jaden says yes to each batch before anything in it is created. The agent posts the exact
commands first.

### Batch 1: #48 registry, Cloud SQL, secrets (about $0.33 a day)

| Resource | Cost per day |
| --- | --- |
| Budget with 50/75/90/100% alerts | free |
| Enable APIs: Compute, Cloud SQL Admin, Artifact Registry, Secret Manager, Cloud Build, IAP | free |
| Artifact Registry Docker repo `callie` in `us-central1`, cleanup policy keeps 3 | under $0.01 |
| Cloud SQL `callie-db` (PostgreSQL 18, Enterprise, `db-f1-micro`, 10 GB SSD, backups on, deletion protection, public IP, no authorized networks) | $0.32 |
| Database `callie` and user `callie` | free |
| Secrets: Django secret key, database password, email key and AI key (values added by a human later) | $0.01 |
| Service account `callie-app` (Secret Manager accessor, Cloud SQL client, Artifact Registry reader, log and metric writer) | free |
| Global static IPv4 `callie-ip` | free once batch 2 attaches it; $0.24 a day until then |
| First image build on Cloud Build | free tier |

### Batch 2: #49 load balancer, servers, HTTPS (about $1.72 a day)

Create the certificate and the HTTPS chain (backend service, URL map, HTTPS proxy, port 443
rule) before the VMs: the certificate starts provisioning only once it is attached.

Boot notes for #49:

- VMs read secrets with a metadata-server token and the Secret Manager REST API (no gcloud on
  Container-Optimized OS).
- cloud-init runs `docker-credential-gcr configure-docker --registries=us-central1-docker.pkg.dev`
  with a writable `HOME` (the root filesystem is read-only).
- Cap database connections per VM: Gunicorn workers plus worker concurrency plus the proxy must
  stay well under the `db-f1-micro` connection limit across both VMs.
- Check per-server behavior over IAP SSH, since port 80 is open only to the load balancer.

| Resource | Cost per day |
| --- | --- |
| Firewall: port 80 from 130.211.0.0/22 and 35.191.0.0/16; SSH from IAP 35.235.240.0/20 | free |
| Cloud Router and Cloud NAT `callie-nat`; Private Google Access on the subnet | $0.23 |
| Instance template (`e2-small`, Container-Optimized OS, no external IP, `callie-app` account with `--scopes=cloud-platform`, metadata `google-logging-enabled=true`, cloud-init) | in the group line |
| Health check: HTTP `/healthz/` on port 80 | free |
| Regional instance group `callie-mig`, 2 VMs, autohealing | $0.87 |
| Google-managed certificate for the domain | free |
| Backend service (120 s timeout), URL map, HTTPS proxy, HTTPS forwarding rule on `callie-ip` | $0.62 |
| HTTP redirect URL map, HTTP proxy, port 80 forwarding rule | in the line above (first 5 rules share $0.025 an hour) |

## Sources

- [Compute Engine VM pricing](https://cloud.google.com/products/compute/pricing/general-purpose)
- [Disk pricing](https://cloud.google.com/compute/disks-image-pricing)
- [Network pricing: load balancing, IPs, Cloud NAT](https://cloud.google.com/vpc/network-pricing)
- [Cloud SQL pricing](https://cloud.google.com/sql/pricing)
- [Cloud SQL editions](https://docs.cloud.google.com/sql/docs/postgres/editions-intro)
- [Artifact Registry pricing](https://cloud.google.com/artifact-registry/pricing)
- [Secret Manager pricing](https://cloud.google.com/secret-manager/pricing)
- [Cloud Build pricing](https://cloud.google.com/build/pricing)
- [Cloud Run pricing](https://cloud.google.com/run/pricing)
- [Container startup agent deprecation](https://docs.cloud.google.com/compute/docs/deprecations/container-startup-agent-on-compute)
- [Google-managed certificates](https://cloud.google.com/load-balancing/docs/ssl-certificates/google-managed-certs)
- [Resend pricing](https://resend.com/pricing) and [SMTP settings](https://resend.com/docs/send-with-smtp)
- [Porkbun domain pricing](https://porkbun.com/products/domains)
