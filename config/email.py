"""Email backend that sends through Resend's HTTP API (#61). GCP blocks SMTP port 25.

Uses the standard library for HTTP, so no new dependency. Logs and errors carry only the HTTP
status and Resend's error name: never the key, addresses, or message content.
"""

import json
import logging
import urllib.error
import urllib.request

from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
# Resend refuses some requests that have no User-Agent (403, error 1010).
USER_AGENT = "callie/1.0"
# Address headers Resend takes as fields, so they are not sent again as custom headers.
ADDRESS_HEADERS = {"from", "to", "cc", "bcc", "reply-to", "subject"}


class ResendError(Exception):
    """Resend did not accept a message."""


class ResendEmailBackend(BaseEmailBackend):
    def __init__(self, *, api_key="", timeout=10, **kwargs):
        super().__init__(**kwargs)
        if not api_key:
            raise ValueError("ResendEmailBackend needs an api_key")
        self._api_key = api_key
        self.timeout = timeout

    def __repr__(self):
        return f"<{type(self).__name__} alias={self.alias!r}>"

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            if message.recipients():
                self._send(message)
                sent += 1
        return sent

    def _send(self, message):
        request = urllib.request.Request(
            RESEND_URL,
            data=json.dumps(payload(message)).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                email_id = json.load(response).get("id", "")
        except urllib.error.HTTPError as error:
            name = error_name(error)
            error.close()
            logger.warning("Resend refused an email: HTTP %s %s", error.code, name)
            raise ResendError(f"Resend refused the email: HTTP {error.code} {name}") from None
        except OSError as error:  # URLError, timeouts, and dropped connections
            reason = type(getattr(error, "reason", error)).__name__
            logger.warning("Resend could not be reached: %s", reason)
            raise ResendError(f"Resend could not be reached: {reason}") from None
        logger.info("Resend accepted email %s", email_id)


def payload(message):
    """The JSON body for POST /emails. Attachments are not supported."""
    if message.attachments:
        raise ValueError("ResendEmailBackend does not send attachments")
    body = {
        "from": message.extra_headers.get("From", message.from_email),
        "to": message.to,
        "subject": message.subject,
    }
    for field, addresses in (("cc", message.cc), ("bcc", message.bcc)):
        if addresses:
            body[field] = addresses
    if message.reply_to:
        body["reply_to"] = message.reply_to
    if message.body:
        body["html" if message.content_subtype == "html" else "text"] = message.body
    for alternative in getattr(message, "alternatives", []):
        content, mimetype = alternative
        if mimetype == "text/html":
            body["html"] = content
    headers = {
        name: str(value)
        for name, value in message.extra_headers.items()
        if name.lower() not in ADDRESS_HEADERS
    }
    if headers:
        body["headers"] = headers
    return body


def error_name(error):
    """Resend's short error name, such as `validation_error`, or "" if the body has none."""
    try:
        name = json.load(error).get("name", "")
    except ValueError, OSError, AttributeError:
        return ""
    return name[:64] if isinstance(name, str) else ""
