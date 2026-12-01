"""Bounded async inference queue with freshness priority, backpressure, and strict deadlines."""

import asyncio
import heapq
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable

from nse_assistant.ai.coordinator import CoordinatedDecision, EventDrivenIntelligenceCoordinator
from nse_assistant.ai.schemas import MarketIntelligenceInput
from nse_assistant.analysis.ranker import DataFreshness, OpportunityCandidate
from nse_assistant.models import IST


@dataclass(order=True)
class _QueuedRequest:
    # Lower sort_key = higher priority: (-ranking_score, -timestamp)
    sort_key: tuple[float, float]
    seq: int
    deadline_ist: datetime = field(compare=False)
    snapshot: MarketIntelligenceInput = field(compare=False)
    candidate: OpportunityCandidate = field(compare=False)
    latest_price_fn: Callable[[str], float | None] = field(compare=False)
    freshness_fn: Callable[[], DataFreshness] = field(compare=False)
    available_capital_fn: Callable[[], float] = field(compare=False)
    required_capital_inr: float = field(compare=False)
    on_complete: Callable[[CoordinatedDecision], Awaitable[None] | None] | None = field(
        default=None, compare=False
    )


class AsyncInferenceQueue:
    """Non-blocking priority queue ensuring monitoring/risk never wait on AI."""

    def __init__(
        self,
        coordinator: EventDrivenIntelligenceCoordinator,
        *,
        max_queue_size: int = 8,
        max_concurrent: int = 1,
    ) -> None:
        self.coordinator = coordinator
        self.max_queue_size = max_queue_size
        self.max_concurrent = max_concurrent
        self._heap: list[_QueuedRequest] = []
        self._seq = 0
        self._event = asyncio.Event()
        self._stop = asyncio.Event()
        self._workers: list[asyncio.Task] = []
        self.dropped_backpressure = 0
        self.dropped_deadline = 0
        self.completed_decisions: list[CoordinatedDecision] = []

    def enqueue(
        self,
        *,
        snapshot: MarketIntelligenceInput,
        candidate: OpportunityCandidate,
        deadline_ist: datetime,
        latest_price_fn: Callable[[str], float | None],
        freshness_fn: Callable[[], DataFreshness],
        available_capital_fn: Callable[[], float],
        required_capital_inr: float,
        on_complete: Callable[[CoordinatedDecision], Awaitable[None] | None] | None = None,
    ) -> bool:
        """Enqueue candidate; evicts lowest-priority item if queue is full."""
        now = datetime.now(IST)
        if now >= deadline_ist:
            self.dropped_deadline += 1
            return False

        self._seq += 1
        item = _QueuedRequest(
            sort_key=(-candidate.ranking_score, -candidate.detected_at_ist.timestamp()),
            seq=self._seq,
            deadline_ist=deadline_ist,
            snapshot=snapshot,
            candidate=candidate,
            latest_price_fn=latest_price_fn,
            freshness_fn=freshness_fn,
            available_capital_fn=available_capital_fn,
            required_capital_inr=required_capital_inr,
            on_complete=on_complete,
        )

        if len(self._heap) >= self.max_queue_size:
            # Evict lowest-priority (largest sort_key) if new item has higher priority
            worst = max(self._heap, key=lambda x: x.sort_key)
            if item.sort_key < worst.sort_key:
                self._heap.remove(worst)
                heapq.heapify(self._heap)
                self.dropped_backpressure += 1
            else:
                self.dropped_backpressure += 1
                return False

        heapq.heappush(self._heap, item)
        self._event.set()
        return True

    def start(self) -> None:
        self._stop.clear()
        self._workers = [
            asyncio.create_task(self._worker_loop()) for _ in range(self.max_concurrent)
        ]

    async def stop(self) -> None:
        self._stop.set()
        self._event.set()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
            self._workers.clear()

    async def drain_once(self, now_fn: Callable[[], datetime] | None = None) -> list[CoordinatedDecision]:
        """Process all currently queued items (useful for deterministic tests)."""
        results: list[CoordinatedDecision] = []
        while self._heap:
            item = heapq.heappop(self._heap)
            now = now_fn() if now_fn else datetime.now(IST)
            if now >= item.deadline_ist:
                self.dropped_deadline += 1
                continue
            dec = await self.coordinator.evaluate_shortlist(
                snapshot=item.snapshot,
                candidate=item.candidate,
                latest_price=item.latest_price_fn(item.candidate.instrument_key),
                current_freshness=item.freshness_fn(),
                available_capital_inr=item.available_capital_fn(),
                required_capital_inr=item.required_capital_inr,
                now_ist=now,
            )
            post_now = now_fn() if now_fn else datetime.now(IST)
            if post_now >= item.deadline_ist:
                self.dropped_deadline += 1
                dec = CoordinatedDecision(
                    candidate_id=dec.candidate_id,
                    symbol=dec.symbol,
                    advisory_mode=dec.advisory_mode,
                    ai_assessment=dec.ai_assessment,
                    ai_unavailable_reason="Discarded: exceeded assessment deadline.",
                    revalidated_safe=False,
                    revalidation_reason="Assessment deadline expired during inference.",
                )
            self.completed_decisions.append(dec)
            results.append(dec)
            if item.on_complete:
                maybe = item.on_complete(dec)
                if asyncio.iscoroutine(maybe):
                    await maybe
        return results

    async def _worker_loop(self) -> None:
        while not self._stop.is_set():
            if not self._heap:
                self._event.clear()
                await self._event.wait()
                continue
            await self.drain_once()
