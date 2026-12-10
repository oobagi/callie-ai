"""Scenario 4, Math: one rice batch feeds two meals and raw rice is counted once; servings follow
eaters and portion sizes; US units change display only (docs/data.md).

Locally the plan is the `sample_plan` fixture (docs/data.md#components): a Sunday rice batch feeds
the chicken bowl (Jo, Max, Lily: 1 + 1½ + ½ = 3 servings) and the tofu bowl (Jo and Max: 2½)."""

import re
from decimal import Decimal

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import (
    RICE_BOX,
    RICE_LINE,
    next_sunday,
    open_prep,
    open_shopping,
    place_plan,
    plan_account,
)


def rice_step(steps):
    """The rice batch's first prep step: the row that says how many meals it feeds."""
    box = steps.get_by_role("checkbox", name=re.compile(r"^(?!.*vinegar).*rice \(", re.I))
    return box.first.locator("xpath=ancestor::li[1]")


def expected_raw_rice(day):
    """Locally: the raw rice one cook day needs, worked out from its batches (not the list)."""
    from catalog.models import Ingredient
    from planning.models import CookingBatch

    raw = Ingredient.objects.get(slug="sample-white-rice")
    total = Decimal(0)
    for batch in CookingBatch.objects.filter(cook_date=day):
        version = batch.recipe_version
        for line in version.ingredients.filter(ingredient=raw):
            total += line.amount * batch.amount / version.yield_amount
    return total


@pytest.mark.costly
def test_shared_rice_counted_once_and_servings(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)

    # Prep: the rice batch is cooked once and feeds two meals.
    steps = open_prep(page, sunday)
    expect(rice_step(steps)).to_contain_text(re.compile(r"Feeds [2-9] meals"))
    if not site.hosted:
        expect(
            steps.get_by_role("checkbox", name="Sesame tofu rice bowl (2.5 servings)")
        ).to_be_visible()
        expect(
            steps.get_by_role("checkbox", name="Chicken and vegetable rice bowl (3 servings)")
        ).to_be_visible()

    # Shopping: one raw rice line, and its amount is what the one batch needs.
    open_shopping(page, sunday)
    expect(page.get_by_role("checkbox", name=RICE_BOX)).to_have_count(1)
    line = page.get_by_role("link", name=RICE_LINE)
    if not site.hosted:
        from planning.models import CookingBatch

        rice = CookingBatch.objects.get(
            cook_date=sunday, recipe_version__recipe__slug="sample-steamed-rice"
        )
        assert rice.allocations.exclude(consumer_batch=None).count() == 2
        need = expected_raw_rice(sunday)
        assert need == Decimal(330)
        expect(line).to_have_attribute("aria-label", re.compile(rf", {need.normalize():f} g$"))


@pytest.mark.costly
@waits_on("PR #130")
def test_us_units_change_display_only(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)
    open_shopping(page, sunday)
    expect(page.get_by_role("link", name=RICE_LINE)).to_have_attribute(
        "aria-label", re.compile(r"\d g$")
    )
    stored = None
    if not site.hosted:
        from planning.models import CookingBatch, ShoppingItem

        stored = (
            list(ShoppingItem.objects.order_by("pk").values_list("pk", "amount")),
            list(CookingBatch.objects.order_by("pk").values_list("pk", "amount")),
        )

    page.goto("/settings/household/")
    page.locator("label").filter(has_text="US (cups, oz, lb)").click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/settings/$"))

    open_shopping(page, sunday)
    expect(page.get_by_role("link", name=RICE_LINE)).to_have_attribute(
        "aria-label", re.compile(r"\d (oz|lb|cups?)$")
    )
    if stored is not None:
        from planning.models import CookingBatch, ShoppingItem

        assert stored == (
            list(ShoppingItem.objects.order_by("pk").values_list("pk", "amount")),
            list(CookingBatch.objects.order_by("pk").values_list("pk", "amount")),
        )
