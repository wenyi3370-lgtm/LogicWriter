"""服务层 — Genre Pack：文体配置包（v0.4）。

补充规划第三章：不同文体的差异显式配置为 Genre Pack（YAML 或 JSON 保存），
它不是写作模板，而是一组约束和默认结构。v0.4 只开放 academic_paper；
新增文体 = 新增一个 pack 文件，而不是复制整个系统。
"""

import json
from functools import lru_cache
from typing import Any, Dict, List

from app.core.config import DATA_DIR
from app.core.constants import DOCUMENT_TYPES

PACK_DIR = DATA_DIR / "genre_packs"


def _pack_file(document_type: str):
    return PACK_DIR / f"{document_type}.json"


@lru_cache(maxsize=8)
def load_pack(document_type: str) -> Dict[str, Any]:
    """加载文体配置包。文件缺失或未开放时抛出明确错误。"""
    meta = DOCUMENT_TYPES.get(document_type)
    if meta is None:
        raise ValueError(f"未知文体：{document_type}")
    if meta["status"] != "open":
        raise ValueError(f"文体 {meta['label']} 尚未开放（Coming Soon）")
    path = _pack_file(document_type)
    if not path.exists():
        raise FileNotFoundError(f"缺少文体配置包：{path}")
    pack = json.loads(path.read_text(encoding="utf-8"))
    for key in ("genre", "structure", "sections", "language", "artifacts", "citation"):
        if key not in pack:
            raise ValueError(f"配置包 {path.name} 缺少字段：{key}")
    return pack


def list_genres() -> List[Dict[str, str]]:
    """列出全部文体及其开放状态。"""
    return [{"id": k, "label": m["label"], "status": m["status"]} for k, m in DOCUMENT_TYPES.items()]


def open_genres() -> List[str]:
    return [k for k, m in DOCUMENT_TYPES.items() if m["status"] == "open"]


def section_rules(pack: Dict[str, Any], section: str) -> Dict[str, Any]:
    """返回某章节的 Section Pack（logic_tasks / forbidden_patterns / discourse_function）。"""
    return pack.get("sections", {}).get(section, {})


def language_rules(pack: Dict[str, Any]) -> Dict[str, Any]:
    """返回语言约束，供 linter 使用。"""
    return pack.get("language", {})


def structure(pack: Dict[str, Any]) -> List[str]:
    return list(pack.get("structure", []))
