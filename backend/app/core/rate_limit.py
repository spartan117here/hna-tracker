from collections import defaultdict, deque
from threading import Lock
import time
from typing import Deque, Dict

from fastapi import HTTPException, Request, status


class LoginRateLimiter:
    """Thread-safe sliding-window rate limiter for failed login attempts per client IP."""

    def __init__(self) -> None:
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _client_key(self, request: Request) -> str:
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _prune(self, dq: Deque[float], now: float, window_seconds: int) -> None:
        cutoff = now - window_seconds
        while dq and dq[0] < cutoff:
            dq.popleft()

    def check_allowed(self, request: Request, max_attempts: int, window_seconds: int) -> None:
        key = self._client_key(request)
        now = time.monotonic()
        with self._lock:
            dq = self._failures[key]
            self._prune(dq, now, window_seconds)
            if len(dq) >= max_attempts:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many failed login attempts. Please wait {window_seconds} seconds and try again.",
                )

    def record_failure(self, request: Request, window_seconds: int) -> None:
        key = self._client_key(request)
        now = time.monotonic()
        with self._lock:
            dq = self._failures[key]
            self._prune(dq, now, window_seconds)
            dq.append(now)

    def reset_failures(self, request: Request) -> None:
        key = self._client_key(request)
        with self._lock:
            self._failures.pop(key, None)

    def clear_all(self) -> None:
        with self._lock:
            self._failures.clear()


login_rate_limiter = LoginRateLimiter()
