export type QueryMode = "agentic" | "naive";
export type RouteType = "general" | "direct" | "multi_hop";
export type CircuitState = "closed" | "open" | "half_open";

export type SSEEventType =
  | "cache_check"
  | "cache_hit"
  | "route_selected"
  | "plan_created"
  | "hop_started"
  | "retrieval_complete"
  | "rerank_complete"
  | "rewrite_triggered"
  | "llm_failover"
  | "verification_complete"
  | "token"
  | "final_response"
  | "error";

export interface RetrievedChunk {
  chunk_id: string;
  text: string;
  path: string;
  filename: string;
  rrf_score: number;
  raw_dist: number;
  rerank_score: number | null;
  chunk_index: number | null;
  total_chunks: number | null;
  token_count: number | null;
  page: number | null;
  modified_at: number | null;
  seen_at: number | null;
  metadata: Record<string, unknown>;
}

export interface Citation {
  index: number;
  chunk_id: string;
  filename: string;
  path: string;
  excerpt: string;
  rrf_score: number | null;
  rerank_score: number | null;
  page: number | null;
}

export interface TraceStep {
  step: string;
  hop: number | null;
  status: "ok" | "skipped" | "warning" | "error";
  latency_ms: number;
  summary: string;
  details: Record<string, unknown>;
  timestamp: string;
}

export interface Telemetry {
  request_id: string;
  mode: QueryMode;
  route: RouteType | null;
  cache_hit: boolean;
  cache_similarity: number | null;
  index_version: string | null;
  active_provider: string | null;
  active_model: string | null;
  failover_occurred: boolean;
  total_latency_ms: number;
  retrieval_latency_ms: number;
  rerank_latency_ms: number;
  llm_latency_ms: number;
  hops_executed: number;
  rewrites_executed: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  faithfulness_score: number | null;
}

export interface QueryResponse {
  request_id: string;
  query: string;
  answer: string;
  mode: QueryMode;
  route: RouteType | null;
  citations: Citation[];
  trace: TraceStep[];
  telemetry: Telemetry;
  created_at: string;
}

export interface CacheCheckPayload {
  hit: boolean;
  bypassed: boolean;
  similarity: number | null;
  threshold: number;
  index_version: string | null;
  latency_ms: number;
}

export interface CacheHitPayload {
  similarity: number;
  cached_query: string;
  index_version: string;
  latency_ms: number;
}

export interface RouteSelectedPayload {
  route: RouteType;
  reason: string;
  latency_ms: number;
}

export interface PlanCreatedPayload {
  sub_queries: string[];
  max_hops: number;
  latency_ms: number;
}

export interface HopStartedPayload {
  hop: number;
  sub_query: string;
  attempt: number;
}

export interface RetrievalCompletePayload {
  hop: number;
  query_used: string;
  chunks_count: number;
  chunks: RetrievedChunk[];
  latency_ms: number;
}

export interface RerankCompletePayload {
  hop: number;
  top_n: number;
  chunks: RetrievedChunk[];
  latency_ms: number;
}

export interface RewriteTriggeredPayload {
  hop: number;
  original_query: string;
  rewritten_query: string;
  relevance_score: number;
  reason: string;
}

export interface LLMFailoverPayload {
  from_provider: string;
  to_provider: string;
  from_model: string;
  to_model: string;
  circuit_state: CircuitState;
  reason: string;
  simulated: boolean;
}

export interface VerificationCompletePayload {
  score: number;
  passed: boolean;
  revised: boolean;
  unsupported_claims: string[];
  citations: Citation[];
  latency_ms: number;
}

export interface TokenPayload {
  text: string;
}

export interface FinalResponsePayload {
  response: QueryResponse;
  telemetry: Telemetry;
}

export interface ErrorPayload {
  code: string;
  message: string;
  recoverable: boolean;
}

export type SSEPayloadMap = {
  cache_check: CacheCheckPayload;
  cache_hit: CacheHitPayload;
  route_selected: RouteSelectedPayload;
  plan_created: PlanCreatedPayload;
  hop_started: HopStartedPayload;
  retrieval_complete: RetrievalCompletePayload;
  rerank_complete: RerankCompletePayload;
  rewrite_triggered: RewriteTriggeredPayload;
  llm_failover: LLMFailoverPayload;
  verification_complete: VerificationCompletePayload;
  token: TokenPayload;
  final_response: FinalResponsePayload;
  error: ErrorPayload;
};

