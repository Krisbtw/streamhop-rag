import { useCallback, useRef, useState } from "react";
import type {
  Citation,
  ErrorPayload,
  LLMFailoverPayload,
  QueryMode,
  QueryResponse,
  RouteType,
  SSEEventType,
  SSEPayloadMap,
  StreamEventItem,
  Telemetry,
  WaterfallSpan,
} from "../types/trace";

export interface StreamQueryParams {
  query: string;
  mode: QueryMode;
  bypass_cache: boolean;
  simulate_primary_failure: boolean;
}

export interface StreamQueryState {
  isStreaming: boolean;
  requestId: string | null;
  startedAtMs: number | null;
  elapsedMs: number;
  events: StreamEventItem[];
  spans: WaterfallSpan[];
  streamedAnswer: string;
  finalResponse: QueryResponse | null;
  telemetry: Telemetry | null;
  citations: Citation[];
  route: RouteType | null;
  failovers: LLMFailoverPayload[];
  verificationScore: number | null;
  verificationPassed: boolean | null;
  verificationRevised: boolean;
  cacheHit: boolean;
  cacheBypassed: boolean;
  cacheSimilarity: number | null;
  error: ErrorPayload | null;
  cancelled: boolean;
}

const KNOWN_EVENTS = new Set<SSEEventType>([
  "cache_check",
  "cache_hit",
  "route_selected",
  "plan_created",
  "hop_started",
  "retrieval_complete",
  "rerank_complete",
  "rewrite_triggered",
  "llm_failover",
  "verification_complete",
  "token",
  "final_response",
  "error",
]);

const INITIAL_STATE: StreamQueryState = {
  isStreaming: false,
  requestId: null,
  startedAtMs: null,
  elapsedMs: 0,
  events: [],
  spans: [],
  streamedAnswer: "",
  finalResponse: null,
  telemetry: null,
  citations: [],
  route: null,
  failovers: [],
  verificationScore: null,
  verificationPassed: null,
  verificationRevised: false,
  cacheHit: false,
  cacheBypassed: false,
  cacheSimilarity: null,
  error: null,
  cancelled: false,
};

function parseSSEBlock(block: string, seq: number): StreamEventItem | null {
  const lines = block.split(/\r?\n/);
  let eventName = "";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (dataLines.length === 0) return null;

  const rawJson = dataLines.join("\n");
  const parsed = JSON.parse(rawJson) as {
    event?: string;
    request_id?: string;
    timestamp?: string;
    data?: unknown;
  };

  const resolvedEvent = (eventName || parsed.event || "") as SSEEventType;
  if (!KNOWN_EVENTS.has(resolvedEvent)) return null;

  return {
    id: `${parsed.request_id || "stream"}-${seq}`,
    event: resolvedEvent,
    request_id: parsed.request_id || "",
    timestamp: parsed.timestamp || new Date().toISOString(),
    data: (parsed.data ?? {}) as SSEPayloadMap[typeof resolvedEvent],
  };
}

