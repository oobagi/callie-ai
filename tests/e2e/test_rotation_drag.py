"""Browser test for dragging a Rotation row (#45): a move the server can't save puts the row back
and says so. Uses the Callie panel tests' signed-in page."""

import pytest

from planning.models import PlanTemplate
from rotation.models import Rotation, RotationEntry
from tests.e2e.test_callie_panel import empty_queue, home, page, pytestmark, sync_api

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
