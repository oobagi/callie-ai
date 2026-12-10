"""Acceptance runner: the 12 scenarios in docs/acceptance.md, driven in a real browser.

Skipped unless asked for, so normal `pytest` and CI never run them:

    pytest tests/acceptance --base-url=https://callie-web-704484046063.us-central1.run.app
    ACCEPTANCE=1 pytest tests/acceptance            # local: Django's live server, AI_MODEL=test

`ACCEPTANCE_BASE_URL` works in place of `--base-url`. Against a base URL the tests only use the
browser; locally they also play the worker (AI runs and the daily rotation task) in-process.
Every test makes its own throwaway accounts (`callie+accept-<timestamp>-<n>@example.com`).
"""

import itertools
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ACCEPTANCE_DIR = Path(__file__).parent


def pytest_addoption(parser):
    group = parser.getgroup("acceptance")
    group.addoption(
        "--base-url",
        default=os.environ.get("ACCEPTANCE_BASE_URL", ""),
        help="Run tests/acceptance against this site instead of a local live server.",
    )
    group.addoption(
        "--acceptance",
        action="store_true",
        default=os.environ.get("ACCEPTANCE", "") not in ("", "0"),
        help="Run tests/acceptance against a local live server.",
    )
    group.addoption(
        "--headed",
        action="store_true",
        default=False,
        help="Show the browser while the acceptance tests run.",
    )


def waits_on(*what: str):
    """xfail (not strict) until the named PRs (or issues, where no PR exists yet) are on main, so
    a test turns green as they merge. `ACCEPTANCE_STRICT=1` drops the mark, for the final hosted
    run. Pass "PR #163" or "issue #45"."""
    if os.environ.get("ACCEPTANCE_STRICT", "") not in ("", "0"):
        return lambda test: test
    return pytest.mark.xfail(strict=False, reason="waits on " + ", ".join(what))


def pytest_configure(config):
    config.addinivalue_line("markers", "hosted_only: needs the deployed site")
    config.addinivalue_line("markers", "local_only: needs the in-process worker or mail outbox")
    config.addinivalue_line(
        "markers",
        "costly: starts a real generation or Callie turn on the live site; hosted only with "
        "ACCEPTANCE_COSTLY=1",
    )


def _base_url(config) -> str:
    return (config.getoption("--base-url", default="") or "").rstrip("/")


def _wanted(config) -> bool:
    return bool(_base_url(config) or config.getoption("--acceptance", default=False))


def pytest_collection_modifyitems(config, items):
    ours = [item for item in items if ACCEPTANCE_DIR in Path(item.fspath).parents]
    if not _wanted(config):
        skip = pytest.mark.skip(reason="acceptance: pass --base-url or set ACCEPTANCE=1")
        for item in ours:
            item.add_marker(skip)
        return
    hosted = bool(_base_url(config))
    costly_ok = os.environ.get("ACCEPTANCE_COSTLY", "") not in ("", "0")
    for item in ours:
        if not hosted:
            # pytest-django sets up the test database only for items that ask for it up front.
            item.add_marker(pytest.mark.django_db(transaction=True))
        if hosted and item.get_closest_marker("local_only"):
            item.add_marker(pytest.mark.skip(reason="local only; see the Hosted run notes"))
        if hosted and item.get_closest_marker("costly") and not costly_ok:
            item.add_marker(pytest.mark.skip(reason="spends real AI; set ACCEPTANCE_COSTLY=1"))
        if not hosted and item.get_closest_marker("hosted_only"):
            item.add_marker(pytest.mark.skip(reason="needs the deployed site"))


def pytest_terminal_summary(terminalreporter, config):
    skipped = sum(
        "ACCEPTANCE_COSTLY" in str(getattr(report, "longrepr", ""))
        for report in terminalreporter.stats.get("skipped", [])
    )
    if skipped:
        terminalreporter.write_line(
            f"acceptance: skipped {skipped} costly tests (real AI on the live site). "
            "Set ACCEPTANCE_COSTLY=1 to run them.",
            yellow=True,
        )


# --- The site under test ------------------------------------------------------------------------

_counter = itertools.count(1)
STAMP = time.strftime("%Y%m%d%H%M%S")
PASSWORD = "accept-Plates-42"


def new_email() -> str:
    """A throwaway address on a reserved domain (RFC 2606). Never a real inbox."""
    return f"callie+accept-{STAMP}-{os.getpid()}-{next(_counter)}@example.com"


@dataclass
class Site:
    url: str
    hosted: bool
    worker: LocalWorker | None = None
    browser: object = None
    contexts: list = field(default_factory=list)

    def new_page(self, width=1440, height=900):
        """A fresh browser (its own cookies), as a separate person or device would have."""
        context = self.browser.new_context(
            base_url=self.url, viewport={"width": width, "height": height}
        )
        context.set_default_timeout(15_000)
        self.contexts.append(context)
        return context.new_page()

    def run_worker(self):
        """Locally, run queued AI jobs now. Hosted, the worker VM does it on its own."""
        if self.worker:
            self.worker.drain()

    def run_daily_rotation(self) -> int:
        """Run the rotation placement task once; returns how many weeks it handled."""
        if self.hosted:
            pytest.skip("hosted: run the task with scripts/prod-manage.sh (see docs/acceptance.md)")
        from rotation.services.placement import place_rotation_weeks

        return len(place_rotation_weeks())


class LocalWorker:
    """Plays the procrastinate worker for the live server: runs each queued AI run in a thread
    (Playwright's event loop owns the test thread), then marks its job done."""

    def drain(self, rounds=5):
        from django.db import connection
        from procrastinate.contrib.django.models import ProcrastinateJob

        from ai.models import GenerationRun, RunState
        from ai.work import execute_run

        def run(pk):
            try:
                execute_run(pk)
            finally:
                connection.close()

        for _ in range(rounds):
            queued = list(GenerationRun.objects.filter(state=RunState.QUEUED))
            if not queued:
                return
            for item in queued:
                thread = threading.Thread(target=run, args=(item.pk,))
                thread.start()
                thread.join()
                ProcrastinateJob.objects.filter(pk=item.job_id).update(status="succeeded")


@pytest.fixture(scope="session")
def playwright_browser(pytestconfig):
    sync_api = pytest.importorskip("playwright.sync_api")
    # Playwright's sync API runs an event loop in this thread; the ORM calls stay sync.
    os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not pytestconfig.getoption("--headed"))
        yield browser
        browser.close()


@pytest.fixture
def site(request, playwright_browser):
    url = _base_url(request.config)
    if url:
        current = Site(url=url, hosted=True, browser=playwright_browser)
    else:
        request.getfixturevalue("transactional_db")
        from django.core.management import call_command

        call_command("load_seed", verbosity=0)
        live = request.getfixturevalue("live_server")
        current = Site(url=live.url, hosted=False, worker=LocalWorker(), browser=playwright_browser)
    yield current
    for context in current.contexts:
        context.close()
    if not current.hosted:
        from procrastinate.contrib.django.models import ProcrastinateJob

        # Transactional tests don't flush procrastinate's unmanaged tables.
        ProcrastinateJob.objects.all().delete()
