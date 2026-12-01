r"""正式材料人工评审包生成器（第一部分改造：人工评审工作流）。

用途：把一份真实写作材料跑完「知识库受控填槽」全链路，产出人类评审者
可直接核对的一包材料（审阅稿 DOCX + 逐句来源映射 + 缺口与待确认清单 +
核对指引）。评审者按 docs/acceptance/第一部分-人工评审指引.md 执行核对并
签署结论。

用法（backend 目录下，模型已在 .env 配置时）：
    .venv/Scripts/python.exe tools/build_review_package.py \
        --material <材料.txt> --category <细分类id> --library <知识库id> \
        --sections results,discussion --user-id <用户id> --out <输出目录>

沙箱试点（不动真库，材料与模板全部 TEST 标注）：
    .venv/Scripts/python.exe tools/build_review_package.py --sandbox

行为边界：
- 知识库没有已确认模板/词语时不生成，按规范报告缺口（不转自由写作）；
- 生成结果如实携带 kb_gaps 与 needs_review 句（槽值来源未核实项），
  评审指引要求评审者逐条给出「通过 / 退回」结论；
- 沙箱模式的所有模板与材料带 TEST 标记，不冒充真实语料。
"""

import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PILOT_MATERIAL = """【试点样例材料：仅用于演示评审流程，非真实研究材料】
某市政务服务平台于2021年上线，覆盖32个部门。
全年办件量达到120万件，网上办理率达到85%。
一网通办改革后，平均审批时长由15个工作日压缩至3个工作日。
某区推行告知承诺制，材料齐全率提升至96%。
上述数据来自该市2024年度政务服务工作报告。
"""

PILOT_TEMPLATES = [
    ("body", "从【对象】的情况看，【指标】呈现上升趋势。"),
    ("body", "这一变化与【原因】有关。"),
    ("abstract", "本研究以【对象】为研究对象。"),
]
PILOT_WORDS = [
    ("情况", "content"), ("呈现", "content"), ("上升", "content"), ("趋势", "content"),
    ("变化", "content"), ("有关", "connective"), ("从", "connective"), ("的", "function"),
    ("看", "content"), ("与", "connective"), ("这", "function"), ("一", "function"),
    ("本研究", "content"), ("以", "function"), ("为", "function"), ("研究对象", "content"),
]

_REVIEW_CHECKLIST = """## 评审核对单（逐项给出 通过 / 退回 + 理由）

| # | 核对项 | 依据 | 结论 |
| --- | --- | --- | --- |
| 1 | 每句正文都能对应到一条已确认原句式模板，语序与标点一致 | 审阅稿附表 / source_mapping.json | |
| 2 | 模板来源文档与位置真实存在（抽 3 条回原文核对） | source_mapping.json 的 source_document / source_location | |
| 3 | 每个槽值的「依据」列：事实（fact）可回溯到材料；词表（word）在已确认词条中 | source_mapping.json 的 slot_basis | |
| 4 | 所有「未核实（unverified）」槽值逐条判定：接受（补登记依据）或退回 | gaps.json 的 needs_review 清单 | |
| 5 | 缺口清单如实反映材料不足，正文没有补造的内容 | gaps.json | |
| 6 | 正文无破折号与分号；数学减号与必要标识符未被误改 | 审阅稿 + lint 报告 | |
| 7 | 摘要（如生成）五项结构完整，缺项未被补造，无防御性结尾 | 审阅稿 | |
| 8 | Word 排版：黑体二号一级标题、仿宋二三级、宋体小四正文、固定行距、图表题五号 | 用 Word 打开审阅稿 | |
| 9 | 公式（如有）为 Equation.DSMT4 嵌入对象，双击可在 MathType 中打开编辑（需安装 MathType 的机器执行） | 审阅稿对象属性 | |
| 10 | 未匹配行/被拦截内容确实未进入正文 | source_mapping.json 的 unmatched | |

签署：评审人 ____________ 日期 ____________ 结论：通过 / 退回（理由附后）
"""


