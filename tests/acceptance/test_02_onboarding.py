"""Scenario 2, Onboarding: three people with different portions, a firm allergy, a dislike,
goals, and equipment; leave midway and resume in the same browser; the account is made at the
last step (docs/onboarding.md)."""

import re
from decimal import Decimal

from playwright.sync_api import expect

from .conftest import PASSWORD, new_email
from .flows import (
    STEPS,
    Account,
    Household,
    Person,
    fill_join,
    finish_onboarding,
    start_onboarding,
)

HOME = Household(
    name="Accept three",
    people=[Person("Alex", "1"), Person("Ava", "0.75"), Person("Sam", "1.5")],
    goals=["Save time", "Reduce waste"],
    allergens=["Peanuts"],
    dislikes=["Olives"],
    equipment=["Oven", "Stovetop", "Rice cooker"],
    cook_days=["Sun", "Wed"],
)


def test_three_people_resume_midway_and_join_last(site):
    page = site.new_page()
    start_onboarding(page)
    for step in STEPS[:4]:  # household, people, goals, meals
        step(page, HOME)
    expect(page).to_have_url(re.compile(r"/onboarding/diet/"))

    # Leave: close the tab. Come back in the same browser and land on the first open step.
    context = page.context
    page.close()
    page = context.new_page()
    page.goto("/join/")
    expect(page).to_have_url(re.compile(r"/onboarding/diet/"))

    # Nothing is lost: the people step still has all three and their portions.
    page.goto("/onboarding/people/")
    expect(page.get_by_label("Person 2 name", exact=True)).to_have_value("Ava")
    expect(page.get_by_label("Person 3 name", exact=True)).to_have_value("Sam")
    expect(page.get_by_label("Portion for Sam")).to_have_value(re.compile(r"1½|1\.5"))
    page.goto("/onboarding/diet/")

    # No account yet: the planner still wants a login.
    other = context.new_page()
    other.goto("/planner/")
    expect(other).to_have_url(re.compile(r"/login/"))
    other.close()

    finish_onboarding(page, HOME, steps=STEPS[4:])
    account = Account(email=new_email(), password=PASSWORD, name="Alex")
    fill_join(page, account)
    page.goto("/planner/")
    expect(page.get_by_role("heading", name="Planner")).to_be_visible()

    if not site.hosted:
        from accounts.models import Household as HouseholdModel

        home = HouseholdModel.objects.get(owner__email=account.email)
        portions = {m.name: m.portion_size for m in home.members.all()}
        assert portions == {"Alex": Decimal(1), "Ava": Decimal("0.75"), "Sam": Decimal("1.5")}
        assert [entry["name"] for entry in home.allergens] == ["Peanuts"]
        assert home.dislikes == ["Olives"]
        assert set(home.goals) == {"save_time", "reduce_waste"}


def test_review_lists_every_answer(site):
    page = site.new_page()
    start_onboarding(page)
    for step in STEPS:
        step(page, HOME)
    review = page.get_by_role("main")
    for text in ["Alex", "Ava", "Sam", "Save time", "Peanuts", "Olives", "Rice cooker"]:
        expect(review.get_by_text(text).first).to_be_visible()
