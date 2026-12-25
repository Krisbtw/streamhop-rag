# Meridian Commerce Platform — Release Changelog

Last updated: 2026-10-15
Release cadence: Weekly minor/patch promotions every Tuesday (emergency hotfixes require VP Engineering + Staff SRE sign-off).

---

## v2.8.0 — 2026-10-13
**Owners:** Team Nova (Mei-Ling Zhou), Team Atlas (Priya Nair)
- **`atlas-search`:** Enabled hybrid scoring fusion (`RRF k=60`) combining Tantivy BM25 and dense cosine KNN backed by `valkey-hot-cache` (`TTL=300s`). Reduced zero-result catalog queries by `31%`.
- **`atlas-search`:** Added automatic fallback to BM25-only scoring if `embed-svc` p99 exceeds `800ms`.
- **`meridian-edge`:** Upgraded Envoy to `1.31.2` and added structured trace header `x-meridian-hop-id` across all downstream calls.

## v2.7.2 — 2026-10-02 (Hotfix)
**Owners:** Team Vega (Tomas Herrera)
- **Fixes `INC-2026-042`:** Raised `PROCESSOR_CB_FAILURE_THRESHOLD` from `2` to `5` consecutive `5xx`/timeout failures in `settlement-worker`.
- **Fixes `INC-2026-042`:** Added `+/-15%` jitter to the `60s` `HALF_OPEN` circuit breaker recovery window to eliminate synchronized failover flapping.
- **Fixes `INC-2026-042`:** Enforced reuse of canonical `idem:<tenant_id>:<key>` (from `redis-session-01`) as `X-Idempotency-Key` when failing over from `StripeConnect` to `AdyenRelay`.

## v2.7.0 — 2026-08-29
**Owners:** Team Sentinel (David Okafor)
- **Fixes `INC-2026-033`:** Enforced mandatory `24h` dual-key overlap publishing in `keyforge-auth` JWKS endpoints during HashiCorp Vault RS256 rotations (`secret/prod/keyforge/rs256`).
- **Fixes `INC-2026-033`:** Added pre-flight CI gate `verify_jwks_overlap` to runbook `RB-AUTH-07`.
- **Infra:** Promoted `eu-west-1` `keyforge-auth` nodes to active-active read validation.

## v2.6.2 — 2026-08-11 (Patch)
**Owners:** Team Pulse (Samira Haddad)
- **Follow-up to `INC-2026-021`:** Stabilized `replay_dlq.py --since-offset` to guarantee strict ordering per merchant tenant when draining `webhooks.dlq.v1`.
- **Observability:** Added Prometheus counter `notify_dlq_replayed_total`.

## v2.6.0 — 2026-08-04
**Owners:** Team Pulse (Samira Haddad), Team Orion (Elena Kowalski)
- **Fixes `INC-2026-021`:** Replaced synchronous in-loop webhook retries in `notify-dispatch` with isolated per-tenant exponential backoff queues (`webhooks.retry.*`) and capped per-attempt HTTP timeout at `2500ms`.
- **Fixes `INC-2026-021`:** Added alerting rule `kafka_consumer_stall_seconds > 120` targeting `#oncall-pulse`.
- **Deprecation:** Deprecated `LEGACY_DB_AUTH_ENABLED` static PostgreSQL credentials across `ledger-core` and `settlement-worker`. Full removal is scheduled for release **`v2.9.0`** (target date: `2026-12-08`).

## v2.5.1 — 2026-06-22 (Hotfix)
**Owners:** Team Orion (Elena Kowalski)
- **Fixes `INC-2026-014`:** Raised default `LEDGER_DB_POOL_MAX` in `ledger-core` from `20` to `40` and enabled `max_overflow=10` (still safely under the `250` PgBouncer transaction pool ceiling on `pg-ledger-primary`).
- **Fixes `INC-2026-014`:** Added partial B-tree index `idx_outbox_pending_created` on `outbox_events(status, created_at) WHERE status = 'pending'`, dropping outbox polling query latency from `~420ms` to `3.2ms` p95.
- **Observability:** Added `pg_pool_wait_ms` histogram and warning alert at `> 250ms` p95.

## v2.4.0 — 2026-05-12
**Owners:** Team Atlas (Priya Nair), Team Nova (Mei-Ling Zhou)
- **Cache Isolation:** Migrated `atlas-search` query caching from `redis-session-01` to dedicated **`valkey-hot-cache`** cluster (2 shards, `TTL=300s`) so catalog cache eviction never contends with checkout idempotency locks (`idem:<tenant_id>:<key>`).
- **Rate Limiting:** Raised default `meridian-edge` per-tenant API rate limit from `600 req/min` to `1200 req/min`.

## v2.3.0 — 2026-04-03
**Owners:** Team Vega (Tomas Herrera)
- **Settlement:** Added `AdyenRelay` as secondary failover payment processor behind `StripeConnect` inside `settlement-worker`.
- **Event Schema:** Migrated order authorization events from `orders.authorized.v2` to `orders.authorized.v3` (12 partitions, RF=3, retention `7d` on `kafka-orders-v3`).
