"""Browser tests for the Rotation rows (#45): a move the server can't save puts the row back and
says so, and Callie's changes show without a reload. Uses the Callie panel tests' signed-in page."""

import re

import pytest

from planning.models import PlanTemplate
from rotation.models import Rotation, RotationEntry
from tests.e2e.test_callie_panel import changed, empty_queue, home, page, pytestmark, sync_api

__all__ = ["empty_queue", "home", "page", "pytestmark"]


@pytest.fixture
def rows(home):
    rotation = Rotation.objects.create(household=home)
    for position, name in enumerate(["Weeknight bowls", "Batch Sunday"]):
        template = PlanTemplate.objects.create(household=home, name=name, days=1)
        RotationEntry.objects.create(rotation=rotation, position=position, template=template)
    return rotation


def names(page):
    return page.locator(".rotation-rows__row .rotation-item__name").all_inner_texts()


def test_a_drag_that_cant_be_saved_puts_the_row_back(page, rows):
    expect = sync_api.expect
    page.route("**/rotation/rows/*/move/", lambda route: route.fulfill(status=500, body="Boom"))
    page.goto(page.base_url + "/rotation/")
    assert names(page) == ["Weeknight bowls", "Batch Sunday"]

    with page.expect_response("**/move/"):
        page.locator(".rotation-item__handle").nth(1).drag_to(
            page.locator(".rotation-rows__row").first
        )

    expect(page.locator(".toast-stack")).to_contain_text("Couldn't move that plan. Try again.")
    assert names(page) == ["Weeknight bowls", "Batch Sunday"]
    order = list(rows.entries.order_by("position").values_list("template__name", flat=True))
    assert order == ["Weeknight bowls", "Batch Sunday"]


def test_callie_filling_an_empty_rotation_shows_the_rows(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/rotation/")
    page.evaluate("window.notReloaded = true")
    expect(page.get_by_text("No rotation yet")).to_be_visible()
    # The skeleton starts right under the header and the message sits in its middle (#236).
    empty = page.locator(".rotation-empty").bounding_box()
    skeleton = page.locator(".state-skeleton").bounding_box()
    header = page.locator("#main > .page-header").bounding_box()
    assert 0 <= skeleton["y"] - (header["y"] + header["height"]) <= 32
    middle = skeleton["y"] + skeleton["height"] / 2
    assert abs(empty["y"] + empty["height"] / 2 - middle) <= 2

    rotation = Rotation.objects.create(household=home)
    template = PlanTemplate.objects.create(household=home, name="Weeknight bowls", days=1)
    RotationEntry.objects.create(rotation=rotation, position=0, template=template)
    changed(page, "rotation")

    expect(page.locator(".rotation-rows__row")).to_have_count(1)
    assert names(page) == ["Weeknight bowls"]
    assert page.evaluate("window.notReloaded") is True


def test_rows_callie_changed_are_tinted_and_still_drag(page, rows, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/rotation/")
    page.evaluate("window.notReloaded = true")

    template = PlanTemplate.objects.create(household=home, name="Soup week", days=1)
    RotationEntry.objects.create(rotation=rows, position=2, template=template)
    changed(page, "rotation")

    added = page.locator(".rotation-rows__row", has_text="Soup week")
    expect(added).to_have_class(re.compile(r"\bcallie-changed\b"))
    expect(page.locator("[data-rotation-rows]")).to_have_attribute("data-sortable", "1")
    assert page.evaluate("window.notReloaded") is True
