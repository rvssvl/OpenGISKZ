"""Lightweight in-memory rate limiter & daily VLM wallet budget guard."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import HTTPException, Request

from .config import settings


class Guard:
    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._vlm_day: str = ""
        self._vlm_calls_today: int = 0

    def _client_ip(self, request: Request) -> str:
        cf_ip = request.headers.get("cf-connecting-ip")
        if cf_ip:
            return cf_ip.strip()
        xff = request.headers.get("x-forwarded-for")
        if xff:
            return xff.split(",")[0].strip()
        return request.client.host if request.client else "local"

    def check_rate_limit(self, request: Request, bucket_name: str, limit_per_hour: int) -> None:
        ip = self._client_ip(request)
        key = f"{bucket_name}:{ip}"
        now = time.monotonic()
        window = 3600.0
        q = self._buckets[key]
        while q and (now - q[0]) > window:
            q.popleft()
        if len(q) >= limit_per_hour:
            raise HTTPException(
                status_code=429,
                detail=f"Превышен лимит запросов ({limit_per_hour}/час) для защиты от спама. Попробуйте позже.",
            )
        q.append(now)

    def _sync_day(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._vlm_day != today:
            self._vlm_day = today
            self._vlm_calls_today = 0

    def consume_vlm_budget(self) -> bool:
        self._sync_day()
        if self._vlm_calls_today >= settings.max_daily_vlm_calls:
            return False
        self._vlm_calls_today += 1
        return True

    def vlm_budget_status(self) -> dict[str, int | str]:
        self._sync_day()
        return {
            "date_utc": self._vlm_day,
            "used": self._vlm_calls_today,
            "limit": settings.max_daily_vlm_calls,
        }

    def verify_admin(self, request: Request) -> None:
        if not settings.admin_token:
            return
        token = request.headers.get("x-admin-token") or ""
        if token != settings.admin_token:
            raise HTTPException(status_code=403, detail="Требуется X-Admin-Token для модерации/отката")


guard = Guard()
