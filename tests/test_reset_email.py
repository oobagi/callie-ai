"""Password-reset email through Resend's HTTP API, with HTTP mocked (#61)."""

import io
import json
import logging
import os
import re
import subprocess
import sys
import urllib.error
from datetime import timedelta
from unittest import mock

import pytest
from allauth.core.internal import ratelimit
from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.cache import cache, caches
from django.core.cache.backends.db import DatabaseCache
from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.db import connection
from django.test import override_settings

from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account
from config.email import RESEND_URL, ResendEmailBackend, ResendError

KEY = "re_fake_TESTKEY_never_logged_123"
EMAIL = "cook@example.com"
PASSWORD = "plum-kettle-49"
RESEND = {"default": {"BACKEND": "config.email.ResendEmailBackend", "OPTIONS": {"api_key": KEY}}}


@pytest.fixture(autouse=True)
def clear_rate_limits(db):
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def user(db):
    return create_account(OnboardingAnswers(), EMAIL, PASSWORD)


def accept(request, timeout):
    return io.BytesIO(json.dumps({"id": "email-123"}).encode())


def http_error(code, name):
    body = io.BytesIO(json.dumps({"statusCode": code, "name": name, "message": KEY}).encode())
    return urllib.error.HTTPError(RESEND_URL, code, "error", {}, body)


@pytest.fixture
def resend(caplog):
    """Sends through the Resend backend; returns the mock for urlopen."""
    caplog.set_level(logging.DEBUG)
    with (
        override_settings(MAILERS=RESEND),
        mock.patch("config.email.urllib.request.urlopen", side_effect=accept) as urlopen,
    ):
        yield urlopen


def sent(urlopen):
    """(request, JSON body) for each call to Resend."""
    return [(call.args[0], json.loads(call.args[0].data)) for call in urlopen.call_args_list]


def reset_link(text):
    return re.search(r"(https?)://[^/\s]+(/accounts/password/reset/key/\S+/)", text)


# --- Reset flow through the backend ----------------------------------------------------------


def test_reset_sends_through_resend(client, user, resend):
    response = client.post("/accounts/password/reset/", {"email": EMAIL})
    assert response.status_code == 302

    [(request, body)] = sent(resend)
    assert request.full_url == RESEND_URL
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == f"Bearer {KEY}"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("User-agent") == "callie/1.0"
    assert resend.call_args.kwargs["timeout"] == 10
    assert body["from"] == settings.DEFAULT_FROM_EMAIL
    assert body["to"] == [EMAIL]
    assert body["subject"]
    assert reset_link(body["text"])


