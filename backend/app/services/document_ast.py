"""服务层 — Document AST：把成稿解析为结构化文档树（v0.5，v1.0 接入 Artifact）。

补充规划第五章：写作的产物不是一段文本，而是一个 Document AST——
章节下挂节点（段落 / 表格 / 图 / 公式），节点携带引用标记，
全文档可做「未知章节、未定义引用、未使用引用」三类一致性校验。

v0.5 只产出段落节点；v1.0 起 Artifact Engine 的渲染产物可按显式指定的
位置挂载为 table / figure / formula 节点，并延伸出两类产物一致性检查
（文内提到 表N/图N/式N 却没有挂载 → missing_artifact_reference；
挂载了产物但正文从未引用 → unreferenced_artifact）。
结构问题是「报告」而非「中断」：与 Rewriter 对 logic 类的处理一致，
服务返回 problems 列表，由调用方决定如何呈现。
"""

import base64
import re
from typing import Any, Dict, List, Optional, Tuple

from app.services import genre_pack

# 正文中的数字引用标记，如 [1]、[12]
CITATION_MARK = re.compile(r"\[(\d+)\]")

# 节点类型词表。v0.5 实装 paragraph；v1.0 实装其余三类（Artifact 挂载）
NODE_TYPES = ("paragraph", "table", "figure", "formula")

# 节点类型常量（避免 magic string）
NODE_PARAGRAPH = "paragraph"
NODE_TABLE = "table"
NODE_FIGURE = "figure"
NODE_FORMULA = "formula"

# v1.0：产物类别 -> AST 节点类型（一一对应）
ARTIFACT_KINDS: Dict[str, str] = {
    "table": NODE_TABLE,
    "figure": NODE_FIGURE,
    "formula": NODE_FORMULA,
}

# v1.0：文内产物引用标记，如 表1、图2、式(3)。捕获数字后按前缀还原标签
_ARTIFACT_REF_PATTERNS: Dict[str, Tuple[re.Pattern, str]] = {
    "table": (re.compile(r"表(\d+)"), "表"),
    "figure": (re.compile(r"图(\d+)"), "图"),
    "formula": (re.compile(r"式\(?(\d+)\)?"), "式"),
}

# v1.0：产物 payload 必备字段（结构校验；内容合法性由 Artifact Engine 负责）
_ARTIFACT_PAYLOAD_FIELDS: Dict[str, Dict[str, type]] = {
    "table": {"headers": list, "rows": list},
    "figure": {"svg": str},
    "formula": {"formula": str},
}