export interface StreamEventItem<T extends SSEEventType = SSEEventType> {
  id: string;
  event: T;
  request_id: string;
  timestamp: string;
  data: SSEPayloadMap[T];
}

export type SpanKind = "control" | "retrieve" | "amber" | "success" | "error";

export interface WaterfallSpan {
  id: string;
  event: SSEEventType;
  label: string;
  hop?: number;
  badge?: string;
  kind: SpanKind;
  offsetMs: number;
  durationMs: number;
  summary: string;
  details: Record<string, unknown>;
}

export interface CircuitBreakerStatus {
  provider: string;
  model: string;
  state: CircuitState;
  consecutive_failures: number;
  failure_threshold: number;
  recovery_seconds: number;
  opened_at: number | null;
  retry_after_seconds: number | null;
  last_error: string | null;
  total_requests: number;
  total_failures: number;
  total_failovers: number;
}

export interface PathwayStats {
  status?: "ok" | "error";
  file_count: number;
  last_modified: number | null;
  last_indexed: number | null;
  index_version: string;
  error?: string;
}

export interface SystemHealth {
  status: "ok" | "degraded";
  environment: string;
  chaos_testing_enabled: boolean;
  services: {
    fastapi: { status: "ok" | "error" };
    pathway: PathwayStats;
    redis: {
      status: "ok" | "error";
      cache_entries: number;
      similarity_threshold: number;
      max_entries: number;
      ttl_seconds: number;
    };
    llm_gateway: Record<string, CircuitBreakerStatus>;
  };
  budgets: {
    max_hops: number;
    max_rewrites_per_hop: number;
    max_context_tokens: number;
    verifier_min_score: number;
    retrieval_top_k: number;
    rerank_top_n: number;
  };
}

export interface DocumentItem {
  filename: string;
  extension: string;
  size_bytes: number;
  modified_at: number;
}

export interface DocumentsListResponse {
  documents: DocumentItem[];
  count: number;
  index_stats: PathwayStats | null;
}

export interface DocumentContentResponse {
  filename: string;
  content: string;
  size_bytes: number;
  modified_at: number;
}

export interface BenchmarkModeSummary {
  count: number;
  doc_recall?: number;
  all_sources_hit_rate?: number;
  mrr?: number;
  fact_recall?: number;
  citation_validity?: number;
  route_accuracy?: number | null;
  abstention_accuracy?: number | null;
  latency_mean_ms?: number;
  latency_p50_ms?: number;
  latency_p95_ms?: number;
  avg_tokens?: number;
  avg_hops?: number;
  rewrite_rate?: number;
  failover_count?: number;
  judge_evaluated_count?: number;
  faithfulness?: number | null;
  answer_correctness?: number | null;
  citation_precision?: number | null;
}

export interface PairedDeltaCI {
  metric: string;
  agentic_mean: number;
  naive_mean: number;
  mean_delta: number;
  ci_low: number;
  ci_high: number;
  significant_positive: boolean;
  n_pairs: number;
}

export interface CacheSpeedupProbe {
  ran: boolean;
  samples: number;
  cache_hits?: number;
  cache_hit_rate?: number;
  mean_similarity?: number | null;
  cold_p50_ms?: number;
  warm_p50_ms?: number;
  latency_speedup_x?: number;
}

export interface BenchmarkReport {
  schema_version: string;
  generated_at: string;
  dataset: string;
  total_questions: number;
  judge: {
    enabled: boolean;
    model: string | null;
    base_url?: string;
    same_family_warning: boolean;
  };
  summary: {
    agentic: BenchmarkModeSummary;
    naive: BenchmarkModeSummary;
  };
  paired_bootstrap_95ci: PairedDeltaCI[];
  by_category: Record<
    string,
    {
      agentic: BenchmarkModeSummary;
      naive: BenchmarkModeSummary;
    }
  >;
  cache_speedup_probe: CacheSpeedupProbe;
}