function buildWaterfallSpan(
  item: StreamEventItem,
  arrivalMs: number,
  prevArrivalMs: number
): WaterfallSpan | null {
  const deltaFromPrev = Math.max(0, arrivalMs - prevArrivalMs);

  switch (item.event) {
    case "cache_check": {
      const d = item.data as SSEPayloadMap["cache_check"];
      const duration = Math.max(d.latency_ms || 0, d.bypassed ? 1 : deltaFromPrev);
      return {
        id: item.id,
        event: item.event,
        label: "cache_check",
        badge: d.bypassed ? "bypassed" : d.hit ? "hit" : "miss",
        kind: d.hit ? "success" : d.bypassed ? "amber" : "control",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: d.bypassed
          ? "Cache bypassed"
          : d.hit
            ? `Cache HIT (cos=${d.similarity?.toFixed(3) ?? "—"})`
            : `Cache miss${d.similarity !== null ? ` (best cos=${d.similarity.toFixed(3)})` : ""}`,
        details: {
          hit: d.hit,
          bypassed: d.bypassed,
          similarity: d.similarity,
          threshold: d.threshold,
          index_version: d.index_version,
        },
      };
    }
    case "cache_hit": {
      const d = item.data as SSEPayloadMap["cache_hit"];
      return {
        id: item.id,
        event: item.event,
        label: "cache_hit",
        badge: `cos ${d.similarity.toFixed(3)}`,
        kind: "success",
        offsetMs: Math.max(0, arrivalMs - Math.max(d.latency_ms, 8)),
        durationMs: Math.max(d.latency_ms, 8),
        summary: `Served from Redis LRU semantic cache`,
        details: {
          cached_query: d.cached_query,
          similarity: d.similarity,
          index_version: d.index_version,
        },
      };
    }
    case "route_selected": {
      const d = item.data as SSEPayloadMap["route_selected"];
      const duration = d.latency_ms > 0 ? d.latency_ms : deltaFromPrev;
      return {
        id: item.id,
        event: item.event,
        label: "route",
        badge: d.route,
        kind: "control",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: d.reason,
        details: {
          route: d.route,
          reason: d.reason,
          latency_ms: d.latency_ms,
        },
      };
    }
    case "plan_created": {
      const d = item.data as SSEPayloadMap["plan_created"];
      const duration = d.latency_ms > 0 ? d.latency_ms : Math.max(deltaFromPrev, 1);
      return {
        id: item.id,
        event: item.event,
        label: "plan",
        badge: `${d.sub_queries.length}/${d.max_hops} hops`,
        kind: "control",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: `Decomposed into ${d.sub_queries.length} sub-query step(s)`,
        details: {
          sub_queries: d.sub_queries,
          max_hops: d.max_hops,
        },
      };
    }
    case "retrieval_complete": {
      const d = item.data as SSEPayloadMap["retrieval_complete"];
      const duration = d.latency_ms > 0 ? d.latency_ms : deltaFromPrev;
      return {
        id: item.id,
        event: item.event,
        label: `hop ${d.hop} · retrieve`,
        hop: d.hop,
        badge: `${d.chunks_count} chunks`,
        kind: "retrieve",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: d.query_used,
        details: {
          query_used: d.query_used,
          chunks_count: d.chunks_count,
          chunks: d.chunks.map((c) => ({
            chunk_id: c.chunk_id,
            filename: c.filename,
            rrf_score: Number(c.rrf_score.toFixed(5)),
            token_count: c.token_count,
          })),
        },
      };
    }
    case "rerank_complete": {
      const d = item.data as SSEPayloadMap["rerank_complete"];
      const duration = d.latency_ms > 0 ? d.latency_ms : deltaFromPrev;
      return {
        id: item.id,
        event: item.event,
        label: `hop ${d.hop} · rerank`,
        hop: d.hop,
        badge: `top ${d.top_n}`,
        kind: "amber",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: `ONNX cross-encoder selected top ${d.top_n} chunk(s)`,
        details: {
          top_n: d.top_n,
          ranked_chunks: d.chunks.map((c, idx) => ({
            rank: idx + 1,
            chunk_id: c.chunk_id,
            filename: c.filename,
            rerank_score: c.rerank_score !== null ? Number(c.rerank_score.toFixed(4)) : null,
            rrf_score: Number(c.rrf_score.toFixed(5)),
          })),
        },
      };
    }
    case "rewrite_triggered": {
      const d = item.data as SSEPayloadMap["rewrite_triggered"];
      const duration = Math.max(deltaFromPrev, 1);
      return {
        id: item.id,
        event: item.event,
        label: `hop ${d.hop} · rewrite`,
        hop: d.hop,
        badge: `rel ${d.relevance_score.toFixed(2)}`,
        kind: "amber",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: d.rewritten_query,
        details: {
          original_query: d.original_query,
          rewritten_query: d.rewritten_query,
          relevance_score: d.relevance_score,
          reason: d.reason,
        },
      };
    }
    case "llm_failover": {
      const d = item.data as SSEPayloadMap["llm_failover"];
      return {
        id: item.id,
        event: item.event,
        label: "llm_failover",
        badge: d.simulated ? "chaos" : d.circuit_state,
        kind: "amber",
        offsetMs: arrivalMs,
        durationMs: Math.max(deltaFromPrev, 40),
        summary: `${d.from_model} -> ${d.to_model}`,
        details: {
          from_provider: d.from_provider,
          from_model: d.from_model,
          to_provider: d.to_provider,
          to_model: d.to_model,
          circuit_state: d.circuit_state,
          simulated: d.simulated,
          reason: d.reason,
        },
      };
    }
    case "verification_complete": {
      const d = item.data as SSEPayloadMap["verification_complete"];
      const duration = d.latency_ms > 0 ? d.latency_ms : deltaFromPrev;
      return {
        id: item.id,
        event: item.event,
        label: "verify",
        badge: `${(d.score * 100).toFixed(0)}%${d.revised ? " rev" : ""}`,
        kind: d.passed ? "success" : "amber",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: d.revised
          ? "Draft answer revised for grounding"
          : d.passed
            ? "Faithfulness audit passed"
            : "Unsupported claims flagged",
        details: {
          score: d.score,
          passed: d.passed,
          revised: d.revised,
          unsupported_claims: d.unsupported_claims,
        },
      };
    }
    case "final_response": {
      const d = item.data as SSEPayloadMap["final_response"];
      const duration = Math.max(deltaFromPrev, 10);
      return {
        id: item.id,
        event: item.event,
        label: "answer",
        badge: `${d.response.citations.length} cites`,
        kind: "control",
        offsetMs: Math.max(0, arrivalMs - duration),
        durationMs: duration,
        summary: `Completed in ${d.telemetry.total_latency_ms.toFixed(0)}ms (${d.telemetry.total_tokens} tokens)`,
        details: {
          request_id: d.telemetry.request_id,
          active_provider: d.telemetry.active_provider,
          active_model: d.telemetry.active_model,
          total_tokens: d.telemetry.total_tokens,
          hops_executed: d.telemetry.hops_executed,
          rewrites_executed: d.telemetry.rewrites_executed,
          total_latency_ms: d.telemetry.total_latency_ms,
        },
      };
    }
    case "error": {
      const d = item.data as SSEPayloadMap["error"];
      return {
        id: item.id,
        event: item.event,
        label: "error",
        badge: d.code,
        kind: "error",
        offsetMs: arrivalMs,
        durationMs: Math.max(deltaFromPrev, 10),
        summary: d.message,
        details: {
          code: d.code,
          message: d.message,
          recoverable: d.recoverable,
        },
      };
    }
    // `hop_started` and `token` are structural markers; omit duplicate rows from waterfall.
    default:
      return null;
  }
}

