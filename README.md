# Callie AI

**A meal-prep planner that plans your week around what you can cook together.**

Tell Callie who's eating, what they like, and how much time you have. It builds a plan for 1 to 7
days, a shopping list, and a step-by-step cook day where one pot of rice or one tray of roasted
vegetables feeds several meals. Callie is also an assistant you can ask to change things:
"swap Thursday's dinner", "no cooking on Saturday", "make it vegetarian".

> **Status:** in active development. Callie AI is our final project for CSCI 565 (Server-Side App
> Development) at CSU Chico, due December 2026. The screens below are the finished designs that
> the app is being built from.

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
    U[Browser] -->|HTTPS| LB[Load balancer]
    subgraph GCP
        LB --> APP["App servers<br/>nginx → Gunicorn → Django"]
        APP --> DB[("PostgreSQL<br/>Cloud SQL")]
        W["Background worker<br/>AI jobs, scheduled plans"] --> DB
    end
    W --> AI[AI model]
    AG["Your own agent<br/>ChatGPT, Claude"] -->|MCP| LB
```

Long AI calls run in a background worker, never inside a web request. The servers and the
worker share one database, which also holds sessions and the job queue.

## Run it locally

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```sh
cp .env.example .env
make setup                 # create .venv and install pinned packages
source .venv/bin/activate
make check                 # confirm the environment works
make db                    # start local PostgreSQL in Docker
```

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
