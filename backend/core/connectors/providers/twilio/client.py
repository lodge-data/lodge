"""Account-scoped Twilio Programmable Messaging requests."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlencode

import httpx

API_ORIGIN = "https://api.twilio.com"
MESSAGING_ORIGIN = "https://messaging.twilio.com"
ACCOUNT_SID_RE = re.compile(r"AC[0-9a-fA-F]{32}")
SERVICE_SID_RE = re.compile(r"MG[0-9a-fA-F]{32}")
MESSAGE_SID_RE = re.compile(r"(SM|MM)[0-9a-fA-F]{32}")
E164_RE = re.compile(r"\+[1-9][0-9]{6,14}")
#: Twilio rejects a body longer than this many characters.
MAX_BODY_CHARS = 1600
#: Twilio error: the recipient replied STOP to this sender.
OPTED_OUT_ERROR = 21610
#: Message statuses after which Twilio will not change the outcome.
FINAL_STATUSES = frozenset({"delivered", "undelivered", "failed", "read", "canceled"})

logger = logging.getLogger(__name__)

#: What a person should do about the Twilio errors people actually hit,
#: in place of Twilio's terse error names.
PLAIN_ERRORS = {
    20003: (
        "Twilio did not accept this Account SID and auth token. Copy both again from "
        "Account Info on the Twilio Console home page, then reconnect the account."
    ),
    20404: (
        "Twilio could not find that on this account. Check that Send from is a messaging "
        "service or number in this same Twilio account."
    ),
    21211: "That phone number is not valid. Use international format, like +15551234567.",
    21212: (
        "Send from is not a number on this Twilio account. Check it under Phone Numbers, "
        "then Active numbers."
    ),
    21408: (
        "This Twilio account is not allowed to text that country. Turn it on under "
        "Messaging, then Settings, then Geo permissions."
    ),
    21606: (
        "Send from cannot send texts. Use a messaging service or an SMS-capable Twilio number."
    ),
    21610: "This person replied STOP, so Twilio will not deliver texts to them.",
    21614: "That number cannot receive texts (it may be a landline).",
}


class TwilioError(RuntimeError):
    """A Twilio failure with the complete provider response."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: int | None = None,
        response: Any = None,
        request_sent: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.status_code = status_code
        self.code = code
        self.response = response
        # True when Twilio may have accepted the message before the failure.
        self.request_sent = request_sent


def account_sid(value: Any) -> str:
    text = str(value or "").strip()
    if not ACCOUNT_SID_RE.fullmatch(text):
        raise ValueError("Enter a Twilio account SID that starts with AC.")
    return text


@dataclass(frozen=True)
class TwilioAccount:
    account_sid: str
    auth_token: str

    def __post_init__(self) -> None:
        account_sid(self.account_sid)
        if not isinstance(self.auth_token, str) or len(self.auth_token.strip()) < 16:
            raise ValueError("Enter the Twilio auth token for that account.")


def normalize_phone(value: Any) -> str:
    text = re.sub(r"[\s().-]", "", str(value or ""))
    if not E164_RE.fullmatch(text):
        raise ValueError("Phone numbers must be in international format, like +15551234567.")
    return text