export function useStreamQuery() {
  const [state, setState] = useState<StreamQueryState>(INITIAL_STATE);
  const abortRef = useRef<AbortController | null>(null);
  const startPerfRef = useRef<number>(0);
  const lastSpanPerfRef = useRef<number>(0);

  const cancelQuery = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
      setState((prev) => ({
        ...prev,
        isStreaming: false,
        cancelled: true,
        elapsedMs: Math.round(performance.now() - startPerfRef.current),
      }));
    }
  }, []);

  const reset = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    setState(INITIAL_STATE);
  }, []);

  const applyEvent = useCallback((item: StreamEventItem) => {
    const nowPerf = performance.now();
    const arrivalMs = Math.max(0, Math.round(nowPerf - startPerfRef.current));
    const prevArrivalMs = Math.max(0, Math.round(lastSpanPerfRef.current - startPerfRef.current));

    const span = item.event === "token" ? null : buildWaterfallSpan(item, arrivalMs, prevArrivalMs);
    if (span) {
      lastSpanPerfRef.current = nowPerf;
    }

    setState((prev) => {
      const next: StreamQueryState = {
        ...prev,
        requestId: item.request_id || prev.requestId,
        elapsedMs: arrivalMs,
      };
      if (span) {
        next.spans = [...prev.spans, span];
      }

      switch (item.event) {
        case "token": {
          const payload = item.data as SSEPayloadMap["token"];
          next.streamedAnswer = prev.streamedAnswer + (payload.text || "");
          return next;
        }
        case "cache_check": {
          const payload = item.data as SSEPayloadMap["cache_check"];
          next.cacheBypassed = Boolean(payload.bypassed);
          next.cacheSimilarity = payload.similarity;
          next.events = [...prev.events, item];
          return next;
        }
        case "cache_hit": {
          const payload = item.data as SSEPayloadMap["cache_hit"];
          next.cacheHit = true;
          next.cacheBypassed = false;
          next.cacheSimilarity = payload.similarity;
          next.events = [...prev.events, item];
          return next;
        }
        case "route_selected": {
          const payload = item.data as SSEPayloadMap["route_selected"];
          next.route = payload.route;
          next.events = [...prev.events, item];
          return next;
        }
        case "llm_failover": {
          const payload = item.data as SSEPayloadMap["llm_failover"];
          next.failovers = [...prev.failovers, payload];
          next.events = [...prev.events, item];
          return next;
        }
        case "verification_complete": {
          const payload = item.data as SSEPayloadMap["verification_complete"];
          next.verificationScore = payload.score;
          next.verificationPassed = payload.passed;
          next.verificationRevised = payload.revised;
          if (payload.citations?.length) {
            next.citations = payload.citations;
          }
          next.events = [...prev.events, item];
          return next;
        }
        case "final_response": {
          const payload = item.data as SSEPayloadMap["final_response"];
          next.finalResponse = payload.response;
          next.telemetry = payload.telemetry;
          next.citations = payload.response.citations || prev.citations;
          next.route = payload.response.route ?? prev.route;
          next.streamedAnswer = payload.response.answer;
          next.elapsedMs = Math.round(payload.telemetry.total_latency_ms || arrivalMs);
          next.isStreaming = false;
          next.events = [...prev.events, item];
          return next;
        }
        case "error": {
          const payload = item.data as SSEPayloadMap["error"];
          next.error = payload;
          next.isStreaming = false;
          next.events = [...prev.events, item];
          return next;
        }
        default: {
          next.events = [...prev.events, item];
          return next;
        }
      }
    });
  }, []);

  const runQuery = useCallback(
    async (params: StreamQueryParams) => {
      if (abortRef.current) {
        abortRef.current.abort();
      }
      const controller = new AbortController();
      abortRef.current = controller;
      const started = performance.now();
      startPerfRef.current = started;
      lastSpanPerfRef.current = started;

      setState({
        ...INITIAL_STATE,
        isStreaming: true,
        startedAtMs: Date.now(),
      });

      let seq = 0;

      try {
        const response = await fetch("/api/v1/query/stream", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "text/event-stream",
          },
          body: JSON.stringify(params),
          signal: controller.signal,
        });

        if (!response.ok) {
          const detail = await response.text().catch(() => response.statusText);
          setState((prev) => ({
            ...prev,
            isStreaming: false,
            error: {
              code: `http_${response.status}`,
              message: detail || `Request failed with status ${response.status}`,
              recoverable: response.status >= 500 || response.status === 429,
            },
          }));
          return;
        }

        if (!response.body) {
          setState((prev) => ({
            ...prev,
            isStreaming: false,
            error: {
              code: "empty_body",
              message: "Streaming response body was empty.",
              recoverable: true,
            },
          }));
          return;
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() ?? "";

          for (const frame of frames) {
            if (!frame.trim()) continue;
            try {
              const eventItem = parseSSEBlock(frame, seq++);
              if (eventItem) applyEvent(eventItem);
            } catch (err) {
              console.warn("Failed to parse SSE frame:", frame, err);
            }
          }
        }

        buffer += decoder.decode();
        if (buffer.trim()) {
          try {
            const eventItem = parseSSEBlock(buffer, seq++);
            if (eventItem) applyEvent(eventItem);
          } catch (err) {
            console.warn("Failed to parse trailing SSE frame:", err);
          }
        }

        setState((prev) => (prev.isStreaming ? { ...prev, isStreaming: false } : prev));
      } catch (err) {
        if (controller.signal.aborted) {
          return;
        }
        setState((prev) => ({
          ...prev,
          isStreaming: false,
          error: {
            code: "network_error",
            message: err instanceof Error ? err.message : String(err),
            recoverable: true,
          },
        }));
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
      }
    },
    [applyEvent]
  );

  return { state, runQuery, cancelQuery, reset };
}
