"""Scenario 1, Accounts: About; join, log out, log in, reset the password by email; saved work
stays (docs/accounts.md#account-flows)."""

import re

import pytest
from playwright.sync_api import expect

from .conftest import new_email
from .flows import create_account, log_in, log_out


def test_about_join_logout_login(site):
    page = site.new_page()
    page.goto("/about/")
    expect(page.get_by_role("heading", name="About Callie")).to_be_visible()
    page.get_by_role("main").get_by_role("link", name="Get started").click()
    expect(page).to_have_url(re.compile(r"/onboarding/"))

    account = create_account(page)
    page.goto("/planner/")
    expect(page.get_by_role("heading", name="Planner")).to_be_visible()

    log_out(page)
    page.goto("/planner/")
    expect(page).to_have_url(re.compile(r"/login/"))

    log_in(page, account)
    expect(page.get_by_role("heading", name="Planner")).to_be_visible()


def test_reset_gives_the_same_answer_for_unknown_emails(site):
    """Safe on the live site: no account, so no email goes out."""
    page = site.new_page()
    page.goto("/login/")
    page.get_by_role("link", name="Forgot password?").click()
    page.get_by_label("Email").fill(new_email())
    page.get_by_role("button", name="Send reset link").click()
    expect(page.get_by_role("heading", name="Check your email")).to_be_visible()


@pytest.mark.local_only
def test_reset_by_email_keeps_saved_work(site):
    """Hosted, the email step is manual with the team test inbox (docs/acceptance.md)."""
    from django.core import mail

    page = site.new_page()
    account = create_account(page)
    log_out(page)

    page.goto("/accounts/password/reset/")
    page.get_by_label("Email").fill(account.email)
    page.get_by_role("button", name="Send reset link").click()
    expect(page.get_by_role("heading", name="Check your email")).to_be_visible()

    assert len(mail.outbox) == 1
    link = re.search(r"https?://\S+/accounts/password/reset/key/\S+", mail.outbox[0].body)
    assert link, mail.outbox[0].body
    # Reset links say https (ACCOUNT_DEFAULT_HTTP_PROTOCOL); the live server is plain http.
    path = re.sub(r"^https?://[^/]+", "", link.group(0))
    page.goto(path)
    expect(page.get_by_role("heading", name="Set new password")).to_be_visible()
    page.get_by_label("New password", exact=True).fill("accept-New-Plates-43")
    confirm = page.get_by_label("Confirm new password")
    if confirm.count():
        confirm.fill("accept-New-Plates-43")
    page.get_by_role("button", name="Save password").click()
    expect(page).to_have_url(re.compile(r"/login/"))

    log_in(page, account, password="accept-New-Plates-43")
    expect(page.get_by_role("heading", name="Planner")).to_be_visible()

    # Single use: the same link again says it expired.
    page.goto(path)
    expect(page.get_by_role("heading", name="Reset link expired")).to_be_visible()
