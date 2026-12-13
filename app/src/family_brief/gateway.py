"""The maintainers' gateway, which writes the Brief for a Household with a Gateway Key and no
Claude or ChatGPT subscription (ADR 0014), and can send it from Parent Recap's own address
(ADR 0028, `POST /v1/brief`). A send-only key can be asked of it, bound to the Recipients, who
confirm by email (ADR 0033, `POST /v1/brief/key` and `/v1/brief/recipients`).

The program calls the gateway's Anthropic-format `POST /v1/messages` itself, so the Household
needs neither Claude Code nor Codex. The Gateway Key lives in the Keychain and goes only into the
request's `x-api-key` header: it's never printed, logged or put on a command line (ADR 0005).
What a reply means is read from its HTTP status: 401 an unknown or revoked key, 402 (or any error
that says `Budget exceeded`) a key past its daily budget, 429 and 5xx a busy model, and a 200
whose `stop_reason` is `refusal` a failed call, never an empty Brief.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import requests

from .system import secrets

ACCOUNT = "gateway-key"
# What the gateway maps to its real model, so changing model is a gateway config change.
MODEL = "parent-recap"
ANTHROPIC_VERSION = "2023-06-01"
# A cap on the reply, well above a busy night's Brief: the Household pays only for what it uses.
MAX_TOKENS = 16000
SETUP = "parent-recap setup gateway"
# The statuses waiting may fix: rate-limited, and the gateway or the model behind it busy.
BUSY = frozenset({429, 500, 502, 503, 504, 529})
UNKNOWN_KEY, OUT_OF_BUDGET = 401, 402
# How a call refused for a key past its daily budget starts, so the Brief can say so. The budget
# resets a day after it last did (ops/gateway/README.md).
SPENT_MESSAGE = "the Gateway Key has used up today's credit"

# The gateway's usage fields, by the kind of token LLMReply.usage calls them.
_USAGE = {"input": "input_tokens", "cache_write": "cache_creation_input_tokens",
          "cached_input": "cache_read_input_tokens", "output": "output_tokens"}


class GatewayError(RuntimeError):
    """A call the gateway didn't answer with a reply: `status` is its HTTP status, None when it
    didn't answer at all."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class NoKey(RuntimeError):
    """No Gateway Key the evening run can read in the Keychain: `missing` when there's none at
    all, rather than one macOS asks about first."""

    def __init__(self, message: str, missing: bool = False) -> None:
        super().__init__(message)
        self.missing = missing


@dataclass
class Reply:
    text: str
    usage: dict[str, int] | None
    model: str | None


def host(url: str) -> str:
    return urlparse(url).hostname or url


def key() -> str:
    """The stored Gateway Key. Raises NoKey when there is none, or one macOS asks about first."""
    try:
        stored = (secrets.get(ACCOUNT) or "").strip()
    except secrets.SecretsError as e:
        if e.reason != "needs-prompt":  # the server's decrypt service or Vault (ADR 0061)
            raise NoKey(f"the Gateway Key couldn't be read from the {secrets.STORE}: {e}") from None
        raise NoKey("the Gateway Key is in the Keychain, but macOS asks for the Keychain password "
                    f"before reading it, which the evening Brief can't answer (store it again with "
                    f"{SETUP})") from None
    if not stored:
        raise NoKey(f"no Gateway Key in the {secrets.STORE} (ask the Parent Recap team for one, then "
                    f"store it with {SETUP})", missing=True)
    return stored


