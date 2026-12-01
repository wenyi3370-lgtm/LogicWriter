"""官方目录种子：三文体、九细分类与分层规则/提示词版本落库（第一部分改造）。

数据源是 backend/app/services/seed_data/official_prompts_v0_4.json——即
docs/research/默认提示词候选-v0.4.json 的应用内副本（docs 目录不是运行时
依赖）。种子只在缺行时插入（INSERT OR IGNORE + 版本比对），**永不覆盖**
已有官方行：官方升级 = 管理员通过 API 写入新版本行，用户已绑定的旧版本
与个人修改全部保留。

设计要点（docs/research/第一部分改造-执行Agent提示词-v1.0.md 第三、七节）：
- 文体与细分类默认文本保存在应用数据库，不依赖 GitHub 在线文件或窗口存续；
- 每个文体/细分类/分层规则都有独立版本标识，供任务追溯（rule_versions）；
- v0.4 是接入起点，明确标注 draft 状态，不宣传为已通过模型验收的正式版本。
"""

import json
import logging
from typing import Any, Dict, List

from app.core.config import DATA_DIR
from app.repositories.db import db

logger = logging.getLogger("logicwriter.catalog_seed")

SEED_FILE = DATA_DIR.parent / "app" / "services" / "seed_data" / "official_prompts_v0_4.json"
MANIFEST_FILE = DATA_DIR.parent / "app" / "services" / "seed_data" / "prompt_source_manifest_2026_10_24.json"

# v0.4 JSON 里的分层规则键 -> official_catalog 的 kind='layer' 行
_LAYER_KEYS = (
    "policy",
    "knowledge_expression_policy",
    "common_expression",
    "title_policy",
    "structure_policy",
    "document_format",
    "formula_policy",
    "traceability",
    "abstract_policy",
)


def seed_document() -> Dict[str, Any]:
    """读取内置 v0.4 种子文档（应用内副本，非 docs 目录运行时依赖）。"""
    return json.loads(SEED_FILE.read_text(encoding="utf-8"))


def source_manifest() -> List[Dict[str, Any]]:
    if not MANIFEST_FILE.exists():
        return []
    return json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))


def _insert(conn, kind: str, item_id: str, version: str, payload: Dict[str, Any]) -> bool:
    row = conn.execute(
        "SELECT version FROM official_catalog WHERE kind=? AND id=?", (kind, item_id)
    ).fetchone()
    if row is not None:
        return False
    conn.execute(
        "INSERT INTO official_catalog(kind,id,version,payload) VALUES(?,?,?,?)",
        (kind, item_id, version, json.dumps(payload, ensure_ascii=False, sort_keys=True)),
    )
    return True


def ensure_official_catalog() -> Dict[str, int]:
    """幂等写入官方目录；返回 {inserted, skipped} 计数。启动与备份恢复后调用。"""
    seed = seed_document()
    inserted = 0
    skipped = 0
    with db() as conn:
        # 分层规则（事实策略、知识库表达约束、通用表达、标题、过渡段、
        # Word 排版、MathType、逐句来源、摘要）
        for key in _LAYER_KEYS:
            layer = seed.get(key)
            if not layer:
                continue
            if _insert(conn, "layer", layer["id"], layer.get("version", ""), layer):
                inserted += 1
            else:
                skipped += 1
        # 三份文体基础提示词
        for genre in seed.get("genres", []):
            if _insert(conn, "genre", genre["id"], genre.get("version", ""), genre):
                inserted += 1
            else:
                skipped += 1
        # 九份细分类提示词
        for category in seed.get("categories", []):
            if _insert(conn, "category", category["id"], category.get("version", ""), category):
                inserted += 1
            else:
                skipped += 1
        # 来源清单（GitHub 方法来源与许可；只作来源记录，不是可用语料）
        manifest = source_manifest()
        sources = seed.get("sources", [])
        payload = {"sources": sources, "manifest": manifest, "seed_version": seed.get("version", "")}
        if _insert(conn, "source_manifest", "v0_4", seed.get("version", ""), payload):
            inserted += 1
        else:
            skipped += 1
    if inserted:
        logger.info("official catalog seeded", extra={"event": "catalog_seed", "inserted": inserted})
    return {"inserted": inserted, "skipped": skipped}


def get_official(kind: str, item_id: str) -> Dict[str, Any] | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM official_catalog WHERE kind=? AND id=?", (kind, item_id)
        ).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["payload"] = json.loads(item["payload"])
    return item


def list_official(kind: str) -> List[Dict[str, Any]]:
    with db() as conn:
        # 按插入序（种子文档顺序）返回，保证目录呈现顺序稳定（如公共管理在通用社会科学前）
        rows = conn.execute(
            "SELECT * FROM official_catalog WHERE kind=? ORDER BY rowid", (kind,)
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        items.append(item)
    return items


def put_official(kind: str, item_id: str, version: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """管理员维护入口：写入官方新版本行。已存在的 (kind,id) 不允许覆盖，
    新版本必须用新 id（如 prompt:genre:academic:0.5.0），保证用户绑定不漂移。"""
    import json as _json

    with db() as conn:
        row = conn.execute(
            "SELECT id FROM official_catalog WHERE kind=? AND id=?", (kind, item_id)
        ).fetchone()
        if row is not None:
            raise ValueError(f"官方条目 {kind}:{item_id} 已存在，新版本请使用新 id。")
        conn.execute(
            "INSERT INTO official_catalog(kind,id,version,payload) VALUES(?,?,?,?)",
            (kind, item_id, version, _json.dumps(payload, ensure_ascii=False, sort_keys=True)),
        )
    return {"kind": kind, "id": item_id, "version": version}
