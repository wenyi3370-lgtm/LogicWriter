"""结构化日志：logicwriter 命名空间输出单行 JSON。

红线：不记录用户正文与密钥——日志字段只含元数据（模型名、耗时、token 数、
错误码等）。调用方通过 extra={"event": ..., ...} 传结构化字段，
JsonFormatter 把 extra 平铺进顶层，非 JSON 值退化为 repr。
"""

import json
import logging
import sys
from datetime import datetime
from logging import LogRecord


class JsonFormatter(logging.Formatter):
    """把 LogRecord 渲染为单行 JSON，extra 字段平铺到顶层。"""

    _RESERVED = set(vars(LogRecord("n", 0, "p", 1, "m", None, None)).keys()) | {
        "message",
        "asctime",
        "taskName",
    }

    def format(self, record: LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in self._RESERVED or key.startswith("_"):
                continue
            try:
                json.dumps(value)
                payload[key] = value
            except (TypeError, ValueError):
                payload[key] = repr(value)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: int = logging.INFO) -> None:
    """配置 logicwriter 命名空间的结构化日志。幂等，应用启动时调用。"""
    logger = logging.getLogger("logicwriter")
    if any(getattr(handler, "_logicwriter_json", False) for handler in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler._logicwriter_json = True  # noqa: B010 - 幂等标记
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
