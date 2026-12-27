import threading
import time
from collections import deque
from functools import lru_cache
from typing import Any

import yaml

from chronos_x.core.errors import ApiError
from chronos_x.core.settings import ROOT


@lru_cache
def load_config(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / "configs" / f"{name}.yaml").read_text(encoding="utf-8"))


def limit(overrides: dict[str, Any], name: str) -> int:
    cfg = load_config("limits")
    return min(int(overrides.get(name, cfg["defaults"][name])), cfg["ceiling"][name])


class RateLimiter:
    """Sliding one-minute window per key.

    shortcut: state is per API process, so N replicas allow N times the rate; move it to a shared
    store before running more than one API instance.
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, per_minute: int) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - 60:
                hits.popleft()
            if len(hits) >= per_minute:
                wait = max(1, int(61 - (now - hits[0])))
                raise ApiError(429, "rate_limited", "too many requests", retryable=True,
                               headers={"retry-after": str(wait)})  # fmt: skip
            hits.append(now)
            if len(self._hits) > 10_000:  # bound memory under address rotation
                self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - 60}


limiter = RateLimiter()
