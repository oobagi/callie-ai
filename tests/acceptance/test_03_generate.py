"""Scenario 3, Generate: a 7-day plan with snacks; progress shows; the preview has shared
components, servings, prep, and groceries; nothing breaks the allergy or needs missing equipment;
save it (docs/library.md#generate-and-preview)."""

import re

from playwright.sync_api import expect

from .conftest import waits_on
from .flows import GENERATION_TIMEOUT, Household, Person, create_account, plan_id

HOME = Household(
    people=[Person("Alex"), Person("Ava", "0.75")],
    snacks=1,
    allergens=["Peanuts"],
    equipment=["Oven", "Stovetop", "Large pot with lid", "Sheet pan"],
)


@waits_on(163)
def test_generate_preview_and_save(site):
    page = site.new_page()
    create_account(page, HOME)
    page.goto("/generate/")
    page.get_by_role("button", name=re.compile(r"^Meals")).click()
    meals = page.get_by_role("dialog", name="Meals")
    meals.get_by_label("Snacks").check()
    meals.get_by_role("button", name="Done").click()
    page.get_by_role("button", name="Generate plan").click()

    # Progress: the run's real stages, with Cancel while it works.
    expect(page.get_by_role("heading", name="Making your plan...")).to_be_visible()
    expect(page.get_by_role("button", name="Cancel")).to_be_visible()
    site.run_worker()

    # Preview: a draft with Meals, Prep, and Groceries.
    expect(page.get_by_text("Draft").first).to_be_visible(timeout=GENERATION_TIMEOUT)
    main = page.get_by_role("main")
    expect(main.get_by_text(re.compile(r"Snack", re.I)).first).to_be_visible()
    expect(main.get_by_text(re.compile(r"\d+(\.\d+)?[¼½¾]? servings?")).first).to_be_visible()
    main.locator("label").filter(has_text=re.compile(r"^\s*Prep\s*$")).click()
    expect(main.get_by_text(re.compile(r"Feeds \d+ meals?")).first).to_be_visible()
    main.locator("label").filter(has_text=re.compile(r"^\s*Groceries\s*$")).click()
    expect(main.get_by_text(re.compile(r"\d")).first).to_be_visible()
    expect(main.get_by_text(re.compile(r"peanut", re.I))).to_have_count(0)

    page.get_by_role("button", name="Save", exact=True).first.click()
    expect(page).to_have_url(re.compile(r"/plans/\d+/$"))
    saved = plan_id(page.url)
    page.goto("/planner/saved/")
    expect(page.locator(f"a[href='/plans/{saved}/']").first).to_be_visible()

    if not site.hosted:
        _check_rules(saved)


def _check_rules(pk):
    """Locally, check the saved plan against the household's firm rules in the database."""
    from planning.models import PlanTemplate

    template = PlanTemplate.objects.get(pk=pk)
    home = template.household
    owned = set(home.equipment.values_list("slug", flat=True))
    for meal in template.meals.select_related("recipe_version"):
        version = meal.recipe_version
        needed = set(version.equipment.values_list("slug", flat=True))
        assert needed <= owned, f"{version} needs {needed - owned}"
        names = " ".join(version.ingredients.values_list("ingredient__name", flat=True)).casefold()
        assert "peanut" not in names, f"{version} has peanuts"
