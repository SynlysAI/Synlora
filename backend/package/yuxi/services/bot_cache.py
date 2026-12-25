"""Bot 可见性短缓存：进程内 TTL。

只用于「目录解析」与 ``authorize-ask`` 的可见性延迟控制，不缓存任何授权结果；
授权仍由 Plane 每次重算成员关系。
"""

from __future__ import annotations

import time
from typing import Any

_CACHE: dict[str, tuple[float, Any]] = {}


def cache_get(key: str, *, ttl_seconds: float) -> Any | None:
    """读取未过期的缓存值；不存在或已过期返回 None。"""
    entry = _CACHE.get(key)
    if entry is None:
        return None
    expires_at, value = entry
    if expires_at <= time.monotonic():
        _CACHE.pop(key, None)
        return None
    return value


def cache_set(key: str, value: Any, *, ttl_seconds: float) -> None:
    """写入缓存值并记录过期时间。"""
    _CACHE[key] = (time.monotonic() + float(ttl_seconds), value)


def cache_clear() -> None:
    """清空缓存（测试与开关切换使用）。"""
    _CACHE.clear()