def _citation_entries(citations: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """校验并规范化参考文献条目：必须有整数 id；其余字段原样保留。"""
    normalized: List[Dict[str, Any]] = []
    for entry in citations or []:
        if not isinstance(entry, dict) or "id" not in entry:
            raise ValueError(f"参考文献条目缺少 id 字段：{entry}")
        cid = entry["id"]
        if not isinstance(cid, int) or isinstance(cid, bool):
            raise ValueError(f"参考文献 id 必须是整数：{entry}")
        normalized.append(dict(entry))
    return normalized


def _split_paragraphs(text: str) -> List[str]:
    """按空行切分段落，过滤纯空白块。"""
    return [p.strip() for p in re.split(r"\n+", text) if p.strip()]


def _parse_section_nodes(text: str) -> Tuple[List[Dict[str, Any]], int]:
    """把一个章节的文本解析为段落节点列表。

    返回 (nodes, 引用标记总次数)。标记总次数含重复引用，
    节点内的 citations 去重升序。
    """
    nodes: List[Dict[str, Any]] = []
    total_marks = 0
    for para in _split_paragraphs(text):
        marks = [int(m) for m in CITATION_MARK.findall(para)]
        total_marks += len(marks)
        nodes.append(
            {
                "type": NODE_PARAGRAPH,
                "text": para,
                "citations": sorted(set(marks)),
            }
        )
    return nodes, total_marks


def _artifact_placements(artifacts: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """校验并规范化产物挂载条目：kind / label / section / after_paragraph / artifact。

    - kind 必须是 table / figure / formula，且 payload 具备该类别的必备字段；
    - label / section 为非空字符串；
    - after_paragraph 为整数（-1 表示章节末尾），默认 -1。
    输入不合法直接 ValueError（与参考文献条目的处理一致）。
    """
    placements: List[Dict[str, Any]] = []
    for entry in artifacts or []:
        if not isinstance(entry, dict):
            raise ValueError(f"产物挂载条目格式不正确：{entry}")
        kind = entry.get("kind")
        if kind not in ARTIFACT_KINDS:
            raise ValueError(f"未知产物类别：{kind}，可选值 {list(ARTIFACT_KINDS)}")
        label = entry.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"产物缺少 label（文内引用标签，如 表1）：{entry}")
        section = entry.get("section")
        if not isinstance(section, str) or not section.strip():
            raise ValueError(f"产物缺少 section（挂载章节）：{entry}")
        payload = entry.get("artifact")
        if not isinstance(payload, dict):
            raise ValueError(f"产物 {label} 缺少 artifact 渲染产物字段")
        for field, expected in _ARTIFACT_PAYLOAD_FIELDS[kind].items():
            if not isinstance(payload.get(field), expected):
                raise ValueError(f"产物 {label} 的 artifact 缺少字段 {field}（{expected.__name__} 类型）")
        pos = entry.get("after_paragraph", -1)
        if isinstance(pos, bool) or not isinstance(pos, int):
            raise ValueError(f"产物 {label} 的 after_paragraph 必须是整数（-1 表示章节末尾）")
        placements.append(
            {
                "kind": kind,
                "label": label.strip(),
                "section": section.strip(),
                "after_paragraph": pos,
                "artifact": payload,
            }
        )
    return placements


def build_ast(
    document_type: str,
    sections: Dict[str, str],
    citations: Optional[List[Dict[str, Any]]] = None,
    artifacts: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """把 {章节名: 文本} 与参考文献列表解析为 Document AST。

    返回 (doc, problems)。
    - doc：章节按文体结构定义排序（未知章节排在末尾，按输入顺序），
      每章节下挂节点列表；附引用表与统计信息。
    - problems：unknown_section / undefined_citation / unused_citation 三类
      一致性报告；传入 artifacts 时另有产物挂载与文内引用一致性报告。
    - artifacts：v1.0 可选，把已渲染产物挂载为 table/figure/formula 节点。
      每条 {kind, label, section, after_paragraph, artifact}；只做显式挂载，
      不自动生成（红线：不自动插无必要 Artifact）。
    """
    pack = genre_pack.load_pack(document_type)
    known_structure: List[str] = genre_pack.structure(pack)
    citation_entries = _citation_entries(citations)
    citation_ids = {c["id"] for c in citation_entries}

    # 章节排序：结构定义顺序优先，未知章节按输入顺序排在其后
    ordered_names = [s for s in known_structure if s in sections]
    unknown_names = [s for s in sections if s not in known_structure]
    ordered_names += unknown_names

    ast_sections: List[Dict[str, Any]] = []
    cited_ids: set = set()
    cited_sections: Dict[int, List[str]] = {}
    paragraph_count = 0
    mark_count = 0

    for name in ordered_names:
        nodes, marks = _parse_section_nodes(sections[name])
        paragraph_count += len(nodes)
        mark_count += marks
        for node in nodes:
            for cid in node["citations"]:
                cited_ids.add(cid)
                cited_sections.setdefault(cid, []).append(name)
        ast_sections.append(
            {
                "section": name,
                "known": name in known_structure,
                "nodes": nodes,
            }
        )

    problems: List[Dict[str, Any]] = []
    for name in unknown_names:
        problems.append(
            {
                "type": "unknown_section",
                "section": name,
                "message": f"章节 {name} 不在 {document_type} 的结构定义中（{', '.join(known_structure)}）",
            }
        )
    for cid in sorted(cited_ids - citation_ids):
        problems.append(
            {
                "type": "undefined_citation",
                "id": cid,
                "sections": sorted(set(cited_sections.get(cid, []))),
                "message": f"正文引用了 [{cid}]，但参考文献列表中没有该条目",
            }
        )
    for cid in sorted(citation_ids - cited_ids):
        problems.append(
            {
                "type": "unused_citation",
                "id": cid,
                "message": f"参考文献 [{cid}] 未在正文中被引用",
            }
        )

    # ---- v1.0：Artifact 挂载（显式指定位置，不自动插入）----
    placements = _artifact_placements(artifacts)
    placed_labels: List[str] = []
    artifact_count = 0
    if placements:
        seen_labels: set = set()
        for p in placements:
            if p["label"] in seen_labels:
                problems.append(
                    {
                        "type": "duplicate_artifact_label",
                        "label": p["label"],
                        "message": f"产物标签 {p['label']} 重复，文内引用将无法区分",
                    }
                )
            seen_labels.add(p["label"])

        section_nodes: Dict[str, List[Dict[str, Any]]] = {
            s["section"]: s["nodes"] for s in ast_sections
        }
        for p in placements:
            if p["section"] not in section_nodes:
                problems.append(
                    {
                        "type": "artifact_unknown_section",
                        "label": p["label"],
                        "section": p["section"],
                        "message": f"产物 {p['label']} 要挂载到章节 {p['section']}，但该章节不在文档中",
                    }
                )
                p["_resolved"] = None
                continue
            nodes = section_nodes[p["section"]]
            pos = p["after_paragraph"]
            if pos != -1 and (pos < 0 or pos >= len(nodes)):
                problems.append(
                    {
                        "type": "artifact_position_invalid",
                        "label": p["label"],
                        "section": p["section"],
                        "after_paragraph": pos,
                        "node_count": len(nodes),
                        "message": f"产物 {p['label']} 的挂载位置 after_paragraph={pos} 超出章节 {p['section']} 的段落数（{len(nodes)}），已放到章节末尾",
                    }
                )
                pos = -1
            p["_resolved"] = p["section"]
            p["_slot"] = -1 if pos == -1 else pos

        # 按章节重建节点列表：保持段落顺序，产物按输入顺序插到指定段落之后
        for s in ast_sections:
            plist = [p for p in placements if p.get("_resolved") == s["section"]]
            if not plist:
                continue
            nodes = s["nodes"]
            rebuilt: List[Dict[str, Any]] = []
            for i, node in enumerate(nodes):
                rebuilt.append(node)
                for p in plist:
                    if p["_slot"] == i:
                        rebuilt.append(
                            {
                                "type": ARTIFACT_KINDS[p["kind"]],
                                "label": p["label"],
                                "artifact": p["artifact"],
                            }
                        )
                        artifact_count += 1
            for p in plist:
                if p["_slot"] == -1:
                    rebuilt.append(
                        {
                            "type": ARTIFACT_KINDS[p["kind"]],
                            "label": p["label"],
                            "artifact": p["artifact"],
                        }
                    )
                    artifact_count += 1
            s["nodes"] = rebuilt
            placed_labels.extend(p["label"] for p in plist)

        # 产物引用一致性（仅显式挂载产物时检查，不影响既有调用）
        referenced_labels: set = set()
        for s in ast_sections:
            for node in s["nodes"]:
                if node.get("type") != NODE_PARAGRAPH:
                    continue
                for _kind, (rx, prefix) in _ARTIFACT_REF_PATTERNS.items():
                    for num in rx.findall(node["text"]):
                        referenced_labels.add(f"{prefix}{num}")
        for label in sorted(referenced_labels - set(placed_labels)):
            problems.append(
                {
                    "type": "missing_artifact_reference",
                    "label": label,
                    "message": f"正文提到 {label}，但没有挂载该产物",
                }
            )
        for p in placements:
            if p.get("_resolved") and p["label"] not in referenced_labels:
                problems.append(
                    {
                        "type": "unreferenced_artifact",
                        "label": p["label"],
                        "section": p["section"],
                        "message": f"产物 {p['label']} 已挂载，但正文从未引用（如「见{p['label']}」）",
                    }
                )

    doc = {
        "document_type": document_type,
        "structure": known_structure,
        "sections": ast_sections,
        "citations": citation_entries,
        "stats": {
            "section_count": len(ast_sections),
            "known_section_count": len(ordered_names) - len(unknown_names),
            "paragraph_count": paragraph_count,
            "citation_mark_count": mark_count,
            "citation_entry_count": len(citation_entries),
            "artifact_count": artifact_count,
        },
    }
    return doc, problems


# ---------------- 迭代 2：Markdown 导出 ----------------

def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table_markdown(node: Dict[str, Any]) -> List[str]:
    artifact = node.get("artifact", {})
    caption = " ".join(
        part for part in (node.get("label", ""), (artifact.get("title") or "").strip()) if part
    )
    lines: List[str] = []
    if caption:
        lines.append(f"**{caption}**")
        lines.append("")
    headers = [str(h) for h in artifact.get("headers", [])]
    if headers:
        lines.append("| " + " | ".join(_md_cell(h) for h in headers) + " |")
        lines.append("|" + " --- |" * len(headers))
    for row in artifact.get("rows", []):
        cells = [str(c) for c in row]
        if len(cells) < len(headers):  # 列数不齐的表按原样导出，补空对齐
            cells += [""] * (len(headers) - len(cells))
        lines.append("| " + " | ".join(_md_cell(c) for c in cells) + " |")
    lines.append("")
    return lines


def _figure_markdown(node: Dict[str, Any]) -> List[str]:
    artifact = node.get("artifact", {})
    svg = artifact.get("svg", "")
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    alt = " ".join(
        part for part in (node.get("label", ""), (artifact.get("title") or "").strip()) if part
    ) or "figure"
    return [f"![{alt}](data:image/svg+xml;base64,{encoded})", ""]


def _formula_markdown(node: Dict[str, Any]) -> List[str]:
    artifact = node.get("artifact", {})
    label = node.get("label", "")
    formula = artifact.get("formula", "")
    heading = f"**{label}** `{formula}`".strip()
    lines = [heading]
    definitions = artifact.get("definitions") or []
    if definitions:
        joined = "；".join(
            f"{d.get('symbol')}：{d.get('meaning')}" for d in definitions if d.get("symbol")
        )
        if joined:
            lines.append("")
            lines.append(joined)
    lines.append("")
    return lines


def to_markdown(doc: Dict[str, Any]) -> str:
    """把 Document AST 序列化为 Markdown（表格/图/公式内联，引用表在文末）。

    章节显示名来自文体 pack 的 label；未知文体退化为章节 id。
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("sections"), list):
        raise ValueError("ast 缺少 sections，无法导出")

    document_type = doc.get("document_type", "")
    section_labels: Dict[str, str] = {}
    title = document_type
    try:
        pack = genre_pack.load_pack(document_type)
    except (ValueError, FileNotFoundError):
        pack = None
    if pack:
        section_labels = {sid: m.get("label", sid) for sid, m in pack.get("sections", {}).items()}
        title = pack.get("label", document_type)

    lines: List[str] = [f"# {title}", ""]
    for section in doc["sections"]:
        sid = section.get("section", "")
        heading = section_labels.get(sid, sid)
        suffix = "" if section.get("known", True) else "（未知章节）"
        lines.append(f"## {heading}{suffix}")
        lines.append("")
        for node in section.get("nodes", []):
            node_type = node.get("type")
            if node_type == NODE_PARAGRAPH:
                text = (node.get("text") or "").strip()
                if text:
                    lines.append(text)
                    lines.append("")
            elif node_type == NODE_TABLE:
                lines.extend(_table_markdown(node))
            elif node_type == NODE_FIGURE:
                lines.extend(_figure_markdown(node))
            elif node_type == NODE_FORMULA:
                lines.extend(_formula_markdown(node))

    citations = doc.get("citations") or []
    if citations:
        lines.append("## 参考文献")
        lines.append("")
        for entry in citations:
            cite_title = (entry.get("title") or "").strip()
            lines.append(f"[{entry['id']}] {cite_title}".rstrip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"
