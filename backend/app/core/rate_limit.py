"""进程内滑动窗口限流（内测规模：单进程、内存态即可，重启即清零）。

三个桶：api（普通接口）、write（写作/生成类）、auth（登录尝试，按用户名+IP）。
多进程部署（uvicorn workers>1）时窗口不共享——部署文档要求单 worker 运行。
"""

import threading
import time
from collections import deque

_lock = threading.Lock()
_buckets: dict[str, deque] = {}
_now = time.monotonic  # 测试可替换


def hit(key: str, limit: int, window_seconds: float = 60.0) -> bool:
    """记录一次并判断是否放行；超限返回 False。limit<=0 表示不限。"""
    if limit <= 0:
        return True
    now = _now()
    with _lock:
        bucket = _buckets.setdefault(key, deque())
        while bucket and bucket[0] <= now - window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True


def retry_after(key: str, window_seconds: float = 60.0) -> int:
    with _lock:
        bucket = _buckets.get(key)
        if not bucket:
            return 0
        return max(1, int(window_seconds - (_now() - bucket[0])) + 1)


def clear(key: str | None = None) -> None:
    """清空窗口（测试隔离用）。"""
    with _lock:
        if key is None:
            _buckets.clear()
        else:
            _buckets.pop(key, None)