def post(url: str, gateway_key: str, system: str, prompt: str, timeout: float,
         max_tokens: int = MAX_TOKENS) -> requests.Response:
    """One call to the gateway at `url`. A call that times out raises TimeoutError, one that
    reaches no gateway GatewayError, so neither says more than the address. It always asks for
    MODEL: a Gateway Key may use no other, so an llm.model left from another backend is ignored."""
    body = {"model": MODEL, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": prompt}]}
    return _post(url, "/v1/messages", body, timeout,
                 {"x-api-key": gateway_key, "anthropic-version": ANTHROPIC_VERSION})


def _post(url: str, path: str, body: dict[str, Any] | bytes, timeout: float,
          headers: dict[str, str]) -> requests.Response:
    """POSTs `body` as JSON, or, given bytes, those bytes as they are."""
    sent: dict[str, Any] = ({"data": body, "headers": {"content-type": "application/json", **headers}}
                            if isinstance(body, bytes) else {"json": body, "headers": headers})
    try:
        return requests.post(f"{url.rstrip('/')}{path}", timeout=timeout, **sent)
    except requests.Timeout:
        raise TimeoutError(f"the gateway at {host(url)} didn't answer within {timeout:g}s") from None
    except requests.RequestException as e:
        raise GatewayError(f"couldn't reach the gateway at {host(url)} "
                           f"({e.__class__.__name__})") from None


def said(response: requests.Response) -> str:
    """The error the gateway gave, as its body says it, else its HTTP status."""
    try:
        error = response.json().get("error") or {}
        message = error.get("message") if isinstance(error, dict) else str(error)
    except (ValueError, AttributeError):
        message = None
    return f"HTTP {response.status_code}: {(message or response.text or '').strip()[:300]}"


def out_of_budget(response: requests.Response) -> bool:
    """Whether the gateway refused the call because the key has used today's budget. Bifrost says
    so with a 402 and `Budget exceeded: …`; the words count with any error status, never in a
    reply, which may quote a message that says them."""
    return response.status_code == OUT_OF_BUDGET or (
        response.status_code != 200 and "budget exceeded" in said(response).lower())


def spent(error: str) -> bool:
    """Whether a failed call's error is the key's budget run out for the day."""
    return error.startswith(SPENT_MESSAGE)


def read(response: requests.Response) -> Reply:
    """The reply's text, tokens by kind and model. Raises GatewayError for any other answer: an
    error status, a refusal, or a reply with no text."""
    if out_of_budget(response):
        raise GatewayError(f"{SPENT_MESSAGE} (the gateway answered {said(response)})", response.status_code)
    if response.status_code != 200:
        raise GatewayError(f"the gateway answered {said(response)}", response.status_code)
    try:
        data: dict[str, Any] = response.json()
    except ValueError:
        raise GatewayError("the gateway's reply isn't JSON", response.status_code) from None
    if data.get("stop_reason") == "refusal":
        raise GatewayError("the model refused to answer", response.status_code)
    text = "".join(b.get("text") or "" for b in data.get("content") or []
                   if isinstance(b, dict) and b.get("type") == "text")
    if not text.strip():
        raise GatewayError(f"the gateway's reply has no text (stop_reason: {data.get('stop_reason')})",
                           response.status_code)
    usage = data.get("usage") or {}
    return Reply(text, {kind: usage.get(k) or 0 for kind, k in _USAGE.items()} if usage else None,
                 data.get("model"))


# What a test call found: the gateway answered and the key works, the gateway answered but
# refused the key or the key has used today's budget, the gateway didn't answer, or another failure.
WORKS, UNKNOWN, SPENT, NO_ANSWER, FAILED = "works", "unknown-key", "spent", "no-answer", "failed"


def test_call(url: str, gateway_key: str, timeout: float = 60) -> tuple[str, str | None]:
    """One small call, as doctor and setup check the gateway and the key. Returns one of WORKS,
    UNKNOWN, SPENT, NO_ANSWER and FAILED, and for all but WORKS what went wrong, with the key
    taken out."""
    try:
        response = post(url, gateway_key, "This is a connectivity test.",
                        "Reply with just the two letters OK", timeout, max_tokens=16)
        read(response)
    except (TimeoutError, GatewayError) as e:
        status = getattr(e, "status", None)
        outcome = (NO_ANSWER if status is None else SPENT if spent(str(e))
                   else UNKNOWN if status == UNKNOWN_KEY else FAILED)
        return outcome, without_key(str(e), gateway_key)
    return WORKS, None


# ── Sending the Brief (ADR 0028)

# How a send refused because the key has sent its Briefs for the day starts. The relay's cap
# resets at midnight UTC (ops/gateway/README.md "Sending the Brief").
SENT_ALL_MESSAGE = "the Gateway Key has sent all the Briefs it may send today"
SEND_TIMEOUT = 60


def post_brief(url: str, gateway_key: str, body: dict[str, Any],
               timeout: float = SEND_TIMEOUT) -> requests.Response:
    """One request to the gateway's Brief relay at `url`, failing as `post` does."""
    return _post(url, "/v1/brief", body, timeout, {"x-api-key": gateway_key})


def post_report(url: str, headers: dict[str, str], raw: bytes, timeout: float) -> requests.Response:
    """One Run Report to the gateway at `url` (ADR 0048), `raw` being the file's bytes as the run
    wrote them, with the Gateway Key (`x-api-key`) or the report id (`x-report-id`) in `headers`.
    Fails as `post` does."""
    return _post(url, "/v1/report", raw, timeout, headers)


def post_problem(url: str, headers: dict[str, str], raw: bytes, timeout: float) -> requests.Response:
    """One Problem Report a parent chose to send from Parent Recap Check (#925), with the Gateway
    Key (`x-api-key`) or the report id (`x-report-id`) in `headers`. Fails as `post` does."""
    return _post(url, "/v1/problem", raw, timeout, headers)


# How a send refused because no Recipient confirmed starts (ADR 0033).
UNCONFIRMED_MESSAGE = "the Brief's Recipients haven't confirmed their email address"
CONFIRM_HOW = ("press the link in the confirmation email Parent Recap sent them, from "
               "brief@parentrecap.com (look in Junk too); `parent-recap setup confirm --resend` "
               "sends it again")


def read_sent(response: requests.Response) -> tuple[int, list[str]]:
    """How many Recipients the mail service refused of a Brief the relay took (0 normally), and
    the addresses it left out because they haven't confirmed (ADR 0033). Raises GatewayError for
    a refused send, saying what the Household can do about it."""
    status = response.status_code
    if status == 200:
        try:
            data = response.json()
            unconfirmed = [a for a in data.get("unconfirmed") or [] if isinstance(a, str)]
            return int(data.get("refused") or 0), unconfirmed
        except (ValueError, AttributeError, TypeError):
            return 0, []
    if status == 403 and "not confirmed" in said(response):
        try:
            unconfirmed = [a for a in response.json().get("unconfirmed") or [] if isinstance(a, str)]
        except (ValueError, AttributeError, TypeError):
            unconfirmed = []
        raise GatewayError(f"{UNCONFIRMED_MESSAGE} ({', '.join(unconfirmed) or 'any of them'}), so "
                           f"the gateway won't send it to them yet: {CONFIRM_HOW}", status)
    if status == UNKNOWN_KEY:
        raise GatewayError("the gateway doesn't know the Gateway Key, or it was revoked (ask the "
                           f"Parent Recap maintainers for a new one and store it with {SETUP}; the "
                           f"gateway answered {said(response)})", status)
    if status == 429:
        raise GatewayError(f"{SENT_ALL_MESSAGE}, so tonight's waits for tomorrow (the gateway "
                           f"answered {said(response)})", status)
    if status >= 500:
        raise GatewayError("the gateway couldn't send the Brief just now; it may work again in a "
                           f"while (the gateway answered {said(response)})", status)
    raise GatewayError(f"the gateway refused the Brief (it answered {said(response)})", status)


def send_test(url: str, gateway_key: str, timeout: float = SEND_TIMEOUT) -> tuple[str, str | None]:
    """Whether the Brief relay answers and takes the key, without sending a message: it checks
    the key before the request, so an empty one is refused with 400 for a key it knows and 401
    for one it doesn't, and counts against no cap. Returns WORKS, UNKNOWN, NO_ANSWER or FAILED,
    and for all but WORKS what went wrong, with the key taken out."""
    try:
        response = post_brief(url, gateway_key, {}, timeout)
    except (TimeoutError, GatewayError) as e:
        return NO_ANSWER, without_key(str(e), gateway_key)
    if response.status_code in (200, 400):
        return WORKS, None
    outcome = UNKNOWN if response.status_code == UNKNOWN_KEY else FAILED
    return outcome, without_key(f"the gateway answered {said(response)}", gateway_key)


# ── A send-only key on request (ADR 0033)

@dataclass
class Confirmation:
    """What the gateway says of the Recipients bound to a key: those who haven't confirmed yet,
    those it just mailed a confirmation link, and the key itself when it was just made."""
    unconfirmed: list[str]
    mailed: list[str]
    key: str | None = None


def request_send_key(url: str, recipients: list[dict[str, str]],
                     timeout: float = SEND_TIMEOUT) -> Confirmation:
    """Asks the gateway at `url` for a send-only key bound to `recipients` ({address, language},
    the setup parent first), which mails each a confirmation link. Raises GatewayError, or
    TimeoutError, when it doesn't make one."""
    response = _post(url, "/v1/brief/key", {"recipients": recipients}, timeout, {})
    out = _confirmation(response, "make a Gateway Key")
    if not out.key:
        raise GatewayError("the gateway answered without a key", response.status_code)
    return out


def bind(url: str, gateway_key: str, recipients: list[dict[str, str]], resend: bool = False,
         timeout: float = SEND_TIMEOUT) -> Confirmation:
    """Binds the key to `recipients` at the gateway, which mails a confirmation link to each new
    address, and with `resend` to each still unconfirmed one. A key made by hand isn't bound, so
    the gateway says each is confirmed; so does a gateway from before ADR 0033 (404)."""
    try:
        response = _post(url, "/v1/brief/recipients", {"recipients": recipients, "resend": resend},
                         timeout, {"x-api-key": gateway_key})
    except GatewayError as e:
        raise GatewayError(without_key(str(e), gateway_key), e.status) from None
    if response.status_code == 404:
        return Confirmation([], [])
    try:
        return _confirmation(response, "check who confirmed")
    except GatewayError as e:
        raise GatewayError(without_key(str(e), gateway_key), e.status) from None


def _confirmation(response: requests.Response, doing: str) -> Confirmation:
    status = response.status_code
    if status == UNKNOWN_KEY:
        raise GatewayError("the gateway doesn't know the Gateway Key, or it was revoked "
                           f"(it answered {said(response)})", status)
    if status == 429:
        raise GatewayError("the gateway has sent all the confirmation emails it may today; try "
                           f"again tomorrow (it answered {said(response)})", status)
    if status != 200:
        raise GatewayError(f"the gateway couldn't {doing} (it answered {said(response)})", status)
    try:
        data = response.json()
        statuses = [r for r in data.get("recipients") or [] if isinstance(r, dict)]
        unconfirmed = [str(r.get("address")) for r in statuses if not r.get("confirmed")]
        mailed = [a for a in data.get("mailed") or [] if isinstance(a, str)]
        key = data.get("key") if isinstance(data.get("key"), str) else None
    except (ValueError, AttributeError, TypeError):
        raise GatewayError("the gateway's answer isn't one Parent Recap reads", status) from None
    return Confirmation(unconfirmed, mailed, key)


def without_key(text: str, gateway_key: str) -> str:
    """`text` with the Gateway Key taken out, for an error that echoes it back."""
    return text.replace(gateway_key, "<key>") if gateway_key else text
