# Handoff

Where the build stands for the Dec 11 submission. Jaden and Anwaar own the demo and Canvas
submission.

| Item | Value |
| --- | --- |
| Live site | <https://callie-web-704484046063.us-central1.run.app> |
| Repo | <https://github.com/oobagi/callie-ai> (public) |
| Deployed | Live: 844caa9, Dec 11 (`/server_info/` shows the `git_sha`). Evening fixes from Jaden and Anwaar's testing shipped after the acceptance run: #240, #243, #244, #245, #247, #248, #249, #251 |
| Rollback target | 66fb4a6, the build live before #251; b48690b is the last build with the full 12-scenario run ([Rollback](deploy.md#rollback)) |
| Acceptance | [Hosted results](acceptance-hosted.md): all 12 scenarios pass on the live site, Dec 11 (app code b48690b). Each later deploy (ea95561, 433a1e6, 6f5c101, 66fb4a6, 844caa9) passed CI, a fresh review, and the free hosted smoke tests (8 passed, costly ones skipped) |
| Codespaces | Partial. Dec 10: a fresh Codespace on main booted, ran `make setup` and `make db` on first start, then `make check`, migrations, `load_seed` (48 recipes), and `pytest tests/test_server.py` (9 passed). Dec 11: the full `pytest` in a fresh Codespace passed 1770 tests, then stopped at the first browser test because Chromium's system libraries were missing; #246 installs them on first boot. A full run after #246 was not finished. CI runs the full suite on every PR (records: [Dec 10](https://github.com/oobagi/callie-ai/issues/51#issuecomment-7621593404), [Dec 11](https://github.com/oobagi/callie-ai/pull/246)). |
| Instructor access | `bherringcsuchico` has write access, checked Dec 11 |

## What runs on Google Cloud

Project `csci565-jwatson2-f26`, region `us-central1`, gcloud config `csci565`. Details and
costs: [Deploy](deploy.md).

| Piece | What |
| --- | --- |
| Web | Cloud Run `callie-web`, min and max 2 instances, nginx and Gunicorn in one image, HTTPS on the `run.app` address |
| Database | Cloud SQL `callie-db`, PostgreSQL 18, daily backups, deletion protection |
| Worker | VM `callie-worker` (`e2-micro`), runs AI jobs and the daily rotation task |
| Image | Artifact Registry `callie`, tagged with the git SHA |
| Secrets | Secret Manager; none in the repo, image, or logs |
| Email | Password reset from `no-reply@callie.jadenwatson.me` through Resend |
| AI | Anthropic, capped at $10 total. New accounts get the free trial (1 plan, 15 Callie messages). Demo accounts get weekly limits ([Demo AI access](deploy.md#demo-ai-access)). |

## Known gaps

- **Worker disk, Dec 11.** Old images filled the worker VM's disk during the demo, so no plans
  ran until the images were pruned by hand. #249 makes the worker prune them on every start;
  live since 66fb4a6 (disk at 11% after the reboot).
- **Not the handout's Full Deployment.** Standard has no load balancer, managed instance
  group, or own domain. Jaden chose it on Dec 9 ([Decisions](decisions.md#cloud)) and tells
  the instructor.
- **Lean hosted run.** One costly test per scenario ran live; the rest pass locally
  ([Hosted acceptance](acceptance-hosted.md#known-gaps)).
- **Design drift.** A few screens differ from the Penpot file (Rotation, Shopping, and
  Nutrition alignment; the Recipes count line). Tracked on the
  ["Waiting on you" issue](https://github.com/oobagi/callie-ai/issues/90).
- **Open follow-ups:** [issues labeled P2 and P3](https://github.com/oobagi/callie-ai/issues).
  None block the demo.

## Keep it up

The site stays up through final grades, and no later than Sat Dec 26. Teardown only with
Jaden's yes ([Teardown](deploy.md#teardown)). Budget alerts: [Spending controls](deploy.md#spending-controls).
