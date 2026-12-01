"""数据访问层：唯一允许读取 data/ 目录的地方。

上层服务只通过 retrieve_rows / get_phrases 访问语料，不直接碰文件系统。
"""

import json
from functools import lru_cache
from typing import Any, Dict, List

from app.core.config import CORPUS_FILE


@lru_cache(maxsize=1)
def load_corpus() -> List[Dict[str, Any]]:
    """读取并缓存语料库。文件缺失时抛出明确错误，不静默返回空。"""
    if not CORPUS_FILE.exists():
        raise FileNotFoundError(f"语料文件不存在：{CORPUS_FILE}")
    rows = json.loads(CORPUS_FILE.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError(f"语料文件格式错误，应为 JSON 数组：{CORPUS_FILE}")
    return rows


def retrieve_rows() -> List[Dict[str, Any]]:
    """返回全部语料条目（只读副本语义由调用方保证不修改）。"""
    return load_corpus()
