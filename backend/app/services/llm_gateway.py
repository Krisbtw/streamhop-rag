"""Resilient async LLM gateway with per-provider Circuit Breaker, backoff, and chaos failover."""

from __future__ import annotations

import asyncio
import inspect
import json
import random
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.logging_config import get_logger
from app.schemas.events import LLMFailoverPayload
from app.schemas.query import CircuitBreakerStatus, CircuitState

logger = get_logger(__name__)

_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_PROVIDER_FAILOVER_STATUS_CODES = frozenset({401, 402, 403, 404})
_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_REASONING_MODEL_MARKERS = ("gpt-oss", "qwen3")
_REASONING_MIN_MAX_TOKENS = 1500

FailoverCallback = Callable[[LLMFailoverPayload], Awaitable[None] | None]


class LLMGatewayError(Exception):
    """Base exception raised when the LLM gateway cannot fulfill a request."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


class _ProviderCallError(LLMGatewayError):
    """Internal error indicating a provider failure eligible for failover/breaker tracking."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code)
        self.retryable = retryable
        self.retry_after = retry_after


class _ProviderClientError(LLMGatewayError):
    """Internal error for 4xx client payload errors that should not trip the circuit breaker."""


class _JSONValidationFailedError(_ProviderClientError):
    """Raised on HTTP 400 json_validate_failed so we retry once without response_format."""