def test_unknown_email_gets_the_same_response(client, user, resend):
    known = client.post("/accounts/password/reset/", {"email": EMAIL})
    unknown = client.post("/accounts/password/reset/", {"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 302
    assert known.url == unknown.url
    # Only the real account gets an email; an unknown address gets nothing.
    [(_, known_body)] = sent(resend)
    assert known_body["to"] == [EMAIL]
    assert reset_link(known_body["text"])


def test_reset_links_are_https_even_over_http(client, user, resend):
    client.post("/accounts/password/reset/", {"email": EMAIL})
    [(_, body)] = sent(resend)
    assert reset_link(body["text"])[1] == "https"


def test_reset_links_use_the_forwarded_host_over_https(client, user, resend):
    with override_settings(
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"), ALLOWED_HOSTS=["callie.test"]
    ):
        client.post(
            "/accounts/password/reset/",
            {"email": EMAIL},
            headers={"X-Forwarded-Proto": "https", "Host": "callie.test"},
        )
    [(_, body)] = sent(resend)
    assert re.search(r"https://callie\.test/accounts/password/reset/key/", body["text"])


def test_reset_link_works_once(client, user, resend):
    client.post("/accounts/password/reset/", {"email": EMAIL})
    path = reset_link(sent(resend)[0][1]["text"])[2]

    form_url = client.get(path).url
    done = client.post(form_url, {"password1": "new-plum-77", "password2": "new-plum-77"})
    assert done.status_code == 302
    user.refresh_from_db()
    assert user.check_password("new-plum-77")

    reused = client.get(path, follow=True)
    assert reused.context["token_fail"] is True


def test_expired_reset_link_is_rejected(client, user, resend):
    client.post("/accounts/password/reset/", {"email": EMAIL})
    path = reset_link(sent(resend)[0][1]["text"])[2]

    later = PasswordResetTokenGenerator()._now() + timedelta(
        seconds=settings.PASSWORD_RESET_TIMEOUT + 60
    )
    with mock.patch.object(PasswordResetTokenGenerator, "_now", return_value=later):
        expired = client.get(path, follow=True)
    assert expired.context["token_fail"] is True
    user.refresh_from_db()
    assert user.check_password(PASSWORD)


def test_reset_rate_limit_holds_in_the_shared_database_cache(client, user, resend):
    codes = [
        client.post("/accounts/password/reset/", {"email": EMAIL}).status_code for _ in range(6)
    ]
    assert codes == [302] * 5 + [429]
    assert len(resend.call_args_list) == 5
    # Counters live in PostgreSQL, so every Gunicorn worker and both web instances share them.
    assert ratelimit.cache is cache
    assert isinstance(caches["default"], DatabaseCache)
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM django_cache")
        assert cursor.fetchone()[0] > 0


# --- Failures never show the key -------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [http_error(401, "invalid_api_key"), urllib.error.URLError(TimeoutError()), TimeoutError()],
)
def test_send_failures_hide_the_key(client, user, resend, caplog, failure):
    resend.side_effect = failure
    with pytest.raises(ResendError) as raised:
        client.post("/accounts/password/reset/", {"email": EMAIL})
    assert KEY not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert KEY not in caplog.text
    assert EMAIL not in caplog.text


def test_refusal_reports_status_and_error_name(resend, caplog):
    resend.side_effect = http_error(403, "validation_error")
    with pytest.raises(ResendError, match="HTTP 403 validation_error"):
        EmailMessage("Hi", "Body", to=["a@example.com"]).send()
    assert "HTTP 403 validation_error" in caplog.text


def test_successful_send_logs_only_the_email_id(client, user, resend, caplog):
    client.post("/accounts/password/reset/", {"email": EMAIL})
    assert "Resend accepted email email-123" in caplog.text
    assert KEY not in caplog.text
    assert EMAIL not in caplog.text
    assert "/accounts/password/reset/key/" not in caplog.text


def test_backend_repr_hides_the_key():
    assert KEY not in repr(ResendEmailBackend(api_key=KEY))


# --- Message shape ---------------------------------------------------------------------------


def test_payload_carries_html_copies_and_headers(resend):
    message = EmailMultiAlternatives(
        "Subject",
        "Plain body",
        "Callie <no-reply@callie.jadenwatson.me>",
        ["a@example.com"],
        cc=["b@example.com"],
        bcc=["c@example.com"],
        reply_to=["d@example.com"],
        headers={"X-Entity-Ref-ID": "42"},
    )
    message.attach_alternative("<p>HTML body</p>", "text/html")
    assert message.send() == 1
    [(_, body)] = sent(resend)
    assert body == {
        "from": "Callie <no-reply@callie.jadenwatson.me>",
        "to": ["a@example.com"],
        "cc": ["b@example.com"],
        "bcc": ["c@example.com"],
        "reply_to": ["d@example.com"],
        "subject": "Subject",
        "text": "Plain body",
        "html": "<p>HTML body</p>",
        "headers": {"X-Entity-Ref-ID": "42"},
    }


def test_attachments_are_refused(resend):
    message = EmailMessage("Hi", "Body", to=["a@example.com"])
    message.attach("note.txt", "hello", "text/plain")
    with pytest.raises(ValueError, match="attachments"):
        message.send()
    resend.assert_not_called()


def test_backend_needs_a_key():
    with pytest.raises(ValueError, match="api_key"):
        ResendEmailBackend(api_key="")


# --- Settings from the environment ----------------------------------------------------------


def settings_from_env(**env):
    """MAILERS, the key's absence as a setting, and the proxy header, from a fresh process."""
    code = (
        "import json, django; django.setup(); from django.conf import settings as s; "
        "print(json.dumps([s.MAILERS['default'], hasattr(s, 'RESEND_API_KEY'), "
        "getattr(s, 'SECURE_PROXY_SSL_HEADER', None)]))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", **env},
        capture_output=True,
        text=True,
        check=True,
        cwd=settings.BASE_DIR,
    )
    return json.loads(result.stdout)


def test_settings_use_resend_when_the_key_is_set():
    mailer, exposed, _ = settings_from_env(RESEND_API_KEY=f"{KEY}\n")
    assert mailer == {"BACKEND": "config.email.ResendEmailBackend", "OPTIONS": {"api_key": KEY}}
    assert exposed is False


def test_settings_fall_back_without_a_key():
    mailer, *_ = settings_from_env(
        RESEND_API_KEY="", EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend"
    )
    assert mailer == {"BACKEND": "django.core.mail.backends.dummy.EmailBackend"}


def test_production_trusts_the_proxy_https_header():
    *_, header = settings_from_env(TRUST_X_FORWARDED_PROTO="True")
    assert header == ["HTTP_X_FORWARDED_PROTO", "https"]


def test_reset_links_are_set_to_https():
    assert settings.ACCOUNT_DEFAULT_HTTP_PROTOCOL == "https"


def test_reset_email_is_written_as_callie(client, user, resend):
    client.post("/accounts/password/reset/", {"email": EMAIL})
    [(_, body)] = sent(resend)
    assert body["subject"] == "Reset your Callie password"
    assert "Callie account" in body["text"]
    assert "Hello from" not in body["text"]
    assert reset_link(body["text"])
