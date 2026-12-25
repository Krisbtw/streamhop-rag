# Meridian Commerce Platform — Production Architecture

Last updated: 2026-10-15
Primary regions: `us-east-1` (active), `eu-west-1` (active-standby)
Architecture Owner: Platform Reliability Guild

## 1. Service Inventory & Ownership

| Service ID | Runtime | Port | Owning Team | On-Call Channel | Primary Responsibility |
|---|---|---|---|---|---|
| `meridian-edge` | Envoy + Go 1.23 | 443 / 8443 | Team Atlas | `#oncall-atlas` | TLS termination, JWT pre-validation, rate limiting |
| `keyforge-auth` | Rust / Axum | 8081 | Team Sentinel | `#oncall-sentinel` | OAuth2 token issuance, JWKS rotation, API key scoping |
| `ledger-core` | Python 3.12 / FastAPI | 8082 | Team Orion | `#oncall-orion` | Order reservation, idempotent charge orchestration, refund state machine |
| `settlement-worker` | Go 1.23 | 8084 | Team Vega | `#oncall-vega` | Async payout batching, bank webhook reconciliation, retry queues |
| `atlas-search` | Rust / Tantivy | 8085 | Team Nova | `#oncall-nova` | Product catalog hybrid search (BM25 + dense vector KNN) |
| `notify-dispatch` | Node.js 22 / Fastify | 8086 | Team Pulse | `#oncall-pulse` | Transactional email, webhook fan-out, dead-letter replay |

## 2. Data Stores & Messaging Infrastructure

- **`pg-ledger-primary`** (PostgreSQL 16.4, `db.r7g.2xlarge`, Multi-AZ in `us-east-1`): System of record for orders, invoices, and idempotency keys. Maximum connection budget is controlled by `LEDGER_DB_POOL_MAX` (default raised from `20` to `40` in release `v2.5.1`; PgBouncer transaction pool ceiling is `250`).
- **`pg-ledger-ro-2`** (PostgreSQL 16.4 read replica, `us-east-1b`): Serves reporting exports and invoice history reads. Replica lag alert fires at `> 5000 ms` (page) and `> 2000 ms` (warning).
- **`redis-session-01`** (Redis 7.2 cluster, 3 shards): Stores short-lived session states, rate-limit sliding windows, and idempotency locks (`idem:<tenant_id>:<key>`, TTL `86400s`). Eviction policy is `volatile-lru`; session keys must never share a shard with ephemeral cache namespaces (`cache:catalog:*` uses `valkey-hot-cache`).
- **`valkey-hot-cache`** (Valkey 8.0, 2 shards): Read-through cache for `atlas-search` query results and merchant configuration profiles. Default TTL is `300s`.
- **`kafka-orders-v3`** (Apache Kafka 3.8, 6 brokers, RF=3): Core event backbone. Critical topics:
  - `orders.authorized.v3` (12 partitions, retention `7d`, consumed by `settlement-worker` and `notify-dispatch`)
  - `orders.refunded.v3` (6 partitions, retention `14d`, consumed by `settlement-worker`)
  - `catalog.updated.v3` (8 partitions, compacted, consumed by `atlas-search`)
  - `webhooks.dlq.v1` (3 partitions, retention `30d`, inspected by Team Pulse)

## 3. Request Paths & Dependencies

### Checkout & Authorization Path
1. Clients connect to `meridian-edge` on port `443`. Edge rate limits default to `1200 req/min` per tenant API key using `redis-session-01`.
2. `meridian-edge` verifies bearer tokens against `keyforge-auth` cached JWKS keys (refresh interval `JWKS_REFRESH_INTERVAL_SECONDS=300`, fallback stale window `900s`).
3. Validated requests route to `ledger-core` (`:8082`). `ledger-core` acquires an idempotency lock in `redis-session-01`, persists the order row in `pg-ledger-primary`, and emits `orders.authorized.v3` to `kafka-orders-v3` via the transactional outbox table `outbox_events`.
4. `settlement-worker` consumes `orders.authorized.v3` and executes clearing requests against upstream payment processor **StripeConnect** (primary) and **AdyenRelay** (secondary failover).

### Failover & Circuit Breaker Policies
- Upstream processor failover inside `settlement-worker` is governed by `PROCESSOR_CB_FAILURE_THRESHOLD=5` consecutive HTTP `5xx` or timeout responses (`PROCESSOR_TIMEOUT_MS=4000`). Once tripped, traffic shifts to `AdyenRelay` for `60s` (`HALF_OPEN` probe sends 10% traffic).
- `meridian-edge` enforces a `3500ms` upstream timeout toward `ledger-core` and emits HTTP `503 Service Unavailable` with error code `EDGE_LEDGER_EXHAUSTED` when the `ledger-core` worker queue exceeds `200` pending requests.
- `atlas-search` falls back to BM25-only scoring if its vector embedding sidecar `embed-svc` exceeds `800ms` p99 latency.

## 4. Service Level Objectives (SLOs)

| Service | Availability SLO | Latency SLO (p99) | Error Budget (30d) | Escalation Lead |
|---|---|---|---|---|
| `meridian-edge` | 99.99% | 45 ms | 4.3 min | Priya Nair (Staff SRE) |
| `keyforge-auth` | 99.99% | 60 ms | 4.3 min | David Okafor |
| `ledger-core` | 99.95% | 220 ms | 21.6 min | Elena Kowalski |
| `settlement-worker` | 99.90% | 900 ms (async ack) | 43.2 min | Tomas Herrera |
| `atlas-search` | 99.90% | 140 ms | 43.2 min | Mei-Ling Zhou |
| `notify-dispatch` | 99.50% | 2500 ms | 216 min | Samira Haddad |

## 5. Security & Secret Rotation

- Signing keys in `keyforge-auth` rotate every `90 days` via HashiCorp Vault (`secret/prod/keyforge/rs256`). Emergency revocation requires the runbook `RB-AUTH-07` and dual approval from David Okafor and Priya Nair.
- Service-to-service traffic inside Kubernetes (`namespace: meridian-prod`) uses mTLS enforced by Istio ambient mesh; plaintext HTTP is blocked outside `localhost` health probes (`/healthz`).
- All database credentials rotate automatically every `30 days`; legacy static password support (`LEGACY_DB_AUTH_ENABLED`) was deprecated in `v2.6.0` and scheduled for full removal in `v2.9.0`.
