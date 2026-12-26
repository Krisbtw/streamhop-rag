"""Deterministic tests for LLMGateway and ProviderCircuitBreaker."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.schemas.events import LLMFailoverPayload
from app.schemas.query import CircuitState
from app.services.llm_gateway import LLMGateway, LLMGatewayError


class FakeClock:
    """Monotonic clock controllable by tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


def _make_settings(
    *,
    cb_failure_threshold: int = 3,
    cb_recovery_seconds: float = 60.0,
    llm_max_retries: int = 2,
    enable_chaos_testing: bool = True,
) -> Settings:
    return Settings(
        primary_llm_base_url="https://primary.test/v1",
        primary_llm_api_key=SecretStr("test-primary-key"),
        primary_llm_model="primary-model",
        fallback_llm_base_url="https://fallback.test/v1",
        fallback_llm_api_key=SecretStr("test-fallback-key"),
        fallback_llm_model="fallback-model",
        llm_timeout_seconds=5.0,
        llm_max_retries=llm_max_retries,
        cb_failure_threshold=cb_failure_threshold,
        cb_recovery_seconds=cb_recovery_seconds,
        enable_chaos_testing=enable_chaos_testing,
    )


def _ok_response(
    content: str,
    *,
    prompt_tokens: int = 12,
    completion_tokens: int = 6,
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def _make_gateway(
    handler: Callable[[httpx.Request], Any],
    *,
    settings: Settings | None = None,
    clock: FakeClock | None = None,
    sleep_delays: list[float] | None = None,
) -> tuple[LLMGateway, httpx.AsyncClient]:
    async def _sleep(delay: float) -> None:
        if sleep_delays is not None:
            sleep_delays.append(delay)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = LLMGateway(
        settings=settings or _make_settings(),
        http_client=client,
        clock=clock or FakeClock(),
        sleep_fn=_sleep,
        backoff_base_seconds=0.1,
        backoff_max_seconds=1.0,
    )
    return gateway, client


@pytest.mark.asyncio
async def test_closed_to_open_on_3_consecutive_429_and_failover() -> None:
    calls = {"primary": 0, "fallback": 0}
    failovers: list[LLMFailoverPayload] = []
    sleep_delays: list[float] = []
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.test":
            calls["primary"] += 1
            return httpx.Response(429, text="rate limited")
        calls["fallback"] += 1
        return _ok_response(f"fallback-{calls['fallback']}")

    gw, client = _make_gateway(handler, clock=clock, sleep_delays=sleep_delays)
    async with client:
        for idx in range(1, 4):
            resp = await gw.complete(
                [{"role": "user", "content": "hi"}],
                on_failover=failovers.append,
            )
            assert resp.provider == "fallback"
            assert resp.model == "fallback-model"
            assert resp.failover_occurred is True
            assert resp.content == f"fallback-{idx}"
            assert resp.failover_event is not None

        # 3 requests x (1 initial + 2 retries) = 9 primary calls, 6 backoff sleeps.
        assert calls["primary"] == 9
        assert len(sleep_delays) == 6
        assert failovers[0].circuit_state is CircuitState.CLOSED
        assert failovers[1].circuit_state is CircuitState.CLOSED
        assert failovers[2].circuit_state is CircuitState.OPEN
        assert all(not evt.simulated for evt in failovers)

        statuses = await gw.get_status()
        assert statuses["primary"].state is CircuitState.OPEN
        assert statuses["primary"].consecutive_failures == 3
        assert statuses["primary"].retry_after_seconds == 60.0
        assert statuses["fallback"].state is CircuitState.CLOSED

        # 4th request while OPEN must bypass primary completely.
        clock.advance(10.0)
        resp4 = await gw.complete(
            [{"role": "user", "content": "hi again"}],
            on_failover=failovers.append,
        )
        assert calls["primary"] == 9
        assert calls["fallback"] == 4
        assert resp4.provider == "fallback"
        assert failovers[3].circuit_state is CircuitState.OPEN
        assert "retry_after=50.0s" in failovers[3].reason


@pytest.mark.asyncio
async def test_closed_to_open_on_3_consecutive_timeouts() -> None:
    calls = {"primary": 0, "fallback": 0}
    failovers: list[LLMFailoverPayload] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.test":
            calls["primary"] += 1
            raise httpx.ReadTimeout("timed out", request=request)
        calls["fallback"] += 1
        return _ok_response("fallback-ok")

    settings = _make_settings(llm_max_retries=1)
    gw, client = _make_gateway(handler, settings=settings)
    async with client:
        for _ in range(3):
            resp = await gw.complete(
                [{"role": "user", "content": "ping"}],
                on_failover=failovers.append,
            )
            assert resp.provider == "fallback"

        assert calls["primary"] == 6
        assert calls["fallback"] == 3
        assert (await gw.get_status())["primary"].state is CircuitState.OPEN
        assert "Timeout" in failovers[-1].reason


@pytest.mark.asyncio
async def test_half_open_recovery_after_recovery_seconds() -> None:
    primary_should_fail = True
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.test":
            if primary_should_fail:
                return httpx.Response(503, text="upstream down")
            return _ok_response("primary-recovered")
        return _ok_response("fallback-ok")

    settings = _make_settings(llm_max_retries=0, cb_recovery_seconds=30.0)
    gw, client = _make_gateway(handler, settings=settings, clock=clock)
    async with client:
        for _ in range(3):
            await gw.complete([{"role": "user", "content": "hi"}])
        assert (await gw.get_status())["primary"].state is CircuitState.OPEN

        primary_should_fail = False
        clock.advance(30.0)

        resp = await gw.complete([{"role": "user", "content": "probe"}])
        assert resp.provider == "primary"
        assert resp.content == "primary-recovered"
        assert resp.failover_occurred is False

        status = (await gw.get_status())["primary"]
        assert status.state is CircuitState.CLOSED
        assert status.consecutive_failures == 0
        assert status.opened_at is None


@pytest.mark.asyncio
async def test_half_open_single_probe_concurrency_guard() -> None:
    clock = FakeClock()
    primary_calls = 0
    probe_started = asyncio.Event()
    allow_probe_finish = asyncio.Event()
    failovers: list[LLMFailoverPayload] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal primary_calls
        if request.url.host == "primary.test":
            primary_calls += 1
            if primary_calls <= 3:
                return httpx.Response(429, text="rate limit")
            probe_started.set()
            await allow_probe_finish.wait()
            return _ok_response("probe-winner")
        return _ok_response("fallback-while-probing")

    settings = _make_settings(llm_max_retries=0, cb_recovery_seconds=10.0)
    gw, client = _make_gateway(handler, settings=settings, clock=clock)
    async with client:
        for _ in range(3):
            await gw.complete([{"role": "user", "content": "trip"}])
        assert (await gw.get_status())["primary"].state is CircuitState.OPEN

        clock.advance(10.0)

        probe_task = asyncio.create_task(
            gw.complete([{"role": "user", "content": "probe"}])
        )
        await probe_started.wait()

        # While probe is in flight, a concurrent request must NOT hit primary.
        concurrent_resp = await gw.complete(
            [{"role": "user", "content": "concurrent"}],
            on_failover=failovers.append,
        )
        assert primary_calls == 4
        assert concurrent_resp.provider == "fallback"
        assert concurrent_resp.failover_occurred is True
        assert failovers[0].circuit_state is CircuitState.HALF_OPEN

        allow_probe_finish.set()
        probe_resp = await probe_task
        assert probe_resp.provider == "primary"
        assert probe_resp.content == "probe-winner"
        assert (await gw.get_status())["primary"].state is CircuitState.CLOSED


@pytest.mark.asyncio
async def test_half_open_reopens_on_failed_probe() -> None:
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.test":
            return httpx.Response(502, text="bad gateway")
        return _ok_response("fallback-ok")

    settings = _make_settings(llm_max_retries=0, cb_recovery_seconds=20.0)
    gw, client = _make_gateway(handler, settings=settings, clock=clock)
    async with client:
        for _ in range(3):
            await gw.complete([{"role": "user", "content": "trip"}])
        assert (await gw.get_status())["primary"].state is CircuitState.OPEN

        clock.advance(25.0)
        resp = await gw.complete([{"role": "user", "content": "probe-fail"}])
        assert resp.provider == "fallback"

        status = (await gw.get_status())["primary"]
        assert status.state is CircuitState.OPEN
        assert status.retry_after_seconds == 20.0
        assert status.consecutive_failures == 4


@pytest.mark.asyncio
async def test_simulate_primary_failure_chaos_enabled_vs_disabled() -> None:
    primary_calls = 0
    failovers: list[LLMFailoverPayload] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal primary_calls
        if request.url.host == "primary.test":
            primary_calls += 1
            return _ok_response("primary-ok")
        return _ok_response("fallback-chaos")

    # Enabled: fails over deterministically without touching or poisoning primary.
    gw_on, client_on = _make_gateway(
        handler, settings=_make_settings(enable_chaos_testing=True)
    )
    async with client_on:
        resp = await gw_on.complete(
            [{"role": "user", "content": "chaos"}],
            simulate_primary_failure=True,
            on_failover=failovers.append,
        )
        assert resp.provider == "fallback"
        assert resp.failover_occurred is True
        assert primary_calls == 0
        assert len(failovers) == 1
        assert failovers[0].simulated is True
        assert (await gw_on.get_status())["primary"].state is CircuitState.CLOSED
        assert (await gw_on.get_status())["primary"].consecutive_failures == 0

    # Disabled: ignores simulate flag and uses primary normally.
    failovers.clear()
    gw_off, client_off = _make_gateway(
        handler, settings=_make_settings(enable_chaos_testing=False)
    )
    async with client_off:
        resp = await gw_off.complete(
            [{"role": "user", "content": "chaos-disabled"}],
            simulate_primary_failure=True,
            on_failover=failovers.append,
        )
        assert resp.provider == "primary"
        assert resp.failover_occurred is False
        assert primary_calls == 1
        assert failovers == []


@pytest.mark.asyncio
async def test_400_client_error_does_not_trip_breaker() -> None:
    primary_calls = 0
    fallback_calls = 0
    failovers: list[LLMFailoverPayload] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal primary_calls, fallback_calls
        if request.url.host == "primary.test":
            primary_calls += 1
            return httpx.Response(400, text="invalid payload")
        fallback_calls += 1
        return _ok_response("should-not-happen")

    gw, client = _make_gateway(handler)
    async with client:
        with pytest.raises(LLMGatewayError) as exc_info:
            await gw.complete(
                [{"role": "user", "content": "bad"}],
                on_failover=failovers.append,
            )

        assert exc_info.value.status_code == 400
        assert primary_calls == 1
        assert fallback_calls == 0
        assert failovers == []

        status = (await gw.get_status())["primary"]
        assert status.state is CircuitState.CLOSED
        assert status.consecutive_failures == 0
        assert status.total_failures == 0


@pytest.mark.asyncio
async def test_complete_json_parses_fenced_and_rejects_invalid_json() -> None:
    responses = [
        _ok_response('```json\n{"route": "multi_hop", "reason": "two hops"}\n```'),
        _ok_response("not valid json"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["response_format"] == {"type": "json_object"}
        return responses.pop(0)

    gw, client = _make_gateway(handler)
    async with client:
        parsed, resp = await gw.complete_json([{"role": "user", "content": "classify"}])
        assert parsed == {"route": "multi_hop", "reason": "two hops"}
        assert resp.usage.total_tokens == 18

        with pytest.raises(LLMGatewayError, match="invalid JSON"):
            await gw.complete_json([{"role": "user", "content": "bad"}])


@pytest.mark.asyncio
async def test_reasoning_model_enforces_max_tokens_floor_1500() -> None:
    seen_max_tokens: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen_max_tokens.append(payload["max_tokens"])
        return _ok_response('{"ok": true}')

    for model_name, requested, expected in (
        ("openai/gpt-oss-120b", 160, 1500),
        ("qwen/qwen3-32b", 300, 1500),
        ("openai/gpt-oss-120b", 2200, 2200),
        ("gemini-3.5-flash-lite", 160, 160),
    ):
        seen_max_tokens.clear()
        settings = _make_settings().model_copy(update={"primary_llm_model": model_name})
        gw, client = _make_gateway(handler, settings=settings)
        async with client:
            await gw.complete_json([{"role": "user", "content": "hi"}], max_tokens=requested)
        assert seen_max_tokens == [expected], f"{model_name} {requested} -> {seen_max_tokens}"


@pytest.mark.asyncio
async def test_complete_json_retries_without_response_format_on_json_validate_failed() -> None:
    seen_response_formats: list[dict[str, Any] | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen_response_formats.append(payload.get("response_format"))
        if len(seen_response_formats) == 1:
            return httpx.Response(
                400,
                json={"error": {"code": "json_validate_failed", "message": "failed to validate"}},
            )
        return _ok_response(
            'Sure, here is the result:\n{"route": "multi_hop", "reason": "chained"}\nDone.'
        )

    settings = _make_settings(llm_max_retries=0)
    gw, client = _make_gateway(handler, settings=settings)
    async with client:
        parsed, resp = await gw.complete_json([{"role": "user", "content": "classify"}])
        assert seen_response_formats == [{"type": "json_object"}, None]
        assert parsed == {"route": "multi_hop", "reason": "chained"}
        assert resp.provider == "primary"
        assert resp.failover_occurred is False
        status = (await gw.get_status())["primary"]
        assert status.state is CircuitState.CLOSED
        assert status.consecutive_failures == 0
        assert status.total_failures == 0


@pytest.mark.asyncio
async def test_complete_json_double_json_validate_failed_raises_without_tripping() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, text='{"error":{"code":"json_validate_failed"}}')

    settings = _make_settings(llm_max_retries=0)
    gw, client = _make_gateway(handler, settings=settings)
    async with client:
        with pytest.raises(LLMGatewayError) as exc_info:
            await gw.complete_json([{"role": "user", "content": "classify"}])
        assert exc_info.value.status_code == 400
        assert calls == 2
        assert (await gw.get_status())["primary"].state is CircuitState.CLOSED