class LLMUsage(BaseModel):
    """Token usage accounting returned by an LLM call."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class LLMResponse(BaseModel):
    """Normalized response returned by LLMGateway.complete()."""

    content: str
    provider: str
    model: str
    latency_ms: float = Field(ge=0.0)
    usage: LLMUsage = Field(default_factory=LLMUsage)
    failover_occurred: bool = False
    failover_event: LLMFailoverPayload | None = None
    finish_reason: str | None = None


@dataclass(frozen=True)
class ProviderConfig:
    """Resolved connection parameters for one OpenAI-compatible LLM provider."""

    name: str
    base_url: str
    api_key: str
    model: str


class ProviderCircuitBreaker:
    """Async-safe Circuit Breaker (CLOSED -> OPEN -> HALF_OPEN) with single-probe guard."""

    def __init__(
        self,
        *,
        provider: str,
        model: str,
        failure_threshold: int,
        recovery_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._provider = provider
        self._model = model
        self._failure_threshold = failure_threshold
        self._recovery_seconds = recovery_seconds
        self._clock = clock
        self._lock = asyncio.Lock()

        self._state: CircuitState = CircuitState.CLOSED
        self._consecutive_failures: int = 0
        self._opened_at: float | None = None
        self._half_open_probe_in_flight: bool = False
        self._last_error: str | None = None
        self._total_requests: int = 0
        self._total_failures: int = 0
        self._total_failovers: int = 0

    async def acquire(self) -> tuple[bool, bool]:
        """Attempt to acquire permission to call this provider.

        Returns:
            (allowed, is_half_open_probe):
            - allowed=True if the caller may invoke the provider.
            - is_half_open_probe=True if this caller holds the single HALF_OPEN probe lock.
        """
        async with self._lock:
            now = self._clock()
            if self._state is CircuitState.CLOSED:
                self._total_requests += 1
                return True, False

            if self._state is CircuitState.OPEN:
                elapsed = now - (self._opened_at or 0.0)
                if elapsed < self._recovery_seconds:
                    return False, False
                self._state = CircuitState.HALF_OPEN
                self._half_open_probe_in_flight = True
                self._total_requests += 1
                logger.info(
                    "circuit_breaker_half_open",
                    provider=self._provider,
                    model=self._model,
                )
                return True, True

            # HALF_OPEN: prevent thundering herd by allowing only one probe at a time.
            if self._half_open_probe_in_flight:
                return False, False

            self._half_open_probe_in_flight = True
            self._total_requests += 1
            return True, True

    async def record_success(self) -> CircuitState:
        """Record a successful call and close the circuit."""
        async with self._lock:
            prev_state = self._state
            self._state = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_probe_in_flight = False
            self._last_error = None
            if prev_state is not CircuitState.CLOSED:
                logger.info(
                    "circuit_breaker_closed",
                    provider=self._provider,
                    model=self._model,
                    previous_state=prev_state.value,
                )
            return self._state

    async def record_failure(self, error_message: str) -> CircuitState:
        """Record a provider failure and transition to OPEN if threshold is reached."""
        async with self._lock:
            self._total_failures += 1
            self._consecutive_failures += 1
            self._last_error = error_message[:300]

            if self._state is CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._half_open_probe_in_flight = False
                logger.warning(
                    "circuit_breaker_reopened",
                    provider=self._provider,
                    model=self._model,
                    reason=self._last_error,
                )
                return self._state

            if self._consecutive_failures >= self._failure_threshold:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._half_open_probe_in_flight = False
                logger.warning(
                    "circuit_breaker_opened",
                    provider=self._provider,
                    model=self._model,
                    consecutive_failures=self._consecutive_failures,
                    recovery_seconds=self._recovery_seconds,
                    reason=self._last_error,
                )
            return self._state

    async def release_probe(self) -> None:
        """Release the HALF_OPEN probe slot without tripping if a request was cancelled or 400."""
        async with self._lock:
            if self._state is CircuitState.HALF_OPEN:
                self._half_open_probe_in_flight = False

    async def record_failover(self) -> None:
        """Increment the failover counter for telemetry."""
        async with self._lock:
            self._total_failovers += 1

    async def reset(self) -> None:
        """Reset circuit breaker state back to CLOSED."""
        async with self._lock:
            self._state = CircuitState.CLOSED
            self._consecutive_failures = 0
            self._opened_at = None
            self._half_open_probe_in_flight = False
            self._last_error = None

    async def status(self) -> CircuitBreakerStatus:
        """Return a thread-safe snapshot matching CircuitBreakerStatus schema."""
        async with self._lock:
            retry_after: float | None = None
            if self._state is CircuitState.OPEN and self._opened_at is not None:
                remaining = self._recovery_seconds - (self._clock() - self._opened_at)
                retry_after = round(max(0.0, remaining), 3)

            return CircuitBreakerStatus(
                provider=self._provider,
                model=self._model,
                state=self._state,
                consecutive_failures=self._consecutive_failures,
                failure_threshold=self._failure_threshold,
                recovery_seconds=self._recovery_seconds,
                opened_at=self._opened_at,
                retry_after_seconds=retry_after,
                last_error=self._last_error,
                total_requests=self._total_requests,
                total_failures=self._total_failures,
                total_failovers=self._total_failovers,
            )


class LLMGateway:
    """OpenAI-compatible async LLM router with exponential backoff, Circuit Breaker, and failover."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        backoff_base_seconds: float = 0.5,
        backoff_max_seconds: float = 5.0,
    ) -> None:
        self._settings = settings or get_settings()
        self._clock = clock
        self._sleep = sleep_fn
        self._backoff_base = backoff_base_seconds
        self._backoff_max = backoff_max_seconds

        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(self._settings.llm_timeout_seconds),
        )

        self._primary = ProviderConfig(
            name="primary",
            base_url=self._settings.primary_llm_base_url,
            api_key=self._settings.primary_llm_api_key.get_secret_value(),
            model=self._settings.primary_llm_model,
        )
        self._fallback = ProviderConfig(
            name="fallback",
            base_url=self._settings.fallback_llm_base_url,
            api_key=self._settings.fallback_llm_api_key.get_secret_value(),
            model=self._settings.fallback_llm_model,
        )

        self._breakers: dict[str, ProviderCircuitBreaker] = {
            "primary": ProviderCircuitBreaker(
                provider="primary",
                model=self._primary.model,
                failure_threshold=self._settings.cb_failure_threshold,
                recovery_seconds=self._settings.cb_recovery_seconds,
                clock=clock,
            ),
            "fallback": ProviderCircuitBreaker(
                provider="fallback",
                model=self._fallback.model,
                failure_threshold=self._settings.cb_failure_threshold,
                recovery_seconds=self._settings.cb_recovery_seconds,
                clock=clock,
            ),
        }

    async def aclose(self) -> None:
        """Close the underlying AsyncClient if owned by this gateway."""
        if self._owns_client:
            await self._client.aclose()

    async def get_status(self) -> dict[str, CircuitBreakerStatus]:
        """Return live circuit breaker status for primary and fallback providers."""
        return {
            name: await breaker.status()
            for name, breaker in self._breakers.items()
        }

    async def reset_breakers(self) -> None:
        """Reset all provider circuit breakers to CLOSED."""
        for breaker in self._breakers.values():
            await breaker.reset()

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> LLMResponse:
        """Execute a chat completion with retries on Primary and automatic failover to Fallback."""
        primary_cb = self._breakers["primary"]
        failover_payload: LLMFailoverPayload | None = None

        # 1. Deterministic chaos testing path (does not poison primary for unrelated requests).
        if simulate_primary_failure:
            if self._settings.enable_chaos_testing:
                await primary_cb.record_failover()
                failover_payload = LLMFailoverPayload(
                    from_provider=self._primary.name,
                    to_provider=self._fallback.name,
                    from_model=self._primary.model,
                    to_model=self._fallback.model,
                    circuit_state=CircuitState.OPEN,
                    reason="Simulated primary provider failure (chaos testing)",
                    simulated=True,
                )
                await self._emit_failover(failover_payload, on_failover)
                return await self._execute_fallback(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    failover_payload=failover_payload,
                )
            logger.warning("chaos_testing_disabled_ignoring_simulate_flag")

        # 2. Primary provider path guarded by Circuit Breaker.
        allowed, is_probe = await primary_cb.acquire()
        if allowed:
            try:
                response = await self._call_provider_with_retries(
                    provider=self._primary,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                )
                await primary_cb.record_success()
                return response
            except asyncio.CancelledError:
                if is_probe:
                    await primary_cb.release_probe()
                raise
            except _ProviderClientError:
                if is_probe:
                    await primary_cb.release_probe()
                raise
            except _ProviderCallError as exc:
                new_state = await primary_cb.record_failure(str(exc))
                await primary_cb.record_failover()
                failover_payload = LLMFailoverPayload(
                    from_provider=self._primary.name,
                    to_provider=self._fallback.name,
                    from_model=self._primary.model,
                    to_model=self._fallback.model,
                    circuit_state=new_state,
                    reason=str(exc),
                    simulated=False,
                )
                await self._emit_failover(failover_payload, on_failover)
        else:
            status = await primary_cb.status()
            await primary_cb.record_failover()
            reason = (
                f"Primary circuit is {status.state.value} "
                f"(retry_after={status.retry_after_seconds or 0.0:.1f}s)"
            )
            failover_payload = LLMFailoverPayload(
                from_provider=self._primary.name,
                to_provider=self._fallback.name,
                from_model=self._primary.model,
                to_model=self._fallback.model,
                circuit_state=status.state,
                reason=reason,
                simulated=False,
            )
            await self._emit_failover(failover_payload, on_failover)

        # 3. Fallback provider path.
        return await self._execute_fallback(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            failover_payload=failover_payload,
        )

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        simulate_primary_failure: bool = False,
        on_failover: FailoverCallback | None = None,
    ) -> tuple[dict[str, Any], LLMResponse]:
        """Execute a completion expecting a JSON object and parse it safely."""
        response = await self.complete(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
            simulate_primary_failure=simulate_primary_failure,
            on_failover=on_failover,
        )
        parsed = _extract_json_object(response.content, provider=response.provider)
        return parsed, response

    async def _execute_fallback(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        response_format: dict[str, Any] | None,
        failover_payload: LLMFailoverPayload | None,
    ) -> LLMResponse:
        fallback_cb = self._breakers["fallback"]
        allowed, is_probe = await fallback_cb.acquire()
        if not allowed:
            status = await fallback_cb.status()
            raise LLMGatewayError(
                f"Fallback circuit is {status.state.value}; no healthy LLM providers available",
                provider=self._fallback.name,
            )

        try:
            response = await self._call_provider_with_retries(
                provider=self._fallback,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
            )
            await fallback_cb.record_success()
            return response.model_copy(
                update={
                    "failover_occurred": True,
                    "failover_event": failover_payload,
                }
            )
        except asyncio.CancelledError:
            if is_probe:
                await fallback_cb.release_probe()
            raise
        except _ProviderClientError:
            if is_probe:
                await fallback_cb.release_probe()
            raise
        except _ProviderCallError as exc:
            await fallback_cb.record_failure(str(exc))
            raise LLMGatewayError(
                f"Fallback provider '{self._fallback.model}' failed after primary failover: {exc}",
                provider=self._fallback.name,
                status_code=exc.status_code,
            ) from exc

    async def _call_provider_with_retries(
        self,
        *,
        provider: ProviderConfig,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        response_format: dict[str, Any] | None,
    ) -> LLMResponse:
        if not provider.api_key and not _is_local_url(provider.base_url):
            raise _ProviderCallError(
                f"API key not configured for {provider.name} provider ({provider.model})",
                provider=provider.name,
                retryable=False,
            )

        max_attempts = 1 + self._settings.llm_max_retries
        last_exc: _ProviderCallError | None = None
        active_response_format = response_format
        json_format_retried = False

        for attempt in range(max_attempts):
            while True:
                try:
                    return await self._call_provider_once(
                        provider=provider,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        response_format=active_response_format,
                    )
                except _JSONValidationFailedError as exc:
                    if json_format_retried or active_response_format is None:
                        raise _ProviderClientError(
                            str(exc),
                            provider=provider.name,
                            status_code=exc.status_code,
                        ) from exc
                    json_format_retried = True
                    active_response_format = None
                    logger.warning(
                        "llm_json_validate_retry_without_response_format",
                        provider=provider.name,
                        model=provider.model,
                        reason=str(exc),
                    )
                    continue
                except _ProviderCallError as exc:
                    last_exc = exc
                    if not exc.retryable or attempt >= max_attempts - 1:
                        raise

                    delay = self._compute_backoff(attempt, exc.retry_after)
                    logger.warning(
                        "llm_retry_scheduled",
                        provider=provider.name,
                        model=provider.model,
                        attempt=attempt + 1,
                        max_attempts=max_attempts,
                        delay_seconds=round(delay, 3),
                        status_code=exc.status_code,
                        reason=str(exc),
                    )
                    await self._sleep(delay)
                    break

        assert last_exc is not None
        raise last_exc

    async def _call_provider_once(
        self,
        *,
        provider: ProviderConfig,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int | None,
        response_format: dict[str, Any] | None,
    ) -> LLMResponse:
        url = f"{provider.base_url}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"

        payload: dict[str, Any] = {
            "model": provider.model,
            "messages": messages,
            "temperature": temperature,
        }
        effective_max_tokens = _effective_max_tokens(provider.model, max_tokens)
        if effective_max_tokens is not None:
            payload["max_tokens"] = effective_max_tokens
        if response_format is not None:
            payload["response_format"] = response_format

        started = self._clock()
        try:
            resp = await self._client.post(
                url,
                headers=headers,
                json=payload,
                timeout=self._settings.llm_timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise _ProviderCallError(
                f"Timeout after {self._settings.llm_timeout_seconds}s calling {provider.name}",
                provider=provider.name,
                retryable=True,
            ) from exc
        except httpx.TransportError as exc:
            raise _ProviderCallError(
                f"Transport error calling {provider.name}: {exc}",
                provider=provider.name,
                retryable=True,
            ) from exc

        latency_ms = round((self._clock() - started) * 1000.0, 2)

        if resp.status_code in _RETRYABLE_STATUS_CODES:
            retry_after = _parse_retry_after(resp.headers.get("retry-after"))
            raise _ProviderCallError(
                f"HTTP {resp.status_code} from {provider.name}: {_safe_error_excerpt(resp)}",
                provider=provider.name,
                status_code=resp.status_code,
                retryable=True,
                retry_after=retry_after,
            )

        if resp.status_code in _PROVIDER_FAILOVER_STATUS_CODES:
            raise _ProviderCallError(
                f"HTTP {resp.status_code} from {provider.name}: {_safe_error_excerpt(resp)}",
                provider=provider.name,
                status_code=resp.status_code,
                retryable=False,
            )

        if resp.status_code >= 400:
            excerpt = _safe_error_excerpt(resp)
            if (
                resp.status_code == 400
                and response_format is not None
                and "json_validate_failed" in excerpt.lower()
            ):
                raise _JSONValidationFailedError(
                    f"Client HTTP 400 json_validate_failed from {provider.name}: {excerpt}",
                    provider=provider.name,
                    status_code=resp.status_code,
                )
            raise _ProviderClientError(
                f"Client HTTP {resp.status_code} from {provider.name}: {excerpt}",
                provider=provider.name,
                status_code=resp.status_code,
            )

        try:
            body = resp.json()
            choices = body["choices"]
            if not choices:
                raise KeyError("empty choices")
            first_choice = choices[0]
            content = first_choice["message"]["content"]
            if content is None:
                content = ""
            finish_reason = first_choice.get("finish_reason")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise _ProviderCallError(
                f"Malformed JSON payload from {provider.name}: {exc}",
                provider=provider.name,
                status_code=resp.status_code,
                retryable=False,
            ) from exc

        usage = _extract_usage(body.get("usage"), messages=messages, content=content)

        logger.info(
            "llm_completion_ok",
            provider=provider.name,
            model=provider.model,
            latency_ms=latency_ms,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
        )

        return LLMResponse(
            content=str(content),
            provider=provider.name,
            model=provider.model,
            latency_ms=latency_ms,
            usage=usage,
            failover_occurred=False,
            finish_reason=finish_reason,
        )

    def _compute_backoff(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(max(0.0, retry_after), self._backoff_max)
        base = self._backoff_base * (2**attempt)
        jitter = random.uniform(0.0, base * 0.25)
        return min(base + jitter, self._backoff_max)

    @staticmethod
    async def _emit_failover(
        payload: LLMFailoverPayload,
        callback: FailoverCallback | None,
    ) -> None:
        logger.warning(
            "llm_failover_triggered",
            from_provider=payload.from_provider,
            to_provider=payload.to_provider,
            from_model=payload.from_model,
            to_model=payload.to_model,
            circuit_state=payload.circuit_state.value,
            simulated=payload.simulated,
            reason=payload.reason,
        )
        if callback is None:
            return
        result = callback(payload)
        if inspect.isawaitable(result):
            await result


def _effective_max_tokens(model: str, max_tokens: int | None) -> int | None:
    if max_tokens is None:
        return None
    lowered = model.lower()
    if any(marker in lowered for marker in _REASONING_MODEL_MARKERS):
        return max(max_tokens, _REASONING_MIN_MAX_TOKENS)
    return max_tokens


def _extract_json_object(raw_content: str, *, provider: str) -> dict[str, Any]:
    cleaned = _JSON_FENCE_RE.sub("", raw_content.strip()).strip()
    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as first_exc:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if 0 <= start < end:
            try:
                parsed = json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError as exc:
                raise LLMGatewayError(
                    f"LLM returned invalid JSON: {exc}",
                    provider=provider,
                ) from exc
        else:
            raise LLMGatewayError(
                f"LLM returned invalid JSON: {first_exc}",
                provider=provider,
            ) from first_exc

    if not isinstance(parsed, dict):
        raise LLMGatewayError(
            f"Expected JSON object from LLM, got {type(parsed).__name__}",
            provider=provider,
        )
    return parsed


def _is_local_url(url: str) -> bool:
    lowered = url.lower()
    return (
        "localhost" in lowered
        or "127.0.0.1" in lowered
        or "host.docker.internal" in lowered
        or "ollama" in lowered
    )


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        return float(header_value.strip())
    except ValueError:
        return None


def _safe_error_excerpt(response: httpx.Response) -> str:
    try:
        text = response.text.strip().replace("\n", " ")
    except Exception:
        return "<unreadable body>"
    return text[:200] if text else "<empty body>"


def _extract_usage(
    raw_usage: Any,
    *,
    messages: list[dict[str, str]],
    content: str,
) -> LLMUsage:
    if isinstance(raw_usage, dict):
        prompt_tokens = int(raw_usage.get("prompt_tokens") or 0)
        completion_tokens = int(raw_usage.get("completion_tokens") or 0)
        total_tokens = int(raw_usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        if total_tokens > 0:
            return LLMUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
            )

    # Fallback heuristic (~4 chars/token) when an OpenAI-compatible proxy omits usage.
    prompt_chars = sum(len(m.get("content", "")) for m in messages)
    est_prompt = max(1, prompt_chars // 4)
    est_completion = max(1, len(content) // 4) if content else 0
    return LLMUsage(
        prompt_tokens=est_prompt,
        completion_tokens=est_completion,
        total_tokens=est_prompt + est_completion,
    )