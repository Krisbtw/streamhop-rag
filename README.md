# StreamHop: Live-Streaming Multi-Hop Agentic RAG Engine

StreamHop is a production-grade, live-streaming, multi-hop Agentic RAG engine and observability workbench (light and dark mode) designed around four real systems problems:

1. **Zero-Staleness Indexing:** [Pathway](https://pathway.com/) (`0.35.0`, Rust-backed streaming engine) watches `data/live_docs/` continuously and incrementally updates a hybrid **Tantivy BM25 + BruteForce Cosine KNN** index (`RRF k=60`) within seconds of file additions, edits, or deletions, with zero restarts and zero batch re-indexing.
2. **Adaptive Multi-Hop Reasoning:** Classifies each query (`GENERAL` | `DIRECT` | `MULTI_HOP`), decomposes multi-hop questions into bounded sub-queries (`MAX_HOPS=3`), resolves discovered entities across hops, reranks candidates with an ONNX Cross-Encoder, and triggers up to 1 corrective rewrite per hop when relevance is low.
3. **Grounded Verification & Traceability:** Assembles strictly token-budgeted evidence (`MAX_CONTEXT_TOKENS=6000`), enforces inline `[1]`, `[2]` citations, audits faithfulness with an LLM verifier (1 corrective revision if score `< 0.75`), and streams all 13 execution stages over SSE.
4. **Resilience & Proof:** Uses a standard-Redis bounded LRU semantic cache invalidated by Pathway's composite `index_version`, an async per-provider Circuit Breaker (`CLOSED -> OPEN -> HALF_OPEN` with single-probe concurrency guard) with automatic failover, and a reproducible 50-question paired benchmark harness.

---

## Architecture

```mermaid
flowchart TD
    UI["React 18 + Vite Console (Nginx :5173)"] -->|"SSE /api/v1/query/stream"| API["FastAPI Orchestrator (:8000)"]
    UI -->|"CRUD /api/v1/documents"| API
    UI -->|"GET /api/v1/benchmarks/latest"| API

    API -->|"GET/POST /v1/retrieve & /v1/statistics"| PW["Pathway Hybrid Indexer (:8765)"]
    PW -.->|"pw.io.fs.read streaming (autocommit 500ms)"| DOCS["data/live_docs/*.md,txt,pdf"]
    API -->|"rw bind mount"| DOCS

    API -->|"LRU Cosine Cache (no Redis Stack)"| REDIS["redis:7-alpine (:6379)"]
    API -->|"TextCrossEncoder (ONNX CPU)"| RR["Xenova/ms-marco-MiniLM-L-6-v2"]
    API -->|"Circuit Breaker + Failover"| PLLM["Primary LLM (gemini-3.5-flash-lite)"]
    API -.->|"Failover / Chaos Toggle"| FLLM["Fallback LLM (openai/gpt-oss-120b)"]
```

### SSE Execution State Machine
`cache_check` -> (`cache_hit`) | `route_selected` -> `plan_created` -> [`hop_started` -> `retrieval_complete` -> `rerank_complete` -> (`rewrite_triggered`)] -> (`llm_failover`) -> `verification_complete` -> `token` -> `final_response` | `error`

---

## Observability Console

### Multi-Hop Trace & Interactive Citations
![StreamHop Query Workbench showing a multi-hop SSE trace waterfall, telemetry strip, grounded answer, and highlighted citation card](docs/assets/workbench-multihop.png)
*Live multi-hop trace (`req-343710b74d33`, `Bypass cache` enabled): shows health status badges (`Pathway 3`, `Redis 101`, `PRI closed`, `FB closed`), the 6-column telemetry strip with `BYPASSED` cache status, grounded inline code spans, highlighted citation `[1]`, and the 9-span horizontal waterfall timeline (`24.17s`, `100%` verifier score) with the `plan` span expanded.*

### 50-Question Paired Benchmark Dashboard
![StreamHop Benchmarks Dashboard showing 50-question Agentic vs Naive metrics, paired 95% bootstrap confidence intervals, per-category breakdown, and semantic cache probe](docs/assets/benchmarks-dashboard.png)
*Paired evaluation report (`n = 50`, 2,000-resample 95% bootstrap CIs): highlights statistically significant gains in Doc Recall (`+4.7 pp`), All-Sources Hit Rate (`+10.0 pp`), and Fact Recall (`+7.1 pp`), alongside per-category metrics, latency/token efficiency, and the `32.6x` exact-repeat cache hit probe.*

---

## Key Systems Decisions & Tradeoffs

| Decision | Tradeoff / Rationale |
|---|---|
| **`fastembed` (ONNX Runtime CPU) instead of PyTorch / `sentence-transformers`** | Eliminates multi-GB CUDA/PyTorch wheels so the entire 4-service stack fits comfortably inside a `2.5 GB` WSL2 VM. Measured warm runtime RAM (after loading both ONNX embedding and cross-encoder models): `backend` `~444 MiB`, `pathway-indexer` `~405 MiB`, `frontend` (nginx) `~20 MiB`, `redis` `~15 MiB` (**`~885 MiB` total**). Shared `hf_cache` volume avoids downloading `Qdrant/bge-small-en-v1.5-onnx-Q` (`65 MB`) twice. |
| **Base `pathway==0.35.0` instead of `pathway[xpack-llm]`** | Avoids pulling `litellm`, `langchain`, `llama-index`, `boto3`, and `fastmcp` (which also caused pip resolver backtracking). Base `pathway` already ships `DocumentStore`, `DocumentStoreServer`, `TantivyBM25Factory`, `BruteForceKnnFactory`, and `HybridIndexFactory`. |
| **Composite `index_version` semantic cache on standard `redis:7-alpine`** | No Redis Stack module dependency. Each cache entry stores its normalized float32 embedding (base64), `mode`, and Pathway's `file_count:last_modified:last_indexed` version string. Any add/edit/delete invalidates stale hits immediately. |
| **Single-probe `HALF_OPEN` circuit breaker + non-poisoning chaos flag** | Prevents thundering herds when recovery cooldown elapses (`60s` default after `3` consecutive `429`/`5xx`/timeout failures). `simulate_primary_failure=true` (gated behind `ENABLE_CHAOS_TESTING=true`) tests failover live without poisoning the primary breaker or polluting the semantic cache. |
| **Reasoning-model JSON failover hardening** | Enforces `max_tokens >= 1500` for reasoning models (`gpt-oss`, `qwen3`) so thinking tokens never truncate JSON. On HTTP `400 json_validate_failed` (seen on Groq structured outputs), retries once on the same provider without `response_format` and parses the outermost `{...}` object while keeping non-matching `400`s non-tripping. |
| **Nginx SSE proxy (`proxy_buffering off`)** | Disables buffering and caching on `/api/` with HTTP/1.1 `Connection ""` and `proxy_read_timeout 300s` so trace steps and tokens arrive immediately without stalls. |
| **Strict document path security** | `routes_docs.py` enforces filename regex validation, extension allowlist, URL-decoded traversal rejection, and symlink-escape checks (`is_symlink()` + `is_relative_to(root)`), returning HTTP `400` on invalid paths. |

---

## Real Benchmark Results (`eval/results/latest.json`)

Evaluated on the 50-question **Meridian Commerce Platform** dataset (`eval/benchmark_queries.json`: 15 `single_hop`, 20 `multi_hop`, 5 `synthesis`, 5 `unanswerable`, 5 `general`) generated at `2026-12-26T06:00:47Z` with `bypass_cache=true` and paired 2,000-resample 95% bootstrap confidence intervals.

### Headline Deterministic Comparison (`n = 50` paired queries)

| Metric | StreamHop Agentic | Naive RAG Baseline | Delta (AG - NV) | 95% Bootstrap CI | Significant? |
|---|---:|---:|---:|---:|---|
| **Doc Recall** | **97.3%** | 92.7% | **+4.7 pp** | [+1.0, +9.7] pp | **Yes (`SIG +`)** |
| **All-Sources Hit Rate** | **94.0%** | 84.0% | **+10.0 pp** | [+2.0, +20.0] pp | **Yes (`SIG +`)** |
| **Fact Recall** | **86.8%** | 79.7% | **+7.1 pp** | [+1.0, +14.4] pp | **Yes (`SIG +`)** |
| **Citation Validity** | 96.0% | 96.0% | 0.0 pp | [-8.0, +8.0] pp | No |
| **Route Accuracy** | **88.0%** | n/a | n/a | n/a | n/a |

**Key category and resilience wins:**
- **`synthesis` All-Sources Hit Rate:** **60.0%** vs **0.0%** (Naive top-4 single-shot failed to gather all required documents on every synthesis query; Doc Recall **80.0%** vs **53.3%**).
- **`general` query token savings:** **62%** fewer tokens (`727.2` vs `1,919.8` avg tokens) via 0-hop retrieval bypass (`100.0%` route accuracy on `general`, `multi_hop`, and `synthesis`).
- **Live failover resilience:** **7** provider failovers absorbed during the 50-question run (`6` Agentic, `1` Naive) with zero failed queries.
- **Verified live E2E exact-repeat cache hit:** **`853ms` / `0` tokens** vs **`27.83s` / `12,343` tokens** bypassed (**`32.6x` speedup**).

### Per-Category Breakdown

| Category (n) | Doc Recall (AG / NV) | All-Hit (AG / NV) | Fact Recall (AG / NV) | Route Acc (AG) | Avg Hops / RW (AG) | p50 Latency (AG / NV) |
|---|---:|---:|---:|---:|---:|---:|
| `single_hop` (15) | 100.0% / 100.0% | 100.0% / 100.0% | 87.8% / 84.4% | 66.7% | 1.33 / 13.3% | 11.66s / 2.62s |
| `multi_hop` (20) | **98.3%** / 93.3% | **95.0%** / 85.0% | **88.6%** / 85.1% | 100.0% | 2.55 / 30.0% | 22.99s / 2.17s |
| `synthesis` (5) | **80.0%** / 53.3% | **60.0%** / 0.0% | **90.2%** / 82.9% | 100.0% | 2.20 / 0.0% | 19.10s / 2.38s |
| `unanswerable` (5) | 100.0% / 100.0% | 100.0% / 100.0% | 60.0% / 20.0% | 80.0% | 1.20 / 100.0% | 22.46s / 1.89s |
| `general` (5) | 100.0% / 100.0% | 100.0% / 100.0% | 100.0% / 100.0% | 100.0% | 0.00 / 0.0% | 3.50s / 2.23s |

---

## Known Limitations & Production Scaling Roadmap

### Evaluation Caveats
- `BlindLLMJudge` (`openai/gpt-oss-120b`, independent model family) evaluated **`19/50` paired queries** (`26/50` per mode) before hitting Groq's 200k daily token cap, scoring **`92.1%` vs `89.5%` answer correctness** and **`100%` on `unanswerable`**.
- Because the judge audited **`280`-char UI citation excerpts** rather than full chunk bodies, faithfulness and citation precision are conservatively undercounted in `latest.json` (and excluded from the headline table above to avoid misleading skimmers).
- The initial narrow abstention substring matcher undercounted natural refusals (`60%` vs the judge's `100%`). `_ABSTENTION_PHRASES` in `eval/scoring.py` has been expanded for future runs without overwriting the recorded `latest.json` artifact.

### Cache Threshold vs Paraphrase Recall
- In the 5-pair paraphrase probe, the strict **`0.94`** cosine threshold produced **`0/5` hits** (`mean_similarity=0.8426`; first-pass p50 `586.76 ms` vs paraphrase p50 `28.49s`).
- That precision bias is intentional: lowering the threshold risks cross-incident cache poisoning (e.g., serving `INC-2026-014` for an `INC-2026-021` query), while exact and near-exact repeats deliver the **`32.6x`** speedup (`853ms`, `0` tokens).

### Latency & Token Tradeoff
- Overall cold Agentic p50 is `18.26s` / p95 `43.66s` (`10,692.1` avg tokens, `1.76` avg hops, `26.0%` rewrite rate) versus Naive's p50 `2.28s` / p95 `5.45s` (`2,021.3` avg tokens). Cold multi-hop p50 (`22.99s`) is dominated by **CPU ONNX cross-encoder reranking** (~4s/hop on 2 WSL2 CPU threads) plus **serial LLM calls**.
- **Production optimizations:**
  1. Fuse the **Router + Planner** into a single structured LLM call.
  2. **Confidence-gate the Grader** using cross-encoder logits so high-confidence hops skip an extra LLM call.
  3. Move ONNX reranking to **GPU or INT8 batched inference** (cutting per-hop rerank from seconds to tens of milliseconds).
  4. Run the **Verifier asynchronously** for non-critical routes while streaming primary answers immediately.

### Scaling Beyond the Starter Fixture (100k+ Docs)
- Swap Pathway's `BruteForceKnnFactory` (`O(N)`) for an **HNSW / USearch ANN index**.
- Replace Redis linear NumPy cosine scans with **RediSearch HNSW** vector indexing.
- Replace global `index_version` invalidation with **document-level inverted cache invalidation** (`filename -> dependent cache keys`) so single-file edits evict only affected entries instead of flushing the whole cache.

---

## Quickstart

### 1. Configure environment
```bash
cp .env.example .env
# Populate PRIMARY_LLM_API_KEY and (recommended) FALLBACK_LLM_API_KEY
```

### 2. Start the full stack
```bash
docker compose up -d --build
```
- **Observability Console:** `http://localhost:5173`
- **Backend API / OpenAPI docs:** `http://localhost:8000/docs`
- **System Health:** `http://localhost:5173/api/v1/system/health`
- **Pathway Indexer:** `http://localhost:8765/v1/statistics`

### 3. Run verification tests & benchmarks
```bash
# Lint + full test suite (unit, Redis, security, and live Pathway tests)
docker exec streamhop-backend sh -c "ruff check --ignore EXE002,BLE001 app tests && pytest -v"

# Re-run automated 50-question benchmark (resumable via checkpoint.jsonl)
python eval/run_eval.py --fresh --delay 1.0
```

---

## API Reference

| Method & Path | Purpose |
|---|---|
| `POST /api/v1/query` | Non-streaming RAG execution returning `QueryResponse` (used by `eval/run_eval.py`). |
| `POST /api/v1/query/stream` | Streaming `text/event-stream` emitting all 13 typed SSE events in real time. |
| `GET /api/v1/documents` | Lists indexed docs in `data/live_docs/` alongside live Pathway index stats. |
| `GET /api/v1/documents/{filename}` | Reads a UTF-8 `.md`/`.txt` document (path traversal & symlink protected). |
| `POST /api/v1/documents` | Creates (`201`) or updates (`200`) a `.md`/`.txt` document for live indexing. |
| `DELETE /api/v1/documents/{filename}` | Deletes a document; Pathway removes its chunks within seconds. |
| `GET /api/v1/system/health` | Health of FastAPI, Pathway (`index_version`), Redis cache, and circuit breakers. |
| `GET /api/v1/benchmarks/latest` | Returns `eval/results/latest.json` (`404` if not yet generated). |

---

## Project Layout

```text
├── docker-compose.yml            # Orchestrates pathway-indexer, redis, backend, frontend
├── .env.example                  # All provider, breaker, cache, budget, and ONNX settings
├── data/live_docs/               # Starter Meridian Commerce docs watched live by Pathway
├── pathway_indexer/              # Pathway 0.35.0 hybrid BM25 + Cosine KNN server (fastembed)
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI lifespan, singletons, CORS, routers
│   │   ├── config.py             # Pydantic v2 BaseSettings (SecretStr keys)
│   │   ├── logging_config.py     # Structured JSON logging with request_id + redaction
│   │   ├── schemas/              # Request/response contracts & typed SSE event envelopes
│   │   ├── api/                  # routes_query.py, routes_docs.py, routes_system.py
│   │   ├── services/             # pathway_client, reranker, semantic_cache, llm_gateway
│   │   └── agent/                # state, router, planner, grader, verifier, orchestrator
│   └── tests/                    # Automated checks (breaker, cache, live index, orchestrator, eval)
├── eval/                         # scoring.py, run_eval.py, 50-question benchmark_queries.json
└── frontend/                     # React 18 + TypeScript + Vite + Tailwind + Nginx SSE proxy
```
