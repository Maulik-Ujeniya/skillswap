"""Explicit, synchronous Brevo transport. Never log provider responses or payloads."""
from email.utils import parseaddr
from http.client import HTTPException
import json
import ssl
from threading import RLock
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables

BACKEND = "core.brevo.EmailBackend"
ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def address(value):
    if not isinstance(value, str) or "\r" in value or "\n" in value:
        raise ValueError("Configure valid email addresses.")
    name, email = parseaddr(value)
    try:
        validate_email(email)
    except ValidationError:
        raise ValueError("Configure valid email addresses.") from None
    return {"email": email, **({"name": name} if name else {})}


def validate_configuration(key, timeout, sender):
    if (not isinstance(key, str) or not key or key.startswith("<") or not key.isascii()
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key)):
        raise ValueError("Configure BREVO_API_KEY privately for HTTPS email delivery.")
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError("EMAIL_TIMEOUT must be between 1 and 120 seconds.")
    if address(sender)["email"].rsplit("@", 1)[-1].endswith(".invalid"):
        raise ValueError("Configure an authorized production DEFAULT_FROM_EMAIL.")


class EmailTransportError(OSError):
    """Sanitized failure boundary; never retain provider exception details."""


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class EmailBackend(BaseEmailBackend):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lock = RLock()

    def payload(self, message):
        # Django validates header injection before sending. Its exception text is
        # deliberately replaced by the fixed transport diagnostic below.
        message.message()
        if message.attachments or message.extra_headers or len(message.reply_to) > 1:
            raise ValueError("Unsupported email options.")
        if not message.to:
            raise ValueError("A primary email recipient is required.")
        result = {"sender": address(message.from_email), "subject": message.subject}
        for field in ("to", "cc", "bcc"):
            if getattr(message, field):
                result[field] = [address(value) for value in getattr(message, field)]
        if message.reply_to:
            result["replyTo"] = address(message.reply_to[0])
        result["htmlContent" if message.content_subtype == "html" else "textContent"] = message.body
        for content, mimetype in getattr(message, "alternatives", []):
            if mimetype != "text/html" or "htmlContent" in result:
                raise ValueError("Unsupported email alternative.")
            result["htmlContent"] = content
        return result

    @sensitive_variables()
    def send_messages(self, email_messages):
        sent = 0
        with self._lock:
            for message in email_messages or []:
                if not message.recipients():
                    continue
                failure = None
                try:
                    key = getattr(settings, "BREVO_API_KEY", "")
                    validate_configuration(key, settings.EMAIL_TIMEOUT, settings.DEFAULT_FROM_EMAIL)
                    payload = self.payload(message)
                    request = Request(ENDPOINT, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        headers={"api-key": key, "Content-Type": "application/json", "Accept": "application/json"}, method="POST")
                    opener = build_opener(NoRedirects(), HTTPSHandler(context=ssl.create_default_context()))
                    with opener.open(request, timeout=settings.EMAIL_TIMEOUT) as response:
                        if response.status != 201:
                            raise ValueError("Unexpected provider response.")
                        raw = response.read(8193)
                        if len(raw) > 8192:
                            raise ValueError("Oversized provider response.")
                        body = json.loads(raw)
                        if not isinstance(body, dict) or not isinstance(body.get("messageId"), str) or not body["messageId"]:
                            raise ValueError("Missing provider acceptance identifier.")
                    sent += 1
                except HTTPError as error:
                    # Never read or log provider error bodies; they can echo secrets.
                    status = error.code
                    try:
                        error.close()
                    except (OSError, HTTPException):
                        # Cleanup must not replace the sanitized delivery failure
                        # or escape Django's fail_silently contract.
                        pass
                    failure = ("Email provider authentication failed." if status in (401, 403) else
                               "Email provider rate limit reached." if status == 429 else
                               "Email provider rejected the request or is unavailable.")
                except (URLError, OSError, HTTPException, ValueError, TypeError):
                    failure = "HTTPS email submission failed; check configuration or provider availability."
                if failure and not self.fail_silently:
                    # Raise outside the except block so no raw provider exception is retained.
                    raise EmailTransportError(failure) from None
        return sent
