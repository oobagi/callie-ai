"""Shared test setup. Households start on the free trial (docs/ai.md#limits), which would cap
every older test at one plan and three chat turns, so tests treat every household as a demo
household (the weekly limits only) unless they're marked `trial`."""

import pytest

from ai import limits


def pytest_configure(config):
    config.addinivalue_line("markers", "trial: keep the free trial on for this test")


@pytest.fixture(autouse=True)
def lift_trial(request, monkeypatch):
    if request.node.get_closest_marker("trial") is None:
        monkeypatch.setattr(limits, "on_trial", lambda household: False)
