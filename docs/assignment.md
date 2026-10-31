# Assignment

CSCI 565: Server-Side App Development, Brian Herring. Jaden Watson, individual project.
Proposal (AI batch meal-prep web app) submitted October 27, 2026 and approved:
[PDF](../submission/Jaden%20Watson%20-%20Final%20Project%20Proposal.pdf).

## Requirement map

| Instructor requirement | How it's met |
| --- | --- |
| Original domain-specific service | AI batch meal prep with reusable components, weekly schedules, and a prep walkthrough. |
| HTML/CSS/JavaScript, Bootstrap, Python/Django | Responsive Django app; django-bootstrap5 navigation and forms. |
| GitHub Classroom and Codespaces | Self-created private GitHub repository with Codespaces config and instructor access ([Repository](#repository)). |
| Join/Login/Logout/About | Django accounts and required pages ([Accounts](accounts.md)). |
| Three domain models besides User | Household, Ingredient, Recipe, MealPlan, CookingBatch, and others ([Data](data.md)). |
| At least two models reference defined domain models | RecipeIngredient references RecipeVersion and Ingredient; RecipeComponent joins recipe versions; CookingBatch references the dated MealPlan and RecipeVersion; allocations reference meals and batches. |
| Docker with nginx/Gunicorn, Google registry | [Architecture](architecture.md#deployment). |
| Full Deployment | Load balancer, managed group of 2+ app servers, GCP PostgreSQL, domain + HTTPS, `/server_info/` ([Architecture](architecture.md#deployment)). |
| AI coding disclosure and scope | Included in the proposal PDF. |

## Repository

There's no Classroom repo for the final project. The [Oct 28 announcement](https://canvas.csuchico.edu/courses/51501/announcements)
says to create your own GitHub repository (forking the midterm repo and replacing its contents is
allowed). The [syllabus](https://canvas.csuchico.edu/courses/51501/assignments/syllabus) still
expects Codespaces and private course repos; give the instructor (`bherringcsuchico`) write access.

## Final deliverables

- Final presentation: up to 20 slots in the last two weeks of the semester; format TBD.
- Final submission: the separate Final Project Deliverables assignment on Canvas.

Before submitting, verify against the actual deliverables assignment: the self-created private
repository and Codespaces, instructor access, required pages and models, and the Google
deployment. Confirm the presentation slot and format and prepare a demo of the implemented flow
([Acceptance](acceptance.md)). Keep the required AI-code disclosure and record actual
verification results.

Sources: [source log](../context/SOURCES.md), [handout](../context/final-project-requirements.pdf).
