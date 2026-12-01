"""Real public source to controlled manuscript, using ONLY a temporary database.

The confirmations below are automated acceptance operations, never a human's
formal sign-off. No credentials, paid model, personal DB or private manuscript.
"""
import argparse
import base64
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

URL = "https://www.gov.cn/zhengce/content/2022-06/23/content_5697299.htm"
TITLE = "国务院关于加强数字政府建设的指导意见"
QUOTES = [
    "为贯彻落实党中央、国务院关于加强数字政府建设的重大决策部署，现提出以下意见。",
    "要主动顺应经济社会数字化转型趋势，充分释放数字化发展红利，进一步加大力度，改革突破，创新发展，全面开创数字政府建设新局面。",
    "始终把满足人民对美好生活的向往作为数字政府建设的出发点和落脚点，着力破解企业和群众反映强烈的办事难、办事慢、办事繁问题，坚持数字普惠，消除“数字鸿沟”，让数字政府建设成果更多更公平惠及全体人民。",
    "建立健全数据治理制度和标准体系，加强数据汇聚融合、共享开放和开发利用，促进数据依法有序流动，充分发挥数据的基础资源作用和创新引擎作用，提高政府决策科学化水平和管理服务效率，催生经济社会发展新动能。",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "human-review.json").exists():
        parser.error("该目录已有本人评审记录，请使用新的输出目录，保留已审阅文件和哈希。")
    from app.repositories import db
    with tempfile.TemporaryDirectory(prefix="logicwriter-real-source-") as temporary:
        db.use_temp_db(Path(temporary) / "acceptance.sqlite3")
        db.init_db()
        from app.core import request_context
        from app.services import (auth_service, catalog_seed, docx_export, genre_catalog,
                                  knowledge_base as kb, research, source_validation)
        from app.services.research_adapters import resolve
        uid = auth_service.ensure_test_user()
        token = request_context.set_user_id(uid)
        try:
            catalog_seed.ensure_official_catalog()
            category = genre_catalog.create_category(uid, "institutional", "公开文件原话审阅")
            library = kb.create_library(uid, category["id"], "institutional", "真实公开资料验收库")
            source = resolve("public_web", uid).fetch(URL)
            assert source.content_level == "full_text" and all(q in source.text for q in [TITLE, *QUOTES])
            saved = research.save_source(uid, category["id"], source)
            imported = research.extract(uid, saved["id"], library["id"])
            pending = kb._get_item(uid, imported["material_id"])["payload"]
            assert pending["status"] == "pending"
            kb.confirm_item(uid, imported["material_id"])
            template_ids = []
            for kind, text in [("institution_title", TITLE), *[("body", q) for q in QUOTES]]:
                start = source.text.index(text)
                item = kb.add_item(uid, library["id"], "template", {
                    "kind": kind, "text": text, "source_title": source.title,
                    "source_location": f"{URL}#字符{start}-{start + len(text)}", "source_excerpt": text,
                    "source_position": {"start": start, "end": start + len(text)},
                    "source_hash": saved["content_hash"], "source_id": saved["id"]})
                kb.confirm_item(uid, item["id"])
                template_ids.append(item["id"])
            word = kb.add_item(uid, library["id"], "word", {"term": "数字政府", "source_title": source.title,
                              "source_location": f"{URL}#字符{source.text.index('数字政府')}"})
            kb.confirm_item(uid, word["id"])
            composed = [source_validation.check_text(uid, category["id"], q, source.text) for q in QUOTES]
            assert all(r["complete"] and r["body"] == q for r, q in zip(composed, QUOTES))
            sections = []
            for sid, quote in zip(("news_lead", "main_body", "background", "closing"), QUOTES):
                start = source.text.index(quote)
                sections.append({"section": sid, "nodes": [{"type": "paragraph", "text": quote + "[1]",
                    "citation_evidence": [{"citation_id": 1, "quote": quote, "start": start, "end": start + len(quote)}]}]})
            doc = {"document_type": "institution_publicity", "sections": sections,
                   "citations": [{"id": 1, "title": source.title, "material_id": imported["material_id"]}]}
            checked = source_validation.validate(uid, doc, TITLE, category["id"], "")
            assert checked["complete"], checked["gaps"]
            result = docx_export.export_docx(doc, "final", title_text=TITLE, validation_id=checked["validation_id"])
            assert result["compliance"]["is_compliant_final"]
            document = out / "public-source-checked.docx"
            document.write_bytes(base64.b64decode(result["docx"]))
            (out / "source-original.html").write_bytes(base64.b64decode(source.raw))
            (out / "source-text.txt").write_text(source.text, encoding="utf-8")
            report = {"source_url": URL, "title": source.title, "publisher": source.publisher,
                      "publication_role": source.publication_role, "published_at": source.published_at,
                      "acquired_at": saved["acquired_at"], "content_level": source.content_level,
                      "raw_sha256": saved["raw_hash"], "parsed_sha256": saved["content_hash"],
                      "document_sha256": hashlib.sha256(document.read_bytes()).hexdigest(),
                      "pending_before_confirmation": True, "automated_confirmation": True,
                      "production_database_used": False, "formal_human_review": "awaiting_material_owner",
                      "reading_scope": "four_original_quotes_and_title", "whole_document_read": False,
                      "independent_fact_verified": False, "technical_source_check": checked,
                      "controlled_expressions": composed, "citation_count": len(checked["citation_mapping"])}
            (out / "public-source-check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({"source_url": URL, "quotes": len(QUOTES), "citations": report["citation_count"],
                              "technical_source_check": checked["complete"], "formal_human_review": False}))
        finally:
            request_context.reset(token)


if __name__ == "__main__":
    main()