def _write_review_summary(out_dir: Path, sections_result: dict, rule_versions: dict) -> Path:
    lines = [
        "# 审阅包说明（自动生成）",
        "",
        f"生成日期：{date.today().isoformat()}。本包由 tools/build_review_package.py 生成，",
        "用于正式材料的人工评审。生成结果如实携带全部缺口与待确认项，未声称完整通过。",
        "",
        "## 本次使用的规则与提示词版本（可追溯）",
        "",
        "```json",
        json.dumps(rule_versions, ensure_ascii=False, indent=1, default=str),
        "```",
        "",
        "## 各章生成结果概要",
        "",
    ]
    for section, result in sections_result.items():
        mapping = result.get("source_mapping", [])
        needs_review = [m for m in mapping if m.get("status") == "needs_review"]
        lines += [
            f"- **{section}**：正文 {len(result.get('final_text', ''))} 字；"
            f"已映射 {len(mapping)} 句；缺口 {len(result.get('kb_gaps', []))} 条；"
            f"待人工确认句 {len(needs_review)} 句。",
        ]
    lines += ["", _REVIEW_CHECKLIST]
    path = out_dir / "README-评审指引.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def build_package(material: str, category_id: str, library_id: str, sections: list,
                  user_id: str, out_dir: Path) -> dict:
    """跑真实链路并落盘审阅包。返回各文件路径。"""
    from app.core import request_context
    from app.services import (catalog_seed, document_ast, docx_export,
                              genre_catalog, pipeline, prompt_versions)

    token = request_context.set_user_id(user_id)
    try:
        catalog_seed.ensure_official_catalog()
        prompt_versions.seed_official_prompts()
        genre_catalog.get_category(user_id, category_id)  # 类别与归属校验
        sections_result: dict = {}
        written: dict = {}
        for section in sections:
            result = pipeline.run_section_chain(
                topic=material.splitlines()[0][:60] if material else "写作主题",
                section=section, domain="public_management", facts=material,
                negative_constraints=[], document_type="academic_paper",
                category_id=category_id, extra_library_ids=[library_id] if library_id else None,
            )
            sections_result[section] = result
            written[section] = result["final_text"]
        ast_doc, problems = document_ast.build_ast(
            "academic_paper", written, None, None,
        )
        source_mapping = {name: result.get("source_mapping", []) for name, result in sections_result.items()}
        ast_doc["source_mapping"] = source_mapping
        ast_doc["rule_versions"] = sections_result[sections[0]].get("rule_versions", {}) if sections else {}

        out_dir.mkdir(parents=True, exist_ok=True)
        flat_mapping = [item for items in source_mapping.values() for item in items]
        export = docx_export.export_docx(
            ast_doc, mode="review", source_mapping=flat_mapping,
            title_text="审阅稿（含逐句来源附表）",
        )
        (out_dir / "审阅稿.docx").write_bytes(__import__("base64").b64decode(export["docx"]))
        (out_dir / "source_mapping.json").write_text(
            json.dumps({"sections": source_mapping,
                        "unmatched": {name: result.get("kb_unmatched", []) for name, result in sections_result.items()}},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        (out_dir / "gaps.json").write_text(
            json.dumps({name: result.get("kb_gaps", []) for name, result in sections_result.items()},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        (out_dir / "lint_report.json").write_text(
            json.dumps({name: result.get("lint", {}) for name, result in sections_result.items()},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        summary = _write_review_summary(out_dir, sections_result, ast_doc["rule_versions"])
        return {"out_dir": str(out_dir), "docx": str(out_dir / "审阅稿.docx"),
                "source_mapping": str(out_dir / "source_mapping.json"),
                "gaps": str(out_dir / "gaps.json"), "summary": str(summary),
                "export_problems": export.get("problems", [])}
    finally:
        request_context.reset(token)


def sandbox_pilot(out_dir: Path) -> dict:
    """沙箱试点：临时库 + TEST 标注模板 + 试点材料，不动真库。"""
    from pathlib import Path as _Path

    from app.core import request_context
    from app.repositories import db as database

    tmp = tempfile.mkdtemp(prefix="lw-review-sandbox-")
    database.use_temp_db(_Path(tmp) / "sandbox.db")
    database.init_db()
    from app.services import (auth_service, catalog_seed, knowledge_base,
                              prompt_versions)
    uid = auth_service.ensure_test_user()
    request_context.set_user_id(uid)
    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    library = knowledge_base.create_library(uid, "public_management", "academic",
                                            "TEST-评审试点库", "沙箱试点，模板全部 TEST 标注")
    for kind, text in PILOT_TEMPLATES:
        item = knowledge_base.add_item(uid, library["id"], "template", {
            "text": text, "kind": kind,
            "source_title": "TEST-试点模板（非真实语料）", "source_location": "试点"})
        knowledge_base.confirm_item(uid, item["id"])
    for term, kind in PILOT_WORDS:
        item = knowledge_base.add_item(uid, library["id"], "word", {
            "term": term, "kind": kind,
            "source_title": "TEST-试点词条", "source_location": "试点"})
        knowledge_base.confirm_item(uid, item["id"])
    material_path = out_dir / "试点材料-TEST标注.txt"
    out_dir.mkdir(parents=True, exist_ok=True)
    material_path.write_text(PILOT_MATERIAL, encoding="utf-8")
    return build_package(PILOT_MATERIAL, "public_management", library["id"],
                         ["results"], uid, out_dir)


def _main() -> int:
    parser = argparse.ArgumentParser(description="生成正式材料人工评审包")
    parser.add_argument("--material", help="材料文件（txt/md）")
    parser.add_argument("--category", default="public_management", help="细分类 id")
    parser.add_argument("--library", default="", help="知识库 id（当前细分类的库可留空）")
    parser.add_argument("--sections", default="results", help="要生成的章节，逗号分隔")
    parser.add_argument("--user-id", default="", help="用户 id（真库模式必填）")
    parser.add_argument("--out", default="", help="输出目录（默认 docs/acceptance/review-packages/<日期-材料名>）")
    parser.add_argument("--sandbox", action="store_true", help="沙箱试点模式（临时库 + TEST 模板）")
    args = parser.parse_args()

    if args.sandbox:
        out_dir = Path(args.out) if args.out else Path("docs/acceptance/review-packages") / f"{date.today().isoformat()}-sandbox-pilot"
        result = sandbox_pilot(out_dir)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        print("试点包已生成（材料与模板全部 TEST 标注）。")
        return 0

    if not args.material or not args.user_id:
        parser.error("真库模式需要 --material 与 --user-id（或使用 --sandbox 试点）。")
    material = Path(args.material).read_text(encoding="utf-8")
    out_dir = Path(args.out) if args.out else (
        Path("docs/acceptance/review-packages") / f"{date.today().isoformat()}-{Path(args.material).stem}"
    )
    result = build_package(material, args.category, args.library,
                           [s.strip() for s in args.sections.split(",") if s.strip()],
                           args.user_id, out_dir)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    print("评审包已生成。请按 README-评审指引.md 执行核对并签署结论。")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
