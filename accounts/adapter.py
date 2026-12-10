from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        # Accounts are made only at /join/, which also creates the household.
        raise ImmediateHttpResponse(redirect("account_signup"))

    def is_safe_url(self, url):
        # Only local paths like /planner/. Absolute URLs, even to our own host, are refused.
        return bool(url) and url_has_allowed_host_and_scheme(url, allowed_hosts=None)
