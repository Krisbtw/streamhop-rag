"""Async benchmark runner comparing StreamHop Agentic RAG vs Naive RAG baseline."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

# Allow running either as `python -m eval.run_eval` or `python eval/run_eval.py`.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.scoring import (  # noqa: E402
    BenchmarkQuestion,
    BlindLLMJudge,
    JudgeConfig,
    JudgeMetrics,
    paired_bootstrap_ci,
    percentile,
    score_deterministic,
)


def _load_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _env(key: str, dotenv: dict[str, str], default: str = "") -> str:
    return os.environ.get(key) or dotenv.get(key) or default


def _resolve_judge_config(dotenv: dict[str, str]) -> tuple[JudgeConfig | None, bool]:
    """Select an independent judge model (prefer EVAL_JUDGE_*, else FALLBACK_LLM_*, else PRIMARY)."""
    primary_model = _env("PRIMARY_LLM_MODEL", dotenv, "gemini-2.5-flash")

    explicit_key = _env("EVAL_JUDGE_API_KEY", dotenv)
    explicit_url = _env("EVAL_JUDGE_BASE_URL", dotenv)
    explicit_model = _env("EVAL_JUDGE_MODEL", dotenv)
    if explicit_url and explicit_model:
        same_family = _same_model_family(explicit_model, primary_model)
        return (
            JudgeConfig(base_url=explicit_url, api_key=explicit_key, model=explicit_model),
            same_family,
        )

    fallback_key = _env("FALLBACK_LLM_API_KEY", dotenv)
    fallback_url = _env("FALLBACK_LLM_BASE_URL", dotenv, "https://api.groq.com/openai/v1")
    fallback_model = _env("FALLBACK_LLM_MODEL", dotenv, "llama-3.3-70b-versatile")
    if fallback_key:
        same_family = _same_model_family(fallback_model, primary_model)
        return (
            JudgeConfig(base_url=fallback_url, api_key=fallback_key, model=fallback_model),
            same_family,
        )

    primary_key = _env("PRIMARY_LLM_API_KEY", dotenv)
    primary_url = _env(
        "PRIMARY_LLM_BASE_URL",
        dotenv,
        "https://generativelanguage.googleapis.com/v1beta/openai",
    )
    if primary_key:
        return (
            JudgeConfig(base_url=primary_url, api_key=primary_key, model=primary_model),
            True,
        )

    return None, False


def _same_model_family(model_a: str, model_b: str) -> bool:
    family_a = model_a.lower().split("-")[0].split("/")[-1]
    family_b = model_b.lower().split("-")[0].split("/")[-1]
    return family_a == family_b


def _load_questions(dataset_path: Path, limit: int | None) -> list[BenchmarkQuestion]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected JSON array in {dataset_path}")
    questions = [BenchmarkQuestion.model_validate(item) for item in raw]
    return questions[:limit] if limit is not None else questions


def _load_checkpoint(checkpoint_path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    if not checkpoint_path.exists():
        return records
    for line in checkpoint_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        records[(str(item["id"]), str(item["mode"]))] = item
    return records


def _append_checkpoint(checkpoint_path: Path, record: dict[str, Any]) -> None:
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    with checkpoint_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


_QUERY_RETRY_BACKOFF_SECONDS = (20.0, 40.0)


async def _run_single_query(
    *,
    client: httpx.AsyncClient,
    backend_url: str,
    question: BenchmarkQuestion,
    mode: str,
    judge: BlindLLMJudge | None,
    delay_seconds: float,
) -> dict[str, Any]:
    started = time.perf_counter()
    resp: httpx.Response | None = None
    for attempt in range(len(_QUERY_RETRY_BACKOFF_SECONDS) + 1):
        resp = await client.post(
            f"{backend_url.rstrip('/')}/api/v1/query",
            json={
                "query": question.query,
                "mode": mode,
                "bypass_cache": True,
                "simulate_primary_failure": False,
            },
        )
        if resp.status_code in {429, 503} and attempt < len(_QUERY_RETRY_BACKOFF_SECONDS):
            wait_s = _QUERY_RETRY_BACKOFF_SECONDS[attempt]
            print(
                f"     HTTP {resp.status_code} on {question.id} [{mode}]; "
                f"retrying in {wait_s:.0f}s (attempt {attempt + 1}/{len(_QUERY_RETRY_BACKOFF_SECONDS)})"
            )
            await asyncio.sleep(wait_s)
            continue
        resp.raise_for_status()
        break
    assert resp is not None
    payload = resp.json()
    wall_ms = round((time.perf_counter() - started) * 1000.0, 2)

    answer = str(payload.get("answer", ""))
    citations = list(payload.get("citations", []))
    telemetry = dict(payload.get("telemetry", {}))
    actual_route = payload.get("route")

    det = score_deterministic(
        question=question,
        answer=answer,
        citations=citations,
        actual_route=str(actual_route) if actual_route is not None else None,
        mode=mode,
    )

    judge_result: JudgeMetrics | None = None
    judge_error: str | None = None
    if judge is not None:
        try:
            judge_result = await judge.evaluate(
                question=question,
                candidate_answer=answer,
                citations=citations,
            )
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            judge_error = str(exc)

    if delay_seconds > 0:
        await asyncio.sleep(delay_seconds)

    return {
        "id": question.id,
        "category": question.category,
        "mode": mode,
        "query": question.query,
        "expected_route": question.expected_route,
        "actual_route": actual_route,
        "answer": answer,
        "citations_count": len(citations),
        "cited_sources": [c.get("filename") for c in citations],
        "deterministic": det.model_dump(),
        "judge": judge_result.model_dump() if judge_result is not None else None,
        "judge_error": judge_error,
        "telemetry": {
            "total_latency_ms": float(telemetry.get("total_latency_ms") or wall_ms),
            "retrieval_latency_ms": float(telemetry.get("retrieval_latency_ms") or 0.0),
            "rerank_latency_ms": float(telemetry.get("rerank_latency_ms") or 0.0),
            "llm_latency_ms": float(telemetry.get("llm_latency_ms") or 0.0),
            "hops_executed": int(telemetry.get("hops_executed") or 0),
            "rewrites_executed": int(telemetry.get("rewrites_executed") or 0),
            "total_tokens": int(telemetry.get("total_tokens") or 0),
            "active_provider": telemetry.get("active_provider"),
            "active_model": telemetry.get("active_model"),
            "failover_occurred": bool(telemetry.get("failover_occurred", False)),
            "internal_verifier_score": telemetry.get("faithfulness_score"),
            "index_version": telemetry.get("index_version"),
        },
    }


async def _run_cache_speedup_probe(
    *,
    client: httpx.AsyncClient,
    backend_url: str,
    questions: list[BenchmarkQuestion],
    probe_count: int,
    delay_seconds: float,
) -> dict[str, Any]:
    """Measure cold vs warm-cache latency on semantic paraphrases in AGENTIC mode."""
    candidates = [q for q in questions if q.paraphrase][:probe_count]
    if not candidates:
        return {"ran": False, "samples": 0}

    cold_latencies: list[float] = []
    warm_latencies: list[float] = []
    hits = 0
    similarities: list[float] = []

    for q in candidates:
        cold_resp = await client.post(
            f"{backend_url.rstrip('/')}/api/v1/query",
            json={"query": q.query, "mode": "agentic", "bypass_cache": False},
        )
        cold_resp.raise_for_status()
        cold_tel = cold_resp.json().get("telemetry", {})
        cold_latencies.append(float(cold_tel.get("total_latency_ms") or 0.0))

        warm_resp = await client.post(
            f"{backend_url.rstrip('/')}/api/v1/query",
            json={"query": q.paraphrase, "mode": "agentic", "bypass_cache": False},
        )
        warm_resp.raise_for_status()
        warm_tel = warm_resp.json().get("telemetry", {})
        warm_latencies.append(float(warm_tel.get("total_latency_ms") or 0.0))
        if warm_tel.get("cache_hit"):
            hits += 1
        if warm_tel.get("cache_similarity") is not None:
            similarities.append(float(warm_tel["cache_similarity"]))

        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

    cold_p50 = percentile(cold_latencies, 50)
    warm_p50 = percentile(warm_latencies, 50)
    speedup = round(cold_p50 / warm_p50, 2) if warm_p50 > 0 else 0.0

    return {
        "ran": True,
        "samples": len(candidates),
        "cache_hits": hits,
        "cache_hit_rate": round(hits / len(candidates), 4),
        "mean_similarity": (
            round(sum(similarities) / len(similarities), 4) if similarities else None
        ),
        "cold_p50_ms": cold_p50,
        "warm_p50_ms": warm_p50,
        "latency_speedup_x": speedup,
    }


def _aggregate_mode(records: list[dict[str, Any]]) -> dict[str, Any]:
    if not records:
        return {"count": 0}

    def _mean(vals: list[float]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    det_list = [r["deterministic"] for r in records]
    tel_list = [r["telemetry"] for r in records]
    judge_list = [r["judge"] for r in records if r.get("judge") is not None]

    latencies = [float(t["total_latency_ms"]) for t in tel_list]
    tokens = [float(t["total_tokens"]) for t in tel_list]
    route_matches = [
        float(d["route_match"]) for d in det_list if d.get("route_match") is not None
    ]
    abstentions = [
        float(d["abstention_correct"])
        for d in det_list
        if d.get("abstention_correct") is not None
    ]

    summary: dict[str, Any] = {
        "count": len(records),
        "doc_recall": _mean([float(d["doc_recall"]) for d in det_list]),
        "all_sources_hit_rate": _mean([float(d["all_sources_hit"]) for d in det_list]),
        "mrr": _mean([float(d["mrr"]) for d in det_list]),
        "fact_recall": _mean([float(d["fact_recall"]) for d in det_list]),
        "citation_validity": _mean([float(d["citation_validity"]) for d in det_list]),
        "route_accuracy": _mean(route_matches) if route_matches else None,
        "abstention_accuracy": _mean(abstentions) if abstentions else None,
        "latency_mean_ms": round(sum(latencies) / len(latencies), 2),
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p95_ms": percentile(latencies, 95),
        "avg_tokens": round(sum(tokens) / len(tokens), 1),
        "avg_hops": round(
            sum(int(t["hops_executed"]) for t in tel_list) / len(tel_list), 2
        ),
        "rewrite_rate": round(
            sum(1 for t in tel_list if int(t["rewrites_executed"]) > 0) / len(tel_list),
            4,
        ),
        "failover_count": sum(1 for t in tel_list if t.get("failover_occurred")),
    }

    if judge_list:
        summary["judge_evaluated_count"] = len(judge_list)
        summary["faithfulness"] = _mean([float(j["faithfulness"]) for j in judge_list])
        summary["answer_correctness"] = _mean(
            [float(j["answer_correctness"]) for j in judge_list]
        )
        summary["citation_precision"] = _mean(
            [float(j["citation_precision"]) for j in judge_list]
        )
    else:
        summary["judge_evaluated_count"] = 0
        summary["faithfulness"] = None
        summary["answer_correctness"] = None
        summary["citation_precision"] = None

    return summary


def build_report(
    *,
    records: list[dict[str, Any]],
    health: dict[str, Any],
    judge_meta: dict[str, Any],
    cache_probe: dict[str, Any],
    dataset_path: Path,
) -> dict[str, Any]:
    """Assemble the complete Phase 4 JSON report consumed by GET /api/v1/benchmarks/latest."""
    by_mode: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_cat_mode: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for rec in records:
        by_mode[rec["mode"]].append(rec)
        by_cat_mode[rec["category"]][rec["mode"]].append(rec)

    agentic_by_id = {r["id"]: r for r in by_mode["agentic"]}
    naive_by_id = {r["id"]: r for r in by_mode["naive"]}
    common_ids = sorted(set(agentic_by_id) & set(naive_by_id))

    paired_comparisons: list[dict[str, Any]] = []
    for metric_name, extractor in (
        ("doc_recall", lambda r: float(r["deterministic"]["doc_recall"])),
        ("all_sources_hit", lambda r: float(r["deterministic"]["all_sources_hit"])),
        ("fact_recall", lambda r: float(r["deterministic"]["fact_recall"])),
        ("citation_validity", lambda r: float(r["deterministic"]["citation_validity"])),
    ):
        ci = paired_bootstrap_ci(
            metric_name=metric_name,
            agentic_values=[extractor(agentic_by_id[qid]) for qid in common_ids],
            naive_values=[extractor(naive_by_id[qid]) for qid in common_ids],
        )
        paired_comparisons.append(ci.model_dump())

    judge_common = [
        qid
        for qid in common_ids
        if agentic_by_id[qid].get("judge") and naive_by_id[qid].get("judge")
    ]
    if judge_common:
        for metric_name in ("faithfulness", "answer_correctness", "citation_precision"):
            ci = paired_bootstrap_ci(
                metric_name=metric_name,
                agentic_values=[
                    float(agentic_by_id[qid]["judge"][metric_name])
                    for qid in judge_common
                ],
                naive_values=[
                    float(naive_by_id[qid]["judge"][metric_name])
                    for qid in judge_common
                ],
            )
            paired_comparisons.append(ci.model_dump())

    by_category_summary = {
        cat: {
            "agentic": _aggregate_mode(mode_map.get("agentic", [])),
            "naive": _aggregate_mode(mode_map.get("naive", [])),
        }
        for cat, mode_map in sorted(by_cat_mode.items())
    }

    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "dataset": str(dataset_path.as_posix()),
        "total_questions": len(common_ids),
        "system_health": health,
        "judge": judge_meta,
        "summary": {
            "agentic": _aggregate_mode(by_mode["agentic"]),
            "naive": _aggregate_mode(by_mode["naive"]),
        },
        "paired_bootstrap_95ci": paired_comparisons,
        "by_category": by_category_summary,
        "cache_speedup_probe": cache_probe,
        "results": sorted(records, key=lambda r: (r["id"], r["mode"])),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run StreamHop Agentic vs Naive RAG benchmark.")
    parser.add_argument("--backend-url", default="http://localhost:8000")
    parser.add_argument("--dataset", default="eval/benchmark_queries.json")
    parser.add_argument("--output", default="eval/results/latest.json")
    parser.add_argument("--checkpoint", default="eval/results/checkpoint.jsonl")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--delay", type=float, default=0.5, help="Pacing delay between queries (s).")
    parser.add_argument("--cache-probes", type=int, default=5)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--fresh", action="store_true", help="Ignore existing checkpoint file.")
    args = parser.parse_args()

    dotenv = _load_dotenv(REPO_ROOT / ".env")
    dataset_path = Path(args.dataset)
    output_path = Path(args.output)
    checkpoint_path = Path(args.checkpoint)

    if args.fresh and checkpoint_path.exists():
        checkpoint_path.unlink()

    questions = _load_questions(dataset_path, args.limit)
    completed = _load_checkpoint(checkpoint_path)

    judge: BlindLLMJudge | None = None
    judge_meta: dict[str, Any] = {"enabled": False, "model": None, "same_family_warning": False}
    if not args.no_judge:
        judge_cfg, same_family = _resolve_judge_config(dotenv)
        if judge_cfg is not None:
            judge = BlindLLMJudge(judge_cfg)
            judge_meta = {
                "enabled": True,
                "model": judge_cfg.model,
                "base_url": judge_cfg.base_url,
                "same_family_warning": same_family,
            }

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
        health_resp = await client.get(f"{args.backend_url.rstrip('/')}/api/v1/system/health")
        health_resp.raise_for_status()
        health = health_resp.json()

        total_tasks = len(questions) * 2
        done_count = 0
        for q in questions:
            for mode in ("naive", "agentic"):
                done_count += 1
                key = (q.id, mode)
                if key in completed:
                    print(f"[{done_count}/{total_tasks}] SKIP (checkpoint) {q.id} [{mode}]")
                    continue

                print(f"[{done_count}/{total_tasks}] RUN  {q.id} ({q.category}) [{mode}]")
                rec = await _run_single_query(
                    client=client,
                    backend_url=args.backend_url,
                    question=q,
                    mode=mode,
                    judge=judge,
                    delay_seconds=args.delay,
                )
                completed[key] = rec
                _append_checkpoint(checkpoint_path, rec)

        cache_probe = await _run_cache_speedup_probe(
            client=client,
            backend_url=args.backend_url,
            questions=questions,
            probe_count=args.cache_probes,
            delay_seconds=args.delay,
        )

    if judge is not None:
        await judge.aclose()

    valid_ids = {q.id for q in questions}
    final_records = [rec for (qid, _), rec in completed.items() if qid in valid_ids]
    report = build_report(
        records=final_records,
        health=health,
        judge_meta=judge_meta,
        cache_probe=cache_probe,
        dataset_path=dataset_path,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved benchmark report -> {output_path} ({len(final_records)} mode-runs)")


if __name__ == "__main__":
    asyncio.run(main())
