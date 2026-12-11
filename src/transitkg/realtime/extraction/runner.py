"""Single-worker bounded execution with restart-safe attempt reservations."""

from dataclasses import asdict, dataclass
import math
import time

from .evidence import validate_response
from .credentials import Projects
from .provider import ProviderResult
from .source import associate


PERMANENT = {"MODEL_CONFIGURATION", "INVALID_CONFIGURATION", "AUTHENTICATION_FAILED", "BILLING_REQUIRED",
             "PERMISSION_OR_BILLING", "MODEL_UNAVAILABLE", "QUOTA_EXHAUSTED", "CREDENTIAL_ECHO_REJECTED"}


@dataclass(frozen=True)
class Limits:
    requests: int = 8
    attempts: int = 10
    rpm: int = 3
    tpm: int = 100_000
    rpd: int = 20
    tokens: int = 250_000
    duration: float = 300
    timeout: float = 45
    retries: int = 1
    workers: int = 1
    max_cost_usd: float | None = 0

    def __post_init__(self):
        if (min(self.requests,self.attempts,self.rpm,self.tpm,self.rpd,self.tokens,self.duration,self.timeout) <= 0
                or self.workers != 1 or self.retries not in (0, 1, 2)
                or not math.isfinite(self.duration) or not math.isfinite(self.timeout)
                or self.max_cost_usd is not None and (not math.isfinite(self.max_cost_usd) or self.max_cost_usd < 0)):
            raise ValueError("INVALID_EXECUTION_LIMITS")


def _replay(cached, request, sample, store):
    attempt, result = cached
    receipt = ProviderResult(**result["response"])
    verified = validate_response(receipt, request.view)
    if verified["status"] != "CANDIDATE":
        raise ValueError("CACHED_EVIDENCE_INVALID")
    store.associate(attempt, associate(sample, request.view, verified["locations"]))


def run(store, work, provider, limits, *, force=False, replay_only=False,
        wall=time.time, monotonic=time.monotonic, sleep=time.sleep, authorization=None):
    stats = {"planned":len(work), "attempts":0, "requested":0, "cache_hits":0,
             "cache_misses":0, "candidates":0, "status":"FINISHED", "charged_token_reservation":0}
    if authorization is not None:
        stats["authorization"] = authorization
    with store.run_lock():
        run_id = store.start(wall())
        start = monotonic()
        deadline = start + limits.duration
        stats["run_id"] = run_id
        try:
            for sample, request in work:
                if monotonic() >= deadline:
                    stats["status"] = "DURATION_LIMIT"
                    break
                cached = None if force else store.cache(request.key)
                if cached:
                    hit_start = monotonic()
                    _replay(cached, request, sample, store)
                    stats.setdefault("cache_hit_seconds", []).append(monotonic() - hit_start)
                    stats["cache_hits"] += 1
                    continue
                stats["cache_misses"] += 1
                if replay_only:
                    continue
                if stats["requested"] >= limits.requests:
                    stats["status"] = "REQUEST_LIMIT"
                    break
                stats["requested"] += 1
                for retry in range(limits.retries + 1):
                    reservation = request.input_reservation + request.config["generation"]["max_output_tokens"]
                    if stats["attempts"] >= limits.attempts:
                        stats["status"] = "ATTEMPT_LIMIT"
                        break
                    if stats["charged_token_reservation"] + reservation > limits.tokens:
                        stats["status"] = "TOKEN_LIMIT"
                        break
                    managed = isinstance(getattr(provider,"projects",None),Projects)
                    slot = project = None
                    auxiliary = False
                    if managed:
                        auxiliary = sample.text_id=="synthetic-smoke-v1" or bool(sample.sources) and all(
                            s["alert_id"] in {"SC_RTA:15929907","SC_RTA:15931405"} for s in sample.sources)
                        if store.campaign_full(request.key,auxiliary):
                            stats["status"] = "CAMPAIGN_LIMIT"
                            break
                        delay,slot,project = provider.choose_capacity(store,wall(),limits,request.input_reservation)
                    else:
                        delay = store.rate_delay(request.config["provider"],wall(),limits.rpm,limits.tpm,limits.rpd,
                                                 request.input_reservation)
                    if delay is None:
                        stats["status"] = "LOCAL_QUOTA_LIMIT"
                        break
                    if monotonic() + delay >= deadline:
                        stats["status"] = "DURATION_LIMIT"
                        break
                    if delay:
                        sleep(delay)
                    attempt = store.reserve(run_id, request, wall(), retry, reservation,slot,project,auxiliary)
                    stats["attempts"] += 1
                    stats["charged_token_reservation"] += reservation
                    t0 = monotonic()
                    response = provider.generate(request, min(limits.timeout, max(0.001, deadline-monotonic())))
                    t1 = monotonic()
                    reported = response.usage.get("total")
                    if type(reported) is int and reported > reservation:
                        stats["charged_token_reservation"] += reported-reservation
                    result = validate_response(response, request.view)
                    links = associate(sample, request.view, result.get("locations", ())) if result["status"] == "CANDIDATE" else []
                    record = {"response":asdict(response), "validation":result, "latency_seconds":t1-t0,
                              "validation_seconds":monotonic()-t1, "end_to_end_seconds":monotonic()-t0,
                              "estimated_cost_usd":0 if request.config["provider"] == "gemini" else None}
                    pause = max(86400,response.retry_after or 0) if response.outcome == "QUOTA_EXHAUSTED" else response.retry_after
                    store.finish_attempt(attempt, record, wall()+pause if pause else None, links)
                    if managed and response.outcome in {"AUTHENTICATION_FAILED","RATE_LIMITED","QUOTA_EXHAUSTED"}:
                        delay,next_slot,_ = provider.choose_capacity(store,wall(),limits,request.input_reservation)
                        if next_slot is not None and next_slot!=slot and retry<limits.retries:
                            stats["credential_switches"] = stats.get("credential_switches",0)+1
                            continue
                        if response.outcome=="RATE_LIMITED" and retry==limits.retries:
                            stats["status"]="RATE_LIMITED"
                            break
                    if result["status"] == "CANDIDATE":
                        stats["candidates"] += 1
                    fallback = getattr(provider, "try_auth_failover", None)
                    if (not managed and response.outcome == "AUTHENTICATION_FAILED" and retry < limits.retries
                            and stats["attempts"] < limits.attempts and fallback and fallback(response)):
                        stats["authentication_failovers"] = stats.get("authentication_failovers",0) + 1
                        continue
                    if response.outcome in PERMANENT:
                        stats["status"] = response.outcome
                        break
                    if not response.transient or retry == limits.retries:
                        break
                    backoff = max(response.retry_after or 0, 2 ** retry)
                    if monotonic() + backoff >= deadline:
                        stats["status"] = "DURATION_LIMIT"
                        break
                    sleep(backoff)
                if stats["status"] != "FINISHED":
                    break
        except KeyboardInterrupt:
            stats["status"] = "INTERRUPTED"
            raise
        except BaseException:
            stats["status"] = "ABORTED"
            raise
        finally:
            stats["elapsed_seconds"] = monotonic()-start
            store.final_run(run_id, wall(), stats)
    return stats
