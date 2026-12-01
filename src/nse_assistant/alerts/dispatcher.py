"""Priority notification queue with persistent delivery state, retries, and latency metrics."""

import asyncio
import heapq
import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
from typing import Awaitable, Callable

from pydantic import BaseModel
from telegram.error import NetworkError, RetryAfter, TelegramError

from nse_assistant.models import IST
from nse_assistant.storage.sqlite_store import SQLiteStore


class NotificationPriority(IntEnum):
    CRITICAL_EXIT = 0
    HEALTH = 1
    ENTRY = 2
    REPORT = 3


class LatencyMetrics(BaseModel):
    event_id: str
    priority: int
    detection_to_creation_ms: float
    creation_to_dispatch_ms: float
    api_ack_ms: float
    device_delivery_ms: float | None = None  # Unobservable via Telegram Bot API


@dataclass(order=True)
class _QueuedNotification:
    priority: int
    seq: int
    event_id: str = field(compare=False)
    chat_id: int = field(compare=False)
    text: str = field(compare=False)
    reply_markup: object | None = field(default=None, compare=False)
    detected_at_ist: datetime = field(default_factory=lambda: datetime.now(IST), compare=False)
    created_at_ist: datetime = field(default_factory=lambda: datetime.now(IST), compare=False)


SendFn = Callable[[int, str, object | None], Awaitable[object]]


class PriorityNotificationDispatcher:
    """Non-blocking, persistent, deduplicated Telegram notification dispatcher."""

    def __init__(
        self,
        store: SQLiteStore,
        send_fn: SendFn,
        *,
        max_retries: int = 3,
        health_cooldown_sec: float = 60.0,
    ) -> None:
        self.store = store
        self.send_fn = send_fn
        self.max_retries = max_retries
        self.health_cooldown_sec = health_cooldown_sec

        self._heap: list[_QueuedNotification] = []
        self._seq = 0
        self._event = asyncio.Event()
        self._stop = asyncio.Event()
        self._worker_task: asyncio.Task | None = None
        self._last_health_sent: dict[str, float] = {}
        self.latency_records: list[LatencyMetrics] = []
        self.duplicates_suppressed = 0

    def enqueue(
        self,
        *,
        event_id: str,
        chat_id: int,
        priority: NotificationPriority,
        text: str,
        reply_markup: object | None = None,
        detected_at_ist: datetime | None = None,
        health_key: str | None = None,
    ) -> bool:
        """Persist and queue notification; suppresses duplicate event_ids and rapid health spam."""
        now_ist = datetime.now(IST)
        if priority == NotificationPriority.HEALTH and health_key:
            last = self._last_health_sent.get(health_key)
            if last is not None and (time.monotonic() - last) < self.health_cooldown_sec:
                return False
            self._last_health_sent[health_key] = time.monotonic()

        try:
            self.store._conn.execute(
                """
                INSERT INTO notifications (
                    event_id, session_date, priority, status, payload_json, attempts, created_at_ist
                )
                VALUES (?, ?, ?, 'PENDING', ?, 0, ?)
                """,
                (
                    event_id,
                    now_ist.date().isoformat(),
                    int(priority),
                    json.dumps({"chat_id": chat_id, "text": text}),
                    now_ist.isoformat(),
                ),
            )
            self.store._conn.commit()
        except sqlite3.IntegrityError:
            self.duplicates_suppressed += 1
            return False

        self._seq += 1
        det_ts = detected_at_ist or now_ist
        heapq.heappush(
            self._heap,
            _QueuedNotification(
                priority=int(priority),
                seq=self._seq,
                event_id=event_id,
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
                detected_at_ist=det_ts,
                created_at_ist=now_ist,
            ),
        )
        self._event.set()
        return True

    async def drain_once(self) -> int:
        """Dispatch all queued notifications in priority order."""
        sent_count = 0
        while self._heap:
            item = heapq.heappop(self._heap)
            ok = await self._dispatch_with_retry(item)
            if ok:
                sent_count += 1
        return sent_count

    async def _dispatch_with_retry(self, item: _QueuedNotification) -> bool:
        t_dispatch = datetime.now(IST)
        det_to_create = max(
            0.0, (item.created_at_ist - item.detected_at_ist).total_seconds() * 1000.0
        )
        create_to_dispatch = max(
            0.0, (t_dispatch - item.created_at_ist).total_seconds() * 1000.0
        )

        last_err = ""
        for attempt in range(1, self.max_retries + 1):
            t_api0 = time.perf_counter()
            try:
                await self.send_fn(item.chat_id, item.text, item.reply_markup)
                api_ack_ms = round((time.perf_counter() - t_api0) * 1000.0, 2)
                self.store._conn.execute(
                    """
                    UPDATE notifications
                    SET status = 'SENT', attempts = ?, dispatched_at_ist = ?, last_error = ''
                    WHERE event_id = ?
                    """,
                    (attempt, datetime.now(IST).isoformat(), item.event_id),
                )
                self.store._conn.commit()
                self.latency_records.append(
                    LatencyMetrics(
                        event_id=item.event_id,
                        priority=item.priority,
                        detection_to_creation_ms=round(det_to_create, 2),
                        creation_to_dispatch_ms=round(create_to_dispatch, 2),
                        api_ack_ms=api_ack_ms,
                        device_delivery_ms=None,
                    )
                )
                return True
            except RetryAfter as exc:
                last_err = f"RetryAfter {exc.retry_after}s"
                await asyncio.sleep(min(float(exc.retry_after), 2.0))
            except (NetworkError, TelegramError, OSError) as exc:
                last_err = str(exc)
                await asyncio.sleep(0.05 * attempt)

        self.store._conn.execute(
            """
            UPDATE notifications
            SET status = 'FAILED', attempts = ?, last_error = ?
            WHERE event_id = ?
            """,
            (self.max_retries, last_err[:300], item.event_id),
        )
        self.store._conn.commit()
        return False

    def start(self) -> None:
        self._stop.clear()
        self._worker_task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        self._stop.set()
        self._event.set()
        if self._worker_task:
            await self._worker_task
            self._worker_task = None

    async def _worker(self) -> None:
        while not self._stop.is_set():
            if not self._heap:
                self._event.clear()
                await self._event.wait()
                continue
            await self.drain_once()
