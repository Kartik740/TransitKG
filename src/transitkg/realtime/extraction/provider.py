"""Stateless Gemini SDK adapter and deterministic offline test provider."""

from dataclasses import dataclass, field, replace
from email.utils import parsedate_to_datetime
from importlib.metadata import version
import logging
import re
import time
from typing import Protocol

from transitkg._workspace import ROOT
from ..feed import canonical
from ..http511 import CredentialError, contains_credential, load_key
from .contract import MODEL


KEY_NAME = "LLM_API_KEY"
KEY_SLOTS = {
    1: KEY_NAME,
    2: "LLM_API_KEY_2",
    3: "LLM_API_KEY_3",
    4: "LLM_API_KEY_4",
    5: "LLM_API_KEY_5",
}
ORIGIN = "https://generativelanguage.googleapis.com"
USAGE = {"input": "prompt_token_count", "output": "candidates_token_count",
         "thinking": "thoughts_token_count", "cached_input": "cached_content_token_count",
         "tool_input": "tool_use_prompt_token_count", "total": "total_token_count"}


@dataclass(frozen=True)
class ProviderResult:
    outcome: str
    text: str | None = None
    metadata: dict = field(default_factory=dict)
    usage: dict = field(default_factory=lambda: dict.fromkeys(USAGE))
    transient: bool = False
    retry_after: float | None = None


class Provider(Protocol):
    def generate(self, request, timeout: float) -> ProviderResult: ...


def credential(path=ROOT / ".env", *, slot=1):
    return load_key(path, KEY_SLOTS[slot])


def configured_backups(primary, path=ROOT / ".env"):
    from .credentials import inspect_slots
    keys,states = inspect_slots(path)
    for state in states.values():
        if state not in {"MISSING_CREDENTIAL","CONFIGURED"}:
            raise CredentialError(state)
    return [(slot,key) for slot,key in keys.items() if slot!=primary]


