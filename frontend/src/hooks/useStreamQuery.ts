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
  events: StreamEventItem[];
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
  events: [],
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

function parseSSEBlock(
  block: string,
  seq: number
): StreamEventItem | null {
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

export function useStreamQuery() {
  const [state, setState] = useState<StreamQueryState>(INITIAL_STATE);
  const abortRef = useRef<AbortController | null>(null);

  const cancelQuery = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
      setState((prev) => ({
        ...prev,
        isStreaming: false,
        cancelled: true,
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
    setState((prev) => {
      const next: StreamQueryState = {
        ...prev,
        requestId: item.request_id || prev.requestId,
      };

      switch (item.event) {
        case "token": {
          const payload = item.data as SSEPayloadMap["token"];
          next.streamedAnswer = prev.streamedAnswer + (payload.text || "");
          // Keep token deltas out of the visual trace list so timeline stays readable.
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

      setState({
        ...INITIAL_STATE,
        isStreaming: true,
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

        // Flush any trailing block without closing double newline.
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
