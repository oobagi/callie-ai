# Callie AI

**A meal-prep planner that plans your week around what you can cook together.**

Tell Callie who's eating, what they like, and how much time you have. It builds a plan for 1 to 7
days, a shopping list, and a step-by-step cook day where one pot of rice or one tray of roasted
vegetables feeds several meals. Callie is also an assistant you can ask to change things:
"swap Thursday's dinner", "no cooking on Saturday", "make it vegetarian".

> **Status:** live at <https://callie-web-704484046063.us-central1.run.app>. Callie AI is our
> final project for CSCI 565 (Server-Side App Development) at CSU Chico, due December 11, 2026.
> Where the build stands: [Handoff](docs/handoff.md).

<p align="center">
  <img src="docs/images/planner-desktop.png" alt="Callie AI weekly planner on desktop" width="72%">
  &nbsp;
  <img src="docs/images/planner-mobile.png" alt="Callie AI planner on a phone" width="22%">
</p>

## What it does

- **Household setup.** Eaters, allergies, diets, dislikes, cuisines, cooking time, and equipment.
- **Plan generation.** An AI drafts meals from a reviewed recipe library. Python does the
  portion math, nutrition, and safety checks, and has the final say.
- **Batch cooking.** Shared components (rice, sauces, proteins) are cooked once and portioned
  into several meals, with a guided prep walkthrough and fridge or freezer guidance.
- **Shopping list.** One categorized, editable list per week.
- **Library and schedules.** Save plans you like and repeat them on a weekly schedule.
- **Nutrition.** Per-person calories and macros from USDA ingredient data.
- **Ask Callie.** An assistant on every page that edits plans, shopping, and settings, with
  Undo and change history. The same tools are open to your own ChatGPT or Claude over MCP.

## How it's built

Python 3.14, Django 6.1, PostgreSQL, Bootstrap 5 with htmx, and PydanticAI, deployed on Google
Cloud.

```mermaid
flowchart LR
    U[Browser] -->|HTTPS| RUN
    subgraph GCP
        RUN["Cloud Run, 2 instances<br/>nginx → Gunicorn → Django"]
        RUN --> DB[("PostgreSQL<br/>Cloud SQL")]
        W["Worker VM<br/>AI jobs, scheduled plans"] --> DB
    end
    W --> AI[AI model]
    AG["Your own agent<br/>ChatGPT, Claude"] -->|MCP| RUN
```

Long AI calls run in a background worker, never inside a web request. The servers and the
worker share one database, which also holds sessions and the job queue.

## Live site

<https://callie-web-704484046063.us-central1.run.app> runs on Google Cloud: Cloud Run for the
web app, Cloud SQL for PostgreSQL, and a small VM for the worker. How to deploy, check, roll
back, rotate secrets, and tear it down is in [Deploy](docs/deploy.md). Results on the live site:
[Hosted acceptance](docs/acceptance-hosted.md).

`/server_info/` shows server and Django facts from an allowlist: instance, git SHA, server
location, Django and Python versions, and security settings. The handout's example dumps the
whole settings object; ours leaves out keys, passwords, database credentials, and session data,
since the repo and the site are public ([why](docs/deploy.md#server-info)).

## Run it locally

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```sh
git clone https://github.com/oobagi/callie-ai.git && cd callie-ai
cp .env.example .env       # local settings; AI_MODEL=test needs no AI key
make setup                 # create .venv and install pinned packages
make db                    # start local PostgreSQL in Docker
make check                 # confirm the environment works
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createcachetable
.venv/bin/python manage.py load_seed    # recipes and ingredients
make test                  # pytest
make run                   # http://localhost:8000
make worker                # second terminal: runs plan generation and other jobs
```

Open <http://localhost:8000/join/> to set up a household and sign up, or run
`.venv/bin/python manage.py createsuperuser` for an admin login at `/admin/`. Reset emails print
in the `make run` terminal.

## Run it in Codespaces

Open the repo on GitHub, then **Code**, **Codespaces**, **Create codespace on main**. The first
boot installs uv, copies `.env.example` to `.env`, runs `make setup`, and installs the system
libraries headless Chromium needs for the browser tests. Every start runs
`make db`. No secrets are needed.

Codespaces serves port 8000 at an `https://<codespace>-8000.app.github.dev` address. The dev
container already allows that address and its form posts, so `.env` needs no edits.

In the terminal, run the same commands as locally from `make check` on. When `make run`
starts, Codespaces opens the forwarded port 8000 in the browser; the **Ports** tab has the link
too.

## Documentation

The full spec lives in [`docs/`](docs/index.md):

- **Product:** [overview](docs/product.md), [screens](docs/experience.md),
  [onboarding](docs/onboarding.md), [design system](docs/design.md)
- **Features:** [recipes](docs/recipes.md), [library](docs/library.md),
  [schedules](docs/schedules.md), [shopping](docs/shopping.md), [prep](docs/prep.md),
  [nutrition](docs/nutrition.md)
- **Technical:** [data model](docs/data.md), [AI and MCP](docs/ai.md),
  [architecture](docs/architecture.md)
- **Process:** [team plan](docs/plan.md), [build pipeline](docs/pipeline.md),
  [decisions](docs/decisions.md)

Designs are in [Penpot](https://design.penpot.app/#/workspace?team-id=5b5434ad-cdfe-80c3-8009-0dee48e7c116&file-id=7d5e2cb5-c062-80eb-8009-0f50126c0091); see [`design/README.md`](design/README.md).

## Team

Built by Jaden Watson and Anwaar Khan, with AI coding agents doing most of the implementation
under our review. How that works is in the [build pipeline](docs/pipeline.md).
