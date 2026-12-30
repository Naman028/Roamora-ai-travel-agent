"""Offline before/after benchmark; run as a module, never against the final suite.

The baseline reproduces the former await-on-server-loop call in this artifact
tool only. It is not an alternative serving implementation.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import platform
import statistics
import threading
import time
from pathlib import Path
from uuid import UUID

import httpx
import psutil

from backend.evaluation.fixtures import blocked_external_network, controlled_application_clock, controlled_provider_services
from backend.evaluation.loading import load_application_states, load_provider_fixtures, load_suite
from backend.evaluation.runner import _trace_application_generation
from backend.app.features.accounts import service as account_service
from backend.app.features.accounts.auth import require_identity
from backend.app.features.accounts.contracts import ConversationList
from backend.app.main import app
from backend.app.models.chat_models import ChatRequest, ChatResponse, DashboardPayload
from backend.app.services import ai_model_service, generation_service
from backend.app.services.inference_scheduler import InferenceScheduler


def distribution(values: list[float]) -> dict[str, float]:
    return {"mean": statistics.mean(values), "median": statistics.median(values), "p95_nearest_rank": sorted(values)[math.ceil(0.95 * len(values)) - 1]}


async def benchmark(output: Path, samples: int, live: bool) -> None:
    scheduler = InferenceScheduler()
    original_scheduler = generation_service.get_inference_scheduler
    generation_service.get_inference_scheduler = lambda: scheduler
    original_generation = generation_service.generate_travel_response
    original_history = account_service.list_conversations

    async def verified_identity() -> UUID:
        return UUID(int=1)

    app.dependency_overrides[require_identity] = verified_identity
    account_service.list_conversations = lambda owner, offset: ConversationList(items=[])
    case = load_suite("development").cases[0]
    fixture = load_provider_fixtures()[case.turns[0].provider_fixture_id]
    state = load_application_states().fixtures[0]
    rows: list[dict] = []
    queue_times: list[float] = []
    active_queue_times: list[float] = []
    submitted_at = 0.0

    async def measured_generation(request: ChatRequest) -> ChatResponse:
        active_queue_times.append(time.perf_counter() - submitted_at)
        if live:
            return await original_generation(request)
        time.sleep(0.15)  # noqa: ASYNC251  stands in for a model that blocks its thread
        return ChatResponse(
            session_id=request.session_id,
            selected_model=request.model_variant,
            adapter_loaded=request.model_variant == "fine_tuned",
            parse_success=True,
            fallback_used=False,
            retry_used=False,
            assistant_message="Benchmark double",
            dashboard_payload=DashboardPayload(intent="itinerary_generation"),
        )

    generation_service.generate_travel_response = measured_generation
    cold_load_seconds = None
    torch = None
    peak_rss = [psutil.Process().memory_info().rss]
    stop_sampling = threading.Event()

    def sample_memory() -> None:
        process = psutil.Process()
        while not stop_sampling.wait(0.01):
            peak_rss[0] = max(peak_rss[0], process.memory_info().rss)

    sampler = threading.Thread(target=sample_memory, daemon=True)
    sampler.start()
    try:
        if live:
            import torch as torch_module

            torch = torch_module
            assert torch.cuda.is_available(), "live benchmark requires CUDA"
            started = time.perf_counter()
            with blocked_external_network():
                await asyncio.to_thread(ai_model_service.preload_model, "fine_tuned")
            cold_load_seconds = time.perf_counter() - started
        loaded_identity = id(ai_model_service._loaded_model)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://benchmark") as client:
            for mode in ("before_server_loop", "after_single_worker"):
                for sample in range(samples):
                    probe_delays: dict[str, float] = {}

                    async def probe(path: str, probe_delays: dict[str, float] = probe_delays) -> None:
                        due = time.perf_counter() + 0.01
                        await asyncio.sleep(0.01)
                        response = await client.get(path)
                        assert response.status_code == 200
                        probe_delays[path] = time.perf_counter() - due

                    probes = [asyncio.create_task(probe(path)) for path in ("/health", "/account/conversations")]
                    await asyncio.sleep(0)
                    active_queue_times.clear()
                    request = ChatRequest(session_id=f"benchmark-{mode}-{sample}", message=case.turns[0].message, model_variant="fine_tuned", max_new_tokens=state.max_new_tokens)
                    if torch is not None:
                        torch.cuda.reset_peak_memory_stats()
                    peak_rss[0] = psutil.Process().memory_info().rss
                    submitted_at = time.perf_counter()
                    with blocked_external_network(), controlled_provider_services(fixture), controlled_application_clock(state.fixed_utc), _trace_application_generation() as trace:
                        if mode == "before_server_loop":
                            response = await asyncio.wait_for(measured_generation(request), 120)
                        else:
                            response = await generation_service.run_travel_generation(request, request_id=f"benchmark-{sample}")
                    latency = time.perf_counter() - submitted_at
                    await asyncio.gather(*probes)
                    row = {
                        "mode": mode,
                        "sample": sample,
                        "latency_seconds": latency,
                        "queue_seconds": active_queue_times[0],
                        "scheduled_probe_delay_seconds": probe_delays,
                        "peak_rss_bytes_sampled": peak_rss[0],
                        "peak_vram_allocated_bytes": torch.cuda.max_memory_allocated() if torch else None,
                        "generation_attempts": trace.attempts,
                        "model_cache_hits": trace.model_cache_hits,
                        "prompt_sha256": trace.prompt_hashes,
                        "raw_output_sha256": [hashlib.sha256(value.encode()).hexdigest() for value in trace.raw_outputs],
                        "selected_model": response.selected_model,
                        "fallback_used": response.fallback_used,
                        "retry_used": response.retry_used,
                        "model_object_reused": id(ai_model_service._loaded_model) == loaded_identity,
                    }
                    rows.append(row)
                    print(json.dumps(row), flush=True)

        # Measure actual admitted queue wait independently of model execution.
        async def queued_operation() -> ChatResponse:
            queue_times.append(time.perf_counter() - submitted_at)
            time.sleep(0.15)  # noqa: ASYNC251  stands in for a model that blocks its thread
            return await measured_generation(ChatRequest(message="Plan a trip", model_variant="base")) if not live else response

        for _ in range(samples):
            submitted_at = time.perf_counter()
            first = asyncio.create_task(scheduler.run(queued_operation, request_id="queue-first", timeout=3))
            second = asyncio.create_task(scheduler.run(queued_operation, request_id="queue-second", timeout=3))
            await asyncio.gather(first, second)
        summaries = {}
        for mode in ("before_server_loop", "after_single_worker"):
            selected = [row for row in rows if row["mode"] == mode]
            summaries[mode] = {
                "latency_seconds": distribution([row["latency_seconds"] for row in selected]),
                "queue_seconds": distribution([row["queue_seconds"] for row in selected]),
                "peak_rss_bytes_sampled": max(row["peak_rss_bytes_sampled"] for row in selected),
                "peak_vram_allocated_bytes": max((row["peak_vram_allocated_bytes"] or 0) for row in selected),
                "scheduled_probe_delay_seconds": {
                    path: distribution([row["scheduled_probe_delay_seconds"][path] for row in selected]) for path in ("/health", "/account/conversations")
                },
            }
        payload = {
            "kind": "real_v1_gpu_fixture_providers" if live else "synthetic_blocking_150ms",
            "python": platform.python_version(),
            "platform": platform.platform(),
            "samples_per_mode": samples,
            "cold_load_seconds_excluded": cold_load_seconds,
            "rows": rows,
            "summary": summaries,
            "queue_pressure_seconds": distribution(queue_times),
            "limitations": [
                "Low sample count; p95 is nearest rank, not a production tail estimate.",
                "Probes include event-loop scheduling delay from their scheduled arrival.",
                "Identity and history storage are test doubles; no live Supabase/PG validation.",
                "Host RSS sampled at 10ms; GPU allocation from Torch, not full device occupancy.",
            ],
        }
        (output / "report.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    finally:
        stop_sampling.set()
        sampler.join(1)
        generation_service.generate_travel_response = original_generation
        generation_service.get_inference_scheduler = original_scheduler
        account_service.list_conversations = original_history
        app.dependency_overrides.pop(require_identity, None)
        if await scheduler.close() and live:
            await asyncio.to_thread(ai_model_service.unload_models)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    logging.basicConfig(level=logging.ERROR)
    asyncio.run(benchmark(args.output, args.samples, args.live))
