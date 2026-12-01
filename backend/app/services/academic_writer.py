"""服务层 — Academic Write：多章节材料逐章写作并组装 Document AST（v0.6）。

补充规划第六章：写一篇多章节的文档时，不做一次性生成整篇长论文——
每一章的材料独立走 plan / retrieve / draft / lint / revise 链路，
最后把各章成稿组装为 Document AST 并做一致性校验。

不在文体结构定义中的章节跳过并说明原因，不做猜测性扩写。
"""

from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.services import digital_governance, document_ast, genre_pack, pipeline


def _plan_chapters(
    pack: Dict[str, Any], document_type: str, sections: Dict[str, str]
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """按文体结构顺序筛出要写的章节与要跳过的章节（run_write 与流式共用）。"""
    known = genre_pack.structure(pack)
    ordered = [s for s in known if s in sections]
    skipped = [
        {"section": s, "reason": "unknown_section",
         "message": f"章节 {s} 不在 {document_type} 的结构定义中，已跳过"}
        for s in sections
        if s not in known
    ]
    return ordered, skipped


def run_write(
    topic: str,
    domain: str,
    document_type: str,
    sections: Dict[str, str],
    negative_constraints: List[str],
    citations: Optional[List[Dict[str, Any]]] = None,
    artifacts: Optional[List[Dict[str, Any]]] = None,
    writing_skill: dict | None = None,
    category_id: str = "",
    extra_library_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """逐章执行写作链路，返回每章完整链路结果与全文 Document AST。

    - sections：{章节名: 该章材料（事实串）}；只写文体结构定义中的章节。
    - 不在结构定义中的章节进入 skipped_sections，不做生成。
    - artifacts（v1.0）：可选，把已渲染产物挂载到组装后的 AST 上（显式指定位置）。
    """
    pack = genre_pack.load_pack(document_type)
    pack = digital_governance.apply(pack, writing_skill, topic, enforce=True)
    ordered, skipped = _plan_chapters(pack, document_type, sections)

    written: Dict[str, Dict[str, Any]] = {}
    for name in ordered:
        written[name] = pipeline.run_section_chain(
            topic=topic,
            section=name,
            domain=domain,
            facts=sections[name],
            negative_constraints=negative_constraints,
            document_type=document_type,
            pack=pack,
            category_id=category_id,
            extra_library_ids=extra_library_ids,
            other_section_facts=tuple(sections[other] for other in ordered if other != name),
        )

    ast_doc, problems = document_ast.build_ast(
        document_type,
        {name: written[name]["final_text"] for name in ordered},
        citations,
        artifacts,
    )
    if pack.get('_writing_skill'):
        ast_doc['writing_skill'] = pack['_writing_skill']['context']
        ast_doc['title'] = topic
    if category_id:
        # 第一部分改造：受控模式的分层版本与逐句来源映射随文档保存
        ast_doc["rule_versions"] = written[ordered[0]].get("rule_versions", {}) if ordered else {}
        ast_doc["source_mapping"] = {
            name: written[name].get("source_mapping", []) for name in ordered
        }
        ast_doc["kb_gaps"] = {
            name: written[name].get("kb_gaps", []) for name in ordered
        }

    return {
        "document_type": document_type,
        "topic": topic,
        "written": written,
        "skipped_sections": skipped,
        "ast": ast_doc,
        "problems": problems,
    }


def run_write_stream(
    topic: str,
    domain: str,
    document_type: str,
    sections: Dict[str, str],
    negative_constraints: List[str],
    pack: Dict[str, Any],
    citations: Optional[List[Dict[str, Any]]] = None,
    artifacts: Optional[List[Dict[str, Any]]] = None,
    category_id: str = "",
    extra_library_ids: Optional[List[str]] = None,
) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """stream 版 run_write（迭代 3 决策 42）：chapter_skipped → 每章
    chapter_start / chapter_final → final。

    章级粒度：每章走同步 run_section_chain，chapter_final 只携带该章完整
    结果，不出现半截稿（章内 draft 分流留待后续，门控同决策 38）；final 与
    run_write 返回完全同键，供前端以整体重渲染收尾。pack 由调用方先加载，
    使 pack 级错误在流开始前就走统一 JSON 错误格式。
    """
    ordered, skipped = _plan_chapters(pack, document_type, sections)
    for item in skipped:
        yield ("chapter_skipped", item)

    written: Dict[str, Dict[str, Any]] = {}
    section_meta = pack.get("sections", {})
    total = len(ordered)
    for index, name in enumerate(ordered, start=1):
        label = (section_meta.get(name, {}) or {}).get("label") or name
        yield ("chapter_start", {"section": name, "label": label, "index": index, "total": total})
        written[name] = pipeline.run_section_chain(
            topic=topic,
            section=name,
            domain=domain,
            facts=sections[name],
            negative_constraints=negative_constraints,
            document_type=document_type,
            pack=pack,
            category_id=category_id,
            extra_library_ids=extra_library_ids,
            other_section_facts=tuple(sections[other] for other in ordered if other != name),
        )
        yield ("chapter_final", {"section": name, "result": written[name]})

    ast_doc, problems = document_ast.build_ast(
        document_type,
        {name: written[name]["final_text"] for name in ordered},
        citations,
        artifacts,
    )
    if pack.get('_writing_skill'):
        ast_doc['writing_skill'] = pack['_writing_skill']['context']
        ast_doc['title'] = topic
    if category_id:
        ast_doc["rule_versions"] = written[ordered[0]].get("rule_versions", {}) if ordered else {}
        ast_doc["source_mapping"] = {name: written[name].get("source_mapping", []) for name in ordered}
        ast_doc["kb_gaps"] = {name: written[name].get("kb_gaps", []) for name in ordered}
    yield ("final", {
        "document_type": document_type,
        "topic": topic,
        "written": written,
        "skipped_sections": skipped,
        "ast": ast_doc,
        "problems": problems,
    })