class Gemini:
    """One SDK call, one attempt. No automatic tools, continuation, or SDK retries."""

    def __init__(self, key, *, slot=1, backups=(), projects=None, auth_fallback=False):
        self._credentials = [(slot,key), *backups]
        self._position = 0
        self.projects = projects
        self.auth_fallback = auth_fallback
        for name in ("google_genai", "google.genai", "httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.CRITICAL)

    @property
    def slot(self):
        return self._credentials[self._position][0]

    def choose_capacity(self, store, now, limits, estimate):
        slots = [s for s,_ in self._credentials]
        choice = self.projects.choose(store,slots,self.slot,now,limits,estimate,self.auth_fallback)
        if choice:
            delay,_,slot,project = choice
            self._position = slots.index(slot)
            return delay,slot,project
        return None,None,None

    def _client(self, timeout):
        from google import genai
        from google.genai import types

        return genai.Client(api_key=self._credentials[self._position][1], vertexai=False, http_options=types.HttpOptions(
            api_version="v1beta", base_url=ORIGIN, timeout=max(1, int(timeout * 1000)),
            retry_options=types.HttpRetryOptions(attempts=1),
            client_args={"trust_env": False, "follow_redirects": False}))

    def _scrub(self, result):
        evidence = canonical({"text": result.text, "metadata": result.metadata}).encode("ascii")
        if any(contains_credential(evidence, secret) for _,secret in self._credentials):
            result = ProviderResult("CREDENTIAL_ECHO_REJECTED")
        return replace(result, metadata={**result.metadata, "credential_slot":self._credentials[self._position][0]})

    def try_auth_failover(self, response):
        if response.outcome != "AUTHENTICATION_FAILED" or self._position + 1 >= len(self._credentials):
            return False
        self._position += 1
        return True

    def model_info(self, timeout=20):
        try:
            with self._client(timeout) as client:
                model = client.models.get(model=MODEL)
            data = {"name": model.name, "version": model.version, "input_token_limit": model.input_token_limit,
                    "output_token_limit": model.output_token_limit, "supported_actions": model.supported_actions,
                    "sdk_version": version("google-genai")}
            return self._scrub(ProviderResult("MODEL_METADATA", metadata=data))
        except Exception as exc:
            return self._scrub(classify_error(exc))

    def generate(self, request, timeout):
        if request.config["model"] != MODEL or request.config["provider"] != "gemini":
            return ProviderResult("MODEL_CONFIGURATION")
        try:
            from google.genai import types

            with self._client(timeout) as client:
                response = client.models.generate_content(
                    model=MODEL, contents=request.input_text,
                    config=types.GenerateContentConfig(
                        system_instruction=request.system, response_mime_type="application/json",
                        response_json_schema=request.schema, max_output_tokens=request.config["generation"]["max_output_tokens"],
                        thinking_config=types.ThinkingConfig(
                            thinking_level=request.config["generation"]["thinking_level"], include_thoughts=False),
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                        automatic_continuation=False))
            return self._scrub(parse_response(response))
        except Exception as exc:
            return self._scrub(classify_error(exc))


def _value(obj, key):
    value = getattr(obj, key, None)
    return getattr(value, "value", value)


def parse_response(response):
    candidate = response.candidates[0] if response.candidates else None
    reason = _value(candidate, "finish_reason")
    block = _value(response.prompt_feedback, "block_reason")
    parts = getattr(getattr(candidate, "content", None), "parts", None) or []
    original = "".join(part.text for part in parts if part.text is not None and not part.thought) or None
    usage = {key: _value(response.usage_metadata, field) for key, field in USAGE.items()}
    meta = {"finish_reason": reason, "block_reason": block, "response_id": response.response_id,
            "model_version": response.model_version, "sdk_version": version("google-genai"), "http_status": 200,
            "traffic_type": _value(response.usage_metadata, "traffic_type")}
    if block and block != "BLOCK_REASON_UNSPECIFIED" or reason in {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION"}:
        status = "SAFETY_BLOCKED"
    elif reason == "MAX_TOKENS":
        status = "TRUNCATED"
    elif not candidate:
        status = "EMPTY_RESPONSE"
    elif reason != "STOP":
        status = "UNEXPECTED_FINISH"
    else:
        status = "COMPLETED"
    return ProviderResult(status, original, meta, usage)


def classify_error(exc):
    from httpx import NetworkError, TimeoutException

    status = getattr(exc, "code", None)
    status = status if type(status) is int else None
    meta = {"http_status": status, "sdk_version": version("google-genai")}
    body = getattr(exc, "response_json", None)
    error = body.get("error", {}) if isinstance(body, dict) else {}
    details = error.get("details", []) if isinstance(error, dict) else []
    details = [row for row in details if isinstance(row, dict)] if isinstance(details, list) else []
    if isinstance(exc, (TimeoutError, TimeoutException)):
        return ProviderResult("TIMEOUT", metadata=meta, transient=True)
    if isinstance(exc, (OSError, NetworkError)):
        return ProviderResult("NETWORK_FAILURE", metadata=meta, transient=True)
    if status == 429:
        message = str(error.get("message", "")).lower() if isinstance(error, dict) else ""
        violations = " ".join(str(row.get("violations", "")).lower() for row in details)
        daily = any(x in message + violations for x in ("perday","per_day","per day","daily"))
        if any(x in message for x in ("billing","insufficient funds","limit: 0")):
            return ProviderResult("PERMISSION_OR_BILLING",metadata=meta)
        delay = next((row["retryDelay"] for row in details if isinstance(row.get("retryDelay"), str)), "")
        match = re.fullmatch(r"(\d{1,8}(?:\.\d{1,9})?)s", delay)
        headers = getattr(getattr(exc, "response", None), "headers", None)
        header_delay = headers.get("Retry-After") if headers is not None else None
        header_match = re.fullmatch(r"\d{1,8}", header_delay or "")
        header_seconds = float(header_match[0]) if header_match else 0
        if header_delay and not header_match:
            try:
                header_seconds = max(0,parsedate_to_datetime(header_delay).timestamp()-time.time())
            except (TypeError,ValueError,OverflowError,OSError):
                pass
        wait = max(float(match[1]) if match else 0, header_seconds)
        if daily:
            return ProviderResult("QUOTA_EXHAUSTED",metadata=meta,retry_after=wait or None)
        return ProviderResult("RATE_LIMITED", metadata=meta, transient=True, retry_after=wait or 60)
    if status in {500, 502, 503, 504}:
        return ProviderResult("SERVER_FAILURE", metadata=meta, transient=True)
    if status in {400,401,403} and any(d.get("reason") in {"API_KEY_INVALID","API_KEY_EXPIRED"} for d in details):
        return ProviderResult("AUTHENTICATION_FAILED", metadata=meta)
    if status == 400:
        message = str(error.get("message","")).lower() if isinstance(error, dict) else ""
        categories = (("too many states","SCHEMA_COMPLEXITY"),("too much branching","SCHEMA_COMPLEXITY"),
                      ("responseschema","RESPONSE_SCHEMA"),("responsejsonschema","RESPONSE_SCHEMA"),
                      ("thinking","THINKING"),("enum","ENUM_SHAPE"),("unknown name","UNSUPPORTED_PARAMETER"))
        meta["diagnostics"] = sorted({code for hint,code in categories if hint in message})
    outcome = {400: "INVALID_CONFIGURATION", 401: "AUTHENTICATION_FAILED", 402: "BILLING_REQUIRED",
               403: "PERMISSION_OR_BILLING", 404: "MODEL_UNAVAILABLE", 408: "TIMEOUT"}.get(status, "PROVIDER_ERROR")
    return ProviderResult(outcome, metadata=meta, transient=status == 408)


class MockProvider:
    """Scripted provider responses, explicitly marked as synthetic in receipts."""

    def __init__(self, scripted=()):
        self._scripted = iter(scripted)
        self.calls = 0

    def generate(self, request, timeout):
        self.calls += 1
        result = next(self._scripted, None)
        if result is None:
            # Deterministic receipt to exercise workflow, not a model prediction.
            result = ProviderResult("COMPLETED", '{"events":[],"no_event_reason":"INSUFFICIENT_EVIDENCE"}')
        return ProviderResult(result.outcome, result.text, {**result.metadata, "synthetic_mock": True},
                              result.usage, result.transient, result.retry_after)