def segment_count(body: str) -> int:
    """How many SMS segments Twilio bills for ``body``.

    GSM-7 text fits 160 characters in one segment and 153 per segment when
    split; anything outside GSM-7 is sent as UCS-2 at 70 and 67 code units.
    """
    gsm = set(
        "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
        "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
    )
    extended = set("^{}\\[~]|€\f")
    if all(char in gsm or char in extended for char in body):
        units = sum(2 if char in extended else 1 for char in body)
        single, multi = 160, 153
    else:
        units = len(body.encode("utf-16-le")) // 2
        single, multi = 70, 67
    if units <= single:
        return 1
    return -(-units // multi)


def signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    """Twilio's request signature: HMAC-SHA1 of the URL plus sorted form fields."""
    payload = url + "".join(key + params[key] for key in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def valid_signature(auth_token: str, url: str, params: dict[str, str], header: str) -> bool:
    if not header:
        return False
    return hmac.compare_digest(signature(auth_token, url, params), header)


class TwilioClient:
    def __init__(self, account: TwilioAccount, *, timeout: float = 30.0) -> None:
        self.account = account
        self.timeout = timeout

    @property
    def base(self) -> str:
        return f"{API_ORIGIN}/2010-04-01/Accounts/{self.account.account_sid}"

    def _request(
        self, method: str, path: str, *, data: list[tuple[str, str]] | None = None
    ) -> dict:
        url = path if path.startswith("https://") else self.base + path
        allowed = (self.base + "/", f"{MESSAGING_ORIGIN}/v1/Services/MG")
        if not url.startswith(allowed):
            raise TwilioError("Refusing a Twilio request outside the connected account.")
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=False) as client:
                response = client.request(
                    method,
                    url,
                    content=urlencode(data) if data is not None else None,
                    auth=(self.account.account_sid, self.account.auth_token),
                    headers={
                        "Accept": "application/json",
                        **(
                            {"Content-Type": "application/x-www-form-urlencoded"}
                            if data is not None
                            else {}
                        ),
                    },
                )
        except httpx.RequestError as exc:
            # A POST that timed out may still have been accepted by Twilio.
            raise TwilioError(
                "Twilio did not answer; the message may or may not have been sent.",
                request_sent=method == "POST",
            ) from exc
        logger.info(
            "Twilio response account=%s method=%s status=%s",
            self.account.account_sid,
            method,
            response.status_code,
        )
        try:
            payload = response.json()
        except ValueError:
            payload = {"body": response.text}
        if response.status_code >= 300 or not isinstance(payload, dict):
            code = payload.get("code") if isinstance(payload, dict) else None
            detail = payload.get("message") if isinstance(payload, dict) else None
            number = int(str(code)) if code is not None and str(code).isdigit() else None
            message = f"Twilio rejected the request (HTTP {response.status_code})"
            if code:
                message += f", error {code}"
            if detail:
                message += f": {detail}"
            message += "."
            if number in PLAIN_ERRORS:
                message = f"{PLAIN_ERRORS[number]} (Twilio error {number}.)"
            from backend.core.connectors.sources.errors import parse_retry_after

            raise TwilioError(
                message,
                retry_after=parse_retry_after(response.headers),
                status_code=response.status_code,
                code=number,
                response=payload,
            )
        return payload

    def send_message(
        self,
        *,
        to: str,
        body: str,
        sender: str,
        status_callback: str | None,
        media_urls: list[str] | None = None,
    ) -> dict:
        data: list[tuple[str, str]] = [("To", to), ("Body", body)]
        data.append(("MessagingServiceSid" if SERVICE_SID_RE.fullmatch(sender) else "From", sender))
        if status_callback:
            data.append(("StatusCallback", status_callback))
        for url in media_urls or []:
            data.append(("MediaUrl", url))
        result = self._request("POST", "/Messages.json", data=data)
        if not MESSAGE_SID_RE.fullmatch(str(result.get("sid", ""))):
            raise TwilioError("Twilio did not confirm the message.", response=result)
        return result

    def messaging_service(self, sid: str) -> dict:
        if not SERVICE_SID_RE.fullmatch(sid):
            raise TwilioError("Invalid Twilio messaging service SID.")
        return self._request("GET", f"{MESSAGING_ORIGIN}/v1/Services/{sid}")

    def set_service_inbound_url(self, sid: str, url: str) -> dict:
        if not SERVICE_SID_RE.fullmatch(sid):
            raise TwilioError("Invalid Twilio messaging service SID.")
        return self._request(
            "POST",
            f"{MESSAGING_ORIGIN}/v1/Services/{sid}",
            data=[
                ("InboundRequestUrl", url),
                ("InboundMethod", "POST"),
                ("UseInboundWebhookOnNumber", "false"),
            ],
        )

    def phone_number(self, number: str) -> dict:
        page = self._request(
            "GET", "/IncomingPhoneNumbers.json?" + urlencode({"PhoneNumber": number})
        )
        rows = page.get("incoming_phone_numbers")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise TwilioError(f"{number} is not a number on this Twilio account.", response=page)
        return rows[0]

    def set_number_sms_url(self, number_sid: str, url: str) -> dict:
        if not re.fullmatch(r"PN[0-9a-fA-F]{32}", number_sid):
            raise TwilioError("Invalid Twilio phone number SID.")
        return self._request(
            "POST",
            f"/IncomingPhoneNumbers/{number_sid}.json",
            data=[("SmsUrl", url), ("SmsMethod", "POST")],
        )

    def fetch_message(self, sid: str) -> dict:
        if not MESSAGE_SID_RE.fullmatch(sid):
            raise TwilioError("Invalid Twilio message SID.")
        return self._request("GET", f"/Messages/{sid}.json")

    def recent_messages(self, *, to: str, since: datetime) -> list[dict]:
        """Messages to ``to`` created at or after ``since``, newest first.

        Filters on creation time rather than send time, so a message Twilio
        accepted but has not sent yet is still found.
        """
        rows: list[dict] = []
        url: str | None = "/Messages.json?" + urlencode({"PageSize": 200, "To": to})
        for _ in range(1_000):
            if url is None:
                return rows
            page = self._request("GET", url)
            messages = page.get("messages")
            if not isinstance(messages, list):
                raise TwilioError("Twilio returned a malformed message page.", response=page)
            for message in messages:
                created = message.get("date_created") if isinstance(message, dict) else None
                if not created:
                    raise TwilioError("Twilio returned a message without a creation time.")
                if parsedate_to_datetime(created) < since:
                    return rows
                rows.append(message)
            next_uri = page.get("next_page_uri")
            url = f"{API_ORIGIN}{next_uri}" if next_uri else None
        raise TwilioError("Twilio message history exceeded the page limit; lookup is incomplete.")
