# Callie AI

Callie AI is a meal-prep planner for households, built with Django by Jaden Watson and Anwaar Khan for our CSCI 565 final project.

**Start here: [Team plan](docs/plan.md).** Our checklist, the order agents build in, deadlines,
and cloud setup.

Stack: Python 3.14, Django 6.1, Bootstrap 5, PostgreSQL, PydanticAI.

## Getting started

```sh
cp .env.example .env
make setup                 # create .venv and install pinned packages
source .venv/bin/activate
make check                 # confirm the environment works
make db                    # start local PostgreSQL in Docker
```

## Documentation

Full index with descriptions: [docs/index.md](docs/index.md).

| Area | Pages |
| --- | --- |
| Overview | [Product](docs/product.md), [Decisions](docs/decisions.md), [Assignment](docs/assignment.md) |
| Experience | [Screens](docs/experience.md), [Onboarding](docs/onboarding.md), [Accounts](docs/accounts.md), [Design system](docs/design.md) |
| Features | [Library](docs/library.md), [Schedules](docs/schedules.md), [Shopping](docs/shopping.md), [Prep](docs/prep.md), [Recipes](docs/recipes.md) |
| Technical | [Data model](docs/data.md), [AI](docs/ai.md), [Architecture](docs/architecture.md) |
| Delivery | [Team plan](docs/plan.md), [Acceptance](docs/acceptance.md), [Workflow](docs/workflow.md) |

## How it works

```mermaid
flowchart TB
    subgraph plan["1 · Plan"]
        direction LR
        A[Household setup] --> B[Create account] --> C[Generate plan] --> D([Preview])
        D -- edit or ask Callie --> D
    end
    subgraph keep["2 · Save & schedule"]
        direction LR
        E[(Library)] --> F[Calendar]
        E --> G[Weekly schedule] --> F
    end
    subgraph cook["3 · Cook"]
        direction LR
        H[Shopping list] --> I[Prep walkthrough] --> J[Portioned meals]
    end
    plan -- save --> keep
    keep --> cook
```

## Architecture

```mermaid
flowchart LR
    U[Browser] -->|HTTPS| LB[Load balancer]
    subgraph GCP
        LB --> APP["App servers ×2+<br/>nginx → Gunicorn → Django"]
        APP --> DB[("PostgreSQL<br/>Cloud SQL")]
        W["procrastinate worker<br/>AI jobs · daily schedule task"] --> DB
    end
    W --> AI[AI provider]
    AG["Your own agent<br/>ChatGPT, Claude"] -->|MCP| LB
```

All servers and the worker share one database, which also holds sessions and the job queue.
Long AI calls run in the worker, never inside a web request.

Callie is an agent: it changes plans, shopping, schedules, and settings by calling the same
Python tools the screens use, and every plan change can be undone. The same tools are open to a
user's own agent over MCP. Details in [AI](docs/ai.md).

## Generating a plan

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Web as Django
    participant DB as PostgreSQL
    participant Worker
    participant AI as AI model

    User->>Web: Request plan
    Web->>DB: Queue job
    Web-->>User: Progress page
    Worker->>DB: Claim job, shortlist recipes
    Worker->>AI: Draft plan from shortlist
    AI-->>Worker: Meals, shared components
    Worker->>Worker: Math + validation in Python
    Worker->>DB: Store draft
    User->>Web: Preview, then Save
    Web->>DB: Save plan to library
```

The model picks and drafts recipes. Python does all the math and has the final say.

## Data model

```mermaid
flowchart LR
    R["Recipes<br/>rice, teriyaki chicken"]
    SP["Saved plan<br/>Weeknight bowls"]
    SC["Schedule<br/>every other Monday"]
    MP["Dated plan<br/>Weeknight bowls, Nov 3-7"]
    B["Cooking batches<br/>1 pot of rice"]
    M["Meals<br/>Mon lunch, Tue dinner, ..."]
    S["Shopping list"]

    R -- used in --> SP
    SP -- placed on dates --> MP
    SC -. places weekly .-> MP
    MP --> M
    MP --> B
    B -- feeds --> M
    MP --> S
```

A saved plan is reusable and has no dates. Each time it goes on the calendar it becomes its own
dated plan with its own batches, shopping list, and prep progress. A single recipe can be placed
the same way as a 1-day plan. Full model in [Data model](docs/data.md).
