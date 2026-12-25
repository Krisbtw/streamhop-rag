# Meridian Commerce Platform — Production Incident Log

Last updated: 2026-10-15
Severity scale: `SEV-1` (revenue/checkout outage), `SEV-2` (degraded core path or high error rate), `SEV-3` (minor/partial impact)

---

## INC-2026-014 — Checkout HTTP 503 Storm & Connection Pool Exhaustion
- **Date:** 2026-06-18, 14:12 UTC – 14:49 UTC (Duration: `37 min`)
- **Severity:** `SEV-1`
- **Impacted Service:** `ledger-core` (cascading `EDGE_LEDGER_EXHAUSTED` HTTP `503` responses from `meridian-edge`)
- **Owning Team / Incident Commander:** Team Orion / Elena Kowalski
- **Symptoms:** Checkout success rate dropped from `99.96%` to `78.4%`. `meridian-edge` logged `41,820` occurrences of `EDGE_LEDGER_EXHAUSTED`. Prometheus showed `pg-ledger-primary` CPU at only `34%`, while `ledger-core` worker threads blocked on SQLAlchemy pool acquisition timeouts after `1500ms`.
- **Root Cause:** Following a flash-sale traffic spike (3.4x baseline RPS), each `ledger-core` pod exhausted its local pool cap (`LEDGER_DB_POOL_MAX=20`, `max_overflow=0`). Furthermore, a missing composite index on `outbox_events(status, created_at)` caused outbox polling queries to hold connections for `~420ms` each instead of `<5ms`.
- **Mitigation:** Scaled `ledger-core` replicas from `8` to `18` and temporarily raised `LEDGER_DB_POOL_MAX` to `35` via emergency ConfigMap patch at 14:38 UTC.
- **Permanent Fix:** Shipped in release **`v2.5.1`** (`LEDGER_DB_POOL_MAX` raised permanently to `40`, `max_overflow=10`, and added partial B-tree index `idx_outbox_pending_created`). Also introduced `pg_pool_wait_ms` SLO alert.

---

## INC-2026-021 — Silent Webhook Delivery Stall & DLQ Surge
- **Date:** 2026-07-29, 09:05 UTC – 10:18 UTC (Duration: `73 min`)
- **Severity:** `SEV-2`
- **Impacted Service:** `notify-dispatch` and downstream merchant webhook endpoints
- **Owning Team / Incident Commander:** Team Pulse / Samira Haddad
- **Symptoms:** Consumer lag on `orders.authorized.v3` for consumer group `notify-dispatch-prod` climbed to `184,000` messages. `webhooks.dlq.v1` grew by `29,410` records. No `SEV-1` page fired immediately because `/healthz` continued returning HTTP `200`.
- **Root Cause:** A single enterprise merchant endpoint began returning HTTP `429 Too Many Requests` with `Retry-After: 300`. `notify-dispatch` executed retries synchronously inside the main Kafka poll loop, blocking offset commits for every tenant sharing those 3 partitions.
- **Mitigation:** Paused delivery for tenant `mch_88412` and restarted `notify-dispatch` pods at 09:52 UTC to drain non-blocked partitions; replayed `webhooks.dlq.v1` after recovery.
- **Permanent Fix:** Shipped in release **`v2.6.0`** (isolated per-tenant retry queues using exponential backoff, capped synchronous timeout at `2500ms`, and added `kafka_consumer_stall_seconds > 120` alert). Note: replay script `replay_dlq.py --since-offset` was also stabilized in **`v2.6.2`**.

---

## INC-2026-033 — Auth Token Validation Outage During JWKS Rotation
- **Date:** 2026-08-22, 18:01 UTC – 18:19 UTC (Duration: `18 min`)
- **Severity:** `SEV-1`
- **Impacted Service:** `keyforge-auth` and `meridian-edge`
- **Owning Team / Incident Commander:** Team Sentinel / David Okafor
- **Symptoms:** Immediately after a scheduled Vault rotation (`secret/prod/keyforge/rs256`), `meridian-edge` rejected `62%` of valid bearer tokens with HTTP `401` (`JWKS_KID_UNKNOWN`).
- **Root Cause:** `keyforge-auth` rotated the signing key ID (`kid`) atomically without retaining the previous public key in the JWKS overlap set for the required `900s` grace window. Because `meridian-edge` caches JWKS entries for `JWKS_REFRESH_INTERVAL_SECONDS=300`, newly signed tokens failed verification until edge nodes refreshed.
- **Mitigation:** Re-injected prior public key `kid=kf-2026-q2` into the active JWKS endpoint and triggered a rolling cache flush across `meridian-edge`.
- **Permanent Fix:** Shipped in release **`v2.7.0`** (dual-key publishing enforces a mandatory `24h` overlap window before retiring old `kid` values; added automated CI check `verify_jwks_overlap` executed during Vault rotation). Updated runbook `RB-AUTH-07`.

---

## INC-2026-042 — Processor Failover Flapping & Duplicate Settlement Attempts
- **Date:** 2026-09-30, 21:30 UTC – 22:07 UTC (Duration: `37 min`)
- **Severity:** `SEV-2`
- **Impacted Service:** `settlement-worker`
- **Owning Team / Incident Commander:** Team Vega / Tomas Herrera
- **Symptoms:** Elevated latency from `StripeConnect` (`p99 = 6.2s`) triggered repeated `OPEN` -> `HALF_OPEN` -> `OPEN` circuit breaker oscillations every ~70 seconds. `14` merchant payout batches generated duplicate clearing requests before `AdyenRelay` idempotency filters deduplicated them (zero double-charges occurred).
- **Root Cause:** `PROCESSOR_CB_FAILURE_THRESHOLD` was set too aggressively to `2` with no jitter on the `HALF_OPEN` probe window, and `settlement-worker` regenerated the outbound `X-Idempotency-Key` header on processor failover instead of reusing the `idem:<tenant_id>:<key>` key stored in `redis-session-01`.
- **Mitigation:** Forced traffic pinning to `AdyenRelay` via feature flag `force_processor=adyen` at 21:44 UTC until `StripeConnect` recovered.
- **Permanent Fix:** Shipped in release **`v2.7.2`** (raised `PROCESSOR_CB_FAILURE_THRESHOLD` from `2` to `5`, added randomized `+/-15%` cooldown jitter, and propagated the canonical `idem:<tenant_id>:<key>` from `redis-session-01` across processor failovers).
