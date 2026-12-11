"""Scenario 3, Generate: a 7-day plan with snacks; progress shows; the preview has shared
components, servings, prep, and groceries; nothing breaks the allergy or needs missing equipment;
save it (docs/library.md#generate-and-preview)."""

import re

import pytest
from playwright.sync_api import expect

from .flows import GENERATION_TIMEOUT, Household, Person, create_account, plan_id

HOME = Household(
    people=[Person("Alex"), Person("Ava", "0.75")],
    snacks=1,
    allergens=["Peanuts"],
    equipment=["Oven", "Stovetop", "Large pot with lid", "Sheet pan"],
)


@pytest.mark.costly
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

    # Preview: a draft with Meals, Prep, and Groceries (templates/generate/preview.html).
    expect(page.get_by_role("heading", name="Making your plan...")).to_have_count(
        0, timeout=GENERATION_TIMEOUT
    )
    expect(page.get_by_text("Draft").first).to_be_visible()
    main = page.get_by_role("main")
    grid = main.get_by_role("region", name="Meals")
    expect(grid.get_by_text(re.compile(r"Snack", re.I)).first).to_be_visible()
    # Shared components sit on the cook day card: "Shared: <batch> for <meal> and <meal>." Read
    # now; locally, checked against the saved plan's batches below.
    shows_shared = grid.get_by_text(re.compile(r"^Shared: .+ for .+")).count() > 0
    # The spec lists servings in the preview; read it now, assert it last so the rest still runs.
    shows_servings = main.get_by_text(re.compile(r"\d+(\.\d+)?[¼½¾]? servings?")).count() > 0
    main.locator("label").filter(has_text=re.compile(r"^\s*Prep\s*$")).click()
    prep = main.get_by_role("region", name="Prep")
    expect(prep.get_by_role("heading", name=re.compile(r"^Day \d+$")).first).to_be_visible()
    expect(prep.get_by_role("listitem").first).to_be_visible()
    main.locator("label").filter(has_text=re.compile(r"^\s*Groceries\s*$")).click()
    groceries = main.get_by_role("region", name="Groceries")
    expect(groceries.get_by_text(re.compile(r"\d")).first).to_be_visible()
    expect(main.get_by_text(re.compile(r"peanut", re.I))).to_have_count(0)

    page.get_by_role("button", name="Save", exact=True).first.click()
    expect(page).to_have_url(re.compile(r"/plans/\d+/$"))
    saved = plan_id(page.url)
    page.goto("/planner/saved/")
    expect(page.locator(f"a[href='/plans/{saved}/']").first).to_be_visible()

    if not site.hosted:
        _check_rules(saved)
        # The test model doesn't always share a batch; when it does, the preview must say so.
        # tests/ai/test_generate_pages.py checks the "Shared:" line with a shared batch every time.
        assert shows_shared == _has_shared(saved), "Shared components on the preview don't match"
    assert shows_servings, "the draft preview shows no servings (issue #175)"


def _has_shared(pk):
    """Whether the plan has a component batch used by two or more meals (ai/drafts.py)."""
    from ai.drafts import PlanView, _shared, compute_batches
    from planning.models import PlanTemplate

    batches, _ = compute_batches(PlanView.from_template(PlanTemplate.objects.get(pk=pk)))
    return bool(_shared(batches))


def _check_rules(pk):
    """Locally, check the saved plan the way the app does: allergens by their tags, equipment
    against what the household owns (planning/services/warnings.py)."""
    from planning.models import PlanTemplate
    from planning.services.warnings import DIET, EQUIPMENT, plan_warnings

    template = PlanTemplate.objects.get(pk=pk)
    broken = [w for w in plan_warnings(template) if w.kind in (DIET, EQUIPMENT)]
    assert not broken, [w.message for w in broken]
    assert template.meals.filter(slot="snack").exists()
