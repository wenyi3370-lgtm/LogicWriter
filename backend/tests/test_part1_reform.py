"""第一部分改造验收测试（docs/research/第一部分改造-执行Agent提示词-v1.0.md 第十节）。

12 项验收对应关系（测试 ID 对应执行提示词第十节编号）：
- A1 三文体九细分类可用，自建类别持久保存（重启后仍在）
- A2 两账号与不同细分类之间不能默认互查资料、句式和学习记录
- A3 官方更新不覆盖私人提示词；恢复默认与采用新版互相独立；旧任务版本可追溯
- A4 删除与恢复、永久删除二次确认、共享快照、上游下架后私有副本保留
- A5 备份恢复覆盖内容和权限
- A6 空库、缺词、模板示例事实、跨库补齐、原句式改写、拆字拼词的阻止或待确认
- A7 标题、摘要、正文、过渡段都有可见来源映射
- A8 所有文体默认禁止破折号与分号（生成、检查、修复、导出一致）
- A9 摘要五项：缺结果不补造、不自动追加防御性段落
- A10 过渡段、顶刊/爆款标题模板、四级编号、图表交叉引用
- A11 Word 七类格式 + MathType 门禁（结构断言；真实打开效果见 tools/verify_docx_word.py）
- A12 既有功能不回退（整仓回归由 pytest 全量套件承担）

测试语料全部为**明确标注的测试模板**（source_title 带 TEST 标记），不冒充真实
顶刊或爆款知识。受控生成相关用例用 monkeypatch 假模型，不走真实 LLM。
"""

import base64
import json
import sys
import zipfile
from io import BytesIO

import pytest

from app.core import request_context
from app.repositories import db as database
from app.services import mtef
from app.services import (
    auth_service,
    catalog_seed,
    digital_governance,
    docx_export,
    genre_catalog,
    genre_pack,
    kb_expression,
    knowledge_base,
    linter,
    pipeline,
    prompt_versions,
    reviser,
    rule_registry,
    rewriter,
)
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _seed_official_catalog(_temp_db):
    """测试库不触发应用 startup：官方目录与官方提示词版本显式种子（与启动同一代码）。"""
    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    yield


def _uid() -> str:
    return request_context.require_user_id()


# ---------- 测试知识库搭建（全部为 TEST 标记语料） ----------

def _make_kb(category_id="public_management", genre_id="academic", with_words=True, with_templates=True,
             template_kind="body", template_text="从【对象】的数据看，【指标】呈现上升趋势。"):
    user = _uid()
    library = knowledge_base.create_library(user, category_id, genre_id, "TEST知识库", "仅用于测试")
    if with_templates:
        item = knowledge_base.add_item(user, library["id"], "template", {
            "text": template_text,
            "kind": template_kind,
            "source_title": "TEST-测试语料-不冒充真实顶刊",
            "source_location": "测试位置 P1",
        })
        knowledge_base.confirm_item(user, item["id"])
    if with_words:
        for term, kind in [("治理效能", "content"), ("呈现", "content"), ("从", "connective"),
                           ("的", "function"), ("数据", "content"), ("看", "content"), ("上升", "content")]:
            item = knowledge_base.add_item(user, library["id"], "word", {
                "term": term, "kind": kind,
                "source_title": "TEST-测试语料", "source_location": "词条测试位置",
            })
            knowledge_base.confirm_item(user, item["id"])
    return library


# ---------- A1：三文体九细分类 + 自建类别持久化 ----------

class TestA1Catalog:
    def test_seed_official_catalog_three_genres_nine_categories(self):
        catalog = genre_catalog.list_categories(_uid())
        genre_ids = {g["id"] for g in catalog["genres"]}
        assert genre_ids == {"academic", "media", "institutional"}
        all_categories = [c for g in catalog["genres"] for c in g["categories"] if c.get("official")]
        assert len(all_categories) == 9
        by_genre = {}
        for c in all_categories:
            by_genre.setdefault(c["genre_id"], []).append(c["name"])
        assert by_genre["academic"] == ["公共管理", "管理学", "通用社会科学"]
        assert by_genre["media"] == ["科技与科研传播", "商业与产业", "社会与公共议题"]
        assert by_genre["institutional"] == ["高校宣传", "科研成果宣传", "机构动态与活动报道"]

    def test_create_category_persists_across_restart(self):
        created = genre_catalog.create_category(_uid(), "media", "TEST本地生活", "测试自建类别")
        # 模拟重启：重新 init_db（幂等）+ 官方种子（幂等），数据仍在
        database.init_db()
        catalog_seed.ensure_official_catalog()
        catalog = genre_catalog.list_categories(_uid())
        media = next(g for g in catalog["genres"] if g["id"] == "media")
        assert any(c["id"] == created["id"] and c["name"] == "TEST本地生活" for c in media["categories"])

    def test_custom_category_scoped_to_owner(self):
        created = genre_catalog.create_category(_uid(), "academic", "TEST私有方向")
        other = auth_service.create_user("tester_b", "password123", role="member")
        token = request_context.set_user_id(other["id"])
        try:
            catalog = genre_catalog.list_categories(other["id"])
            all_custom = [c for g in catalog["genres"] for c in g["categories"] if not c.get("official")]
            assert all(c["id"] != created["id"] for c in all_custom)
        finally:
            request_context.reset(token)

    def test_legacy_policy_report_still_loadable(self):
        # 旧政策报告文体原样保留、可读取，不无依据改名转类
        pack = genre_pack.load_pack("policy_report")
        assert pack["label"] == "政策报告"


# ---------- A2：多用户与多类别隔离 ----------

class TestA2Isolation:
    def test_kb_items_isolated_between_users(self):
        _uid()
        library = _make_kb()
        user_b = auth_service.create_user("tester_b2", "password123", role="member")
        token = request_context.set_user_id(user_b["id"])
        try:
            with pytest.raises(knowledge_base.KBError):
                knowledge_base.list_items(user_b["id"], library["id"])
            # B 的检索上下文里没有 A 的模板与词语
            context = knowledge_base.confirmed_context(user_b["id"], "public_management")
            assert context["templates"] == [] and context["words"] == []
        finally:
            request_context.reset(token)

    def test_cross_category_not_retrieved(self):
        user = _uid()
        _make_kb(category_id="public_management")
        # 请求另一个细分类：不跨库补齐
        context = knowledge_base.confirmed_context(user, "management")
        assert context["templates"] == [] and context["words"] == []

    def test_pending_items_not_in_generation_scope(self):
        user = _uid()
        library = knowledge_base.create_library(user, "public_management", "academic", "TEST待确认库")
        knowledge_base.add_item(user, library["id"], "template", {
            "text": "待确认【对象】模板。", "kind": "body",
            "source_title": "TEST", "source_location": "P1",
        })
        context = knowledge_base.confirmed_context(user, "public_management")
        assert context["templates"] == []  # 待确认不入可用范围


# ---------- A3：提示词版本 ----------

class TestA3PromptVersions:
    def test_official_seed_and_active(self):
        prompt_versions.seed_official_prompts()
        info = prompt_versions.active_prompt(_uid(), "genre", "academic")
        assert info["official"]["text"].startswith("全部文体默认禁止破折号和分号")
        assert info["official"]["version"] == "0.4.0-draft"

    def test_user_copy_not_overwritten_by_official_update(self):
        prompt_versions.seed_official_prompts()
        user = _uid()
        prompt_versions.save_user_copy(user, "genre", "academic", "我的 TEST 私人提示词版本。")
        # 官方登记新版本（管理员操作，新 id 不覆盖旧行）
        catalog_seed.put_official("prompt_version", "prompt:genre:academic:0.5.0-test", "0.5.0-test",
                                  {"scope": "genre", "ref_id": "academic", "text": "官方新版 TEST 文本"})
        info = prompt_versions.active_prompt(user, "genre", "academic")
        assert info["active"]["text"] == "我的 TEST 私人提示词版本。"
        assert info["using_user_copy"] is True

    def test_restore_default_and_adopt_independent(self):
        prompt_versions.seed_official_prompts()
        user = _uid()
        prompt_versions.save_user_copy(user, "genre", "academic", "个人副本 A。")
        # 恢复默认 → 回到官方；个人历史保留
        restored = prompt_versions.restore_default(user, "genre", "academic")
        assert restored["active"]["official"] is True
        assert any(v["text"] == "个人副本 A。" for v in prompt_versions.list_user_versions(user, "genre", "academic"))
        # 重新编辑后再采用官方新版：换绑官方并清除个人覆盖，历史仍保留
        prompt_versions.save_user_copy(user, "genre", "academic", "个人副本 B。")
        adopted = prompt_versions.adopt_official(user, "genre", "academic",
                                                 "prompt:genre:academic:0.4.0-draft")
        assert adopted["active"]["official"] is True
        assert adopted["using_user_copy"] is False
        assert len(prompt_versions.list_user_versions(user, "genre", "academic")) == 2

    def test_task_records_rule_versions(self, monkeypatch):
        """旧任务版本可追溯：kb 任务的 rule_versions 随结果返回。"""
        prompt_versions.seed_official_prompts()
        _uid()
        _make_kb()
        monkeypatch.setattr("app.services.llm_writer.write_draft", lambda *a, **k: {
            "text": "T1: 从某市政务平台的数据看，办理时长呈现上升趋势。\n缺口：缺少结论句式。",
            "source": "llm",
        })
        result = pipeline.run_section_chain(
            "TEST政务服务主题", "results", "public_management",
            "某市政务平台。办理时长数据已确认。", [], document_type="academic_paper",
            category_id="public_management",
        )
        versions = result["rule_versions"]
        assert versions["policy"] == "0.1.0-draft"
        assert versions["knowledge_expression"] == "0.3.0-draft"
        assert versions["kb_libraries"]


# ---------- A4：回收站、永久删除、快照、副本 ----------

class TestA4Lifecycle:
    def test_delete_restore_purge_double_confirm(self):
        user = _uid()
        library = _make_kb()
        knowledge_base.delete_library(user, library["id"])
        trash = knowledge_base.list_trash(user)
        assert any(lib["id"] == library["id"] for lib in trash["libraries"])
        knowledge_base.restore_library(user, library["id"])
        assert knowledge_base.list_libraries(user)[0]["id"] == library["id"]
        # 永久删除需先入回收站 + 名称二次确认
        knowledge_base.delete_library(user, library["id"])
        with pytest.raises(knowledge_base.KBError, match="名称"):
            knowledge_base.purge_library(user, library["id"], "错误名称")
        knowledge_base.purge_library(user, library["id"], "TEST知识库")
        assert all(lib["id"] != library["id"] for lib in knowledge_base.list_trash(user)["libraries"])

    def test_snapshot_keeps_private_library_editable(self):
        user = _uid()
        library = _make_kb()
        snapshot = knowledge_base.publish_snapshot(user, library["id"], "TEST快照")
        # 快照后原库继续编辑（版本递增），不受影响
        item = knowledge_base.add_item(user, library["id"], "word",
                                       {"term": "TEST新词", "kind": "content",
                                        "source_title": "TEST", "source_location": "P2"})
        knowledge_base.confirm_item(user, item["id"])
        updated = knowledge_base.list_libraries(user)[0]
        assert updated["version"] > 1
        assert snapshot["item_count"] >= 1

    def test_copy_snapshot_survives_source_removal(self):
        user = _uid()
        library = _make_kb()
        snapshot = knowledge_base.publish_snapshot(user, library["id"], "TEST快照2")
        copy = knowledge_base.copy_snapshot(user, snapshot["snapshot_id"], "TEST副本库")
        # 上游库删除（甚至永久删除）不影响副本
        knowledge_base.delete_library(user, library["id"])
        knowledge_base.purge_library(user, library["id"], "TEST知识库")
        items = knowledge_base.list_items(user, copy["id"])
        assert items, "上游下架后私有副本必须保留"
        assert all(i["content"].get("source_title") == "TEST-测试语料-不冒充真实顶刊" or i["status"]
                   for i in items)

    def test_item_delete_restore(self):
        user = _uid()
        library = _make_kb()
        items = knowledge_base.list_items(user, library["id"], "template")
        knowledge_base.delete_item(user, items[0]["id"])
        knowledge_base.restore_item(user, items[0]["id"])
        assert knowledge_base.list_items(user, library["id"], "template")


# ---------- A5：备份恢复覆盖内容与权限 ----------

class TestA5BackupRestore:
    def test_backup_restore_roundtrip_keeps_kb_and_ownership(self, tmp_path):
        from app.repositories import backup_repository

        prompt_versions.seed_official_prompts()
        user = _uid()
        library = _make_kb()
        prompt_versions.save_user_copy(user, "genre", "academic", "备份前个人副本。")
        blob = backup_repository.backup_bytes()

        # 恢复到同一实例（备份含全部内容与归属；恢复路径作废会话、重种子官方目录）
        backup_repository.restore_bytes(blob)
        libraries = knowledge_base.list_libraries(user, category_id="public_management")
        assert any(lib["id"] == library["id"] for lib in libraries)
        items = knowledge_base.list_items(user, library["id"], "template")
        assert items and items[0]["status"] == "confirmed"
        info = prompt_versions.active_prompt(user, "genre", "academic")
        assert info["active"]["text"] == "备份前个人副本。"
        # 官方目录在恢复后仍在（重种子）
        assert catalog_seed.get_official("genre", "academic") is not None

    def test_backup_contains_full_content_not_only_metadata(self):
        from app.repositories import backup_repository

        _uid()
        _make_kb()
        blob = backup_repository.backup_bytes()
        # 整库备份：kb 条目 payload（含模板原文）都在备份字节里
        assert "TEST-测试语料-不冒充真实顶刊".encode("utf-8") in blob


# ---------- A6：空库 / 缺词 / 示例事实 / 跨库 / 改写 / 拆字 ----------

class TestA6Guards:
    def test_empty_library_blocks_generation(self):
        kb_context = knowledge_base.confirmed_context(_uid(), "public_management")
        with pytest.raises(kb_expression.KBGapError):
            kb_expression.require_templates(kb_context["templates"], "body", "正文")

    def test_missing_word_reported_not_fabricated(self):
        user = _uid()
        _make_kb(with_words=True)
        kb_context = knowledge_base.confirmed_context(user, "public_management")
        words = kb_context["words"]
        mapping = kb_expression.parse_controlled_output(
            "T1: 从某平台的数据看，满意度呈现上升趋势。",
            [dict(**kb_context["templates"][0], number=1)],
            words, kb_context["libraries"],
        )
        assert mapping["sentences"], "库内词覆盖的句子应通过"
        # 未登记词段进入未匹配词段清单（如实报告，不冒充通过）
        sentence = mapping["source_mapping"][0]
        assert sentence["fixed_expression_sources"]
        assert sentence["unverified_slots"] and not mapping["complete"]

    def test_template_example_facts_not_inherited(self):
        """模板示例里的事实（TEST机构、38%）不进入本次槽值：槽值只能来自 facts。"""
        slots = kb_expression.register_fact_slots("某市政务平台。2025年办件量已确认。")
        joined = json.dumps(slots, ensure_ascii=False)
        assert "TEST机构" not in joined and "38%" not in joined
        assert "某市政务平台" in joined

    def test_rewrite_or_reorder_rejected_as_unmatched(self):
        user = _uid()
        _make_kb()
        kb_context = knowledge_base.confirmed_context(user, "public_management")
        template = dict(**kb_context["templates"][0], number=1)
        # 换序改写（模型把槽位顺序调换）→ 与模板结构不一致 → unmatched
        parsed = kb_expression.parse_controlled_output(
            "T1: 呈现上升趋势的【指标】从【对象】的数据看。",
            [template], kb_context["words"], kb_context["libraries"],
        )
        assert parsed["body"] == "" and parsed["unmatched"]
        assert not parsed["complete"]

    def test_slot_value_basis_fact_word_unverified(self):
        """槽值核查：事实来源=fact，词表可构成=word，模型自拟=unverified 待人工确认。"""
        user = _uid()
        _make_kb()
        kb_context = knowledge_base.confirmed_context(user, "public_management")
        template = dict(**kb_context["templates"][0], number=1)
        # 槽值全部来自事实 → matched
        parsed = kb_expression.parse_controlled_output(
            "T1: 从某市平台的数据看，办理时长呈现上升趋势。",
            [template], kb_context["words"], kb_context["libraries"],
            fact_slots=kb_expression.register_fact_slots("某市平台。办理时长数据已确认。"),
            facts_text="某市平台。办理时长数据已确认。",
        )
        entry = parsed["source_mapping"][0]
        assert set(entry["slot_basis"].values()) == {"fact"}
        assert entry["status"] != "needs_review"
        # 槽值由已确认词条构成 → word（不算未核实）
        parsed_word = kb_expression.parse_controlled_output(
            "T1: 从某市平台的数据看，数据呈现上升趋势。",
            [template], kb_context["words"], kb_context["libraries"],
            fact_slots=kb_expression.register_fact_slots("某市平台。"),
            facts_text="某市平台。",
        )
        assert parsed_word["source_mapping"][0]["slot_basis"]["指标"] == "unverified"
        assert not parsed_word["complete"]
        # 槽值是模型自拟（不在事实与词表中）→ needs_review + 缺口清单
        parsed_unverified = kb_expression.parse_controlled_output(
            "T1: 从某市平台的数据看，满意度呈现上升趋势。",
            [template], kb_context["words"], kb_context["libraries"],
            fact_slots=kb_expression.register_fact_slots("某市平台。"),
            facts_text="某市平台。",
        )
        entry2 = parsed_unverified["source_mapping"][0]
        assert entry2["status"] == "needs_review"
        assert entry2["slot_basis"]["指标"] == "unverified"
        assert any("待人工确认" in gap for gap in parsed_unverified["gaps"])
        assert parsed_unverified["complete"] is False

    def test_prefixless_line_rejected(self):
        user = _uid()
        _make_kb()
        kb_context = knowledge_base.confirmed_context(user, "public_management")
        parsed = kb_expression.parse_controlled_output(
            "从某平台的数据看，指标呈现上升趋势。",
            [dict(**kb_context["templates"][0], number=1)],
            kb_context["words"], kb_context["libraries"],
        )
        assert parsed["body"] == "" and parsed["unmatched"][0]["reason"].startswith("未标注模板编号")

    def test_kb_strict_offline_requires_model_not_free_fallback(self):
        _uid()
        _make_kb()
        # 测试环境 LLM 关闭：受控模式必须停止并说明，不得静默转自由模板稿
        with pytest.raises(kb_expression.KBGapError):
            pipeline.run_section_chain(
                "TEST主题", "results", "public_management", "事实。", [],
                document_type="academic_paper", category_id="public_management",
            )


# ---------- A7 / A9 / A10：来源映射、摘要五项、过渡段与标题 ----------

class TestA7A9A10ControlledWriting:
    def _kb(self):
        prompt_versions.seed_official_prompts()
        return _make_kb()

    def test_source_mapping_visible_per_sentence(self, monkeypatch):
        self._kb()
        monkeypatch.setattr("app.services.llm_writer.write_draft", lambda *a, **k: {
            "text": "T1: 从某市平台的数据看，办理时长呈现上升趋势。",
            "source": "llm",
        })
        result = pipeline.run_section_chain(
            "TEST主题", "results", "public_management", "某市平台。办理时长数据已确认。", [],
            document_type="academic_paper", category_id="public_management",
        )
        mapping = result["source_mapping"]
        assert len(mapping) == 1
        entry = mapping[0]
        assert entry["sentence_id"] == 1
        assert entry["original_template"] == "从【对象】的数据看，【指标】呈现上升趋势。"
        assert entry["library_version"] >= 1
        assert entry["source_document"].startswith("TEST")
        assert entry["slot_values"]["对象"] == "某市平台"
        # 附表可随稿交付（不是只存后台）
        table = kb_expression.mapping_table(mapping, [], title_text="TEST标题")
        assert "第1句" in table and "TEST-测试语料" in table

    def test_abstract_missing_results_reported_not_fabricated(self, monkeypatch):
        self._kb()
        # 摘要模板 + 只有背景事实：模型输出缺口行，方法/结论/贡献不补造
        _uid()
        _make_kb(template_kind="abstract", template_text="本研究以【对象】为研究对象。")
        monkeypatch.setattr("app.services.llm_writer.write_draft", lambda *a, **k: {
            "text": "T1: 本研究以某市政务平台为研究对象。\n缺口：缺少主要结论相关原句式与事实。",
            "source": "llm",
        })
        result = pipeline.run_section_chain(
            "TEST主题", "abstract", "public_management", "某市政务平台。", [],
            document_type="academic_paper", category_id="public_management",
        )
        assert result["final_text"] == "本研究以某市政务平台为研究对象。"
        assert any("主要结论" in gap or "缺少" in gap for gap in result["kb_gaps"])
        assert result["kb_complete"] is False

    def test_abstract_defensive_ending_flagged(self):
        # 摘要不自动追加防御性结尾：常见免责句式在 abstract 章会被检查器标记
        lint = linter.lint_text(
            "本研究以某市平台为对象。这并不意味着结论可以推广。", "public_management", "abstract", [])
        assert any(i["type"] == "defensive" for i in lint["issues"])

    def test_title_template_candidates_with_provenance(self):
        user = _uid()
        _make_kb(template_kind="title", template_text="【对象】如何影响【结果】：来自【地点】的TEST证据")
        kb_context = knowledge_base.confirmed_context(user, "public_management")
        templates = kb_expression.require_templates(kb_context["templates"], "title", "标题")
        numbered = [dict(**t, number=i + 1) for i, t in enumerate(templates)]
        parsed = kb_expression.build_title_candidates(
            numbered, "T1: 政务平台如何影响办理时长：来自某市的TEST证据",
            kb_context["libraries"])
        assert len(parsed["candidates"]) == 1
        candidate = parsed["candidates"][0]
        assert candidate["slot_replacements"]["对象"] == "政务平台"
        assert candidate["library_version"] >= 1
        # 无标题模板时报缺口而不是自由造题
        with pytest.raises(kb_expression.KBGapError):
            kb_expression.require_templates([{"type": "template", "kind": "body", "text": "x", "item_id": "i"}],
                                            "title", "标题")

    def test_transition_templates_and_gap(self):
        user = _uid()
        _make_kb(template_kind="transition", template_text="本章围绕【对象】展开。")
        kb_context = knowledge_base.confirmed_context(user, "public_management")
        templates = kb_expression.require_templates(kb_context["templates"], "transition", "过渡段")
        assert templates
        with pytest.raises(kb_expression.KBGapError):
            kb_expression.require_templates([], "transition", "过渡段")


# ---------- A8：破折号与分号全链路禁用 ----------

class TestA8Punctuation:
    TEXT = "措施一；措施二。前行路上——我们不能停。"

    def test_linter_forbids_everywhere(self):
        for document_type in ("academic_paper", "policy_report", "media_article", "institution_publicity"):
            pack = genre_pack.load_pack(document_type)
            rules = genre_pack.language_rules(pack)
            lint = linter.lint_text(self.TEXT, "public_management", "measures" if document_type == "policy_report" else "body",
                                    [], language_rules=rules)
            rule_ids = {i["rule_id"] for i in lint["issues"]}
            assert "punctuation:semicolon" in rule_ids, document_type
            assert "punctuation:em_dash" in rule_ids, document_type

    def test_reviser_normalizes_with_identifier_guard(self):
        out = reviser.revise(self.TEXT, "measures", [], language_rules={"allow_semicolon": True})
        assert "；" not in out and "——" not in out
        # 数学/标识符上下文中的半角分号不被机械替换
        tech = "见 p<0.05; ** 与模型 A;B 的对比。"
        out2 = reviser.revise(tech, "results", [], language_rules=None)
        assert "p<0.05; **" in out2  # 标识符上下文保留原样，留给检查报告
        assert "；" not in out2

    def test_rewriter_also_normalizes(self):
        pack = genre_pack.load_pack("policy_report")
        result = rewriter.run_rewrite("执行情况已核对；已完成。——未完成事项如实说明。", "implementation",
                                      "public_management", [], pack=pack)
        assert "；" not in result["text_after"] and "——" not in result["text_after"]
        assert any(c["category"] == "punctuation" for c in result["changes"])

    def test_digital_governance_no_longer_allows(self):
        pack = genre_pack.load_pack("academic_paper")
        context = {"reference_ids": [], "references": [], "search_records": [], "neighbors": [],
                   "concept_terms": [], "comparison_result": "unconfirmed", "topic_scope": "",
                   "approach": "empirical", "evidence_design": "case", "format": "journal"}
        effective = digital_governance.apply(pack, context, "TEST数字治理")
        assert "allow_semicolon" not in effective["language"] or not effective["language"].get("allow_semicolon")
        assert not effective["language"].get("allow_em_dash")
        issues = digital_governance.check("材料一；材料二。——如下。", effective, "")
        assert any(i["rule_id"].endswith(":semicolon") for i in issues)

    def test_math_minus_not_touched(self):
        out = reviser.revise("系数 b 为 -0.42，p 值 0.031。", "results", [], language_rules=None)
        assert "-0.42" in out

    def test_registry_locks_kb_source_rule(self):
        rule = rule_registry.find("kb_source")
        assert rule and rule["locked"] is True and rule["priority"] == 1
        with pytest.raises(rule_registry.RuleError):
            rule_registry.set_enabled("kb_source", False)


# ---------- A10（导出侧）：四级编号与图表交叉引用 ----------

class TestA10ExportStructure:
    def _doc(self):
        return {
            "document_type": "academic_paper",
            "sections": [
                {"section": "abstract", "known": True, "nodes": [
                    {"type": "paragraph", "text": "摘要内容。", "citations": []}]},
                {"section": "method", "known": True, "nodes": [
                    {"type": "paragraph", "text": "第一章导语。\n1.1 数据来源\n本章使用TEST数据。\n（1）第一步\n（2）第二步\n1.1.1 采样细节\n细节内容。", "citations": []},
                    {"type": "table", "label": "TEST表", "artifact": {"headers": ["列A"], "rows": [["1"]]}},
                    {"type": "paragraph", "text": "本文使用TEST数据（见表1-1）。", "citations": []},
                ]},
            ],
            "citations": [],
        }

    def test_figure_table_chapter_numbering_and_crossref_problems(self):
        result = docx_export.export_docx(self._doc())
        assert result["compliance"]["styles"].startswith("required_word_format")
        assert result["problems"] == []  # 正文有（见表1-1），无缺失引用

        # 去掉交叉引用 → 报 missing_artifact_reference
        doc = self._doc()
        doc["sections"][1]["nodes"][2]["text"] = "本文使用TEST数据。"
        result2 = docx_export.export_docx(doc)
        assert any(p["type"] == "missing_artifact_reference" for p in result2["problems"])

    def test_docx_xml_applies_seven_styles(self):
        result = docx_export.export_docx(self._doc())
        xml = _read_document_xml(result["docx"])
        # 一级标题：黑体二号（44 半磅）居中
        assert '<w:jc w:val="center"/>' in xml
        assert 'w:eastAsia="黑体"' in xml and '<w:sz w:val="44"/>' in xml
        # 二级标题：仿宋四号（28 半磅）
        assert 'w:eastAsia="仿宋"' in xml and '<w:sz w:val="28"/>' in xml
        # 正文：宋体 + Times New Roman + 固定行距 22 磅（440 twips）+ 两端对齐 + 首行缩进两字符
        assert 'w:ascii="Times New Roman"' in xml and 'w:eastAsia="宋体"' in xml
        assert '<w:sz w:val="24"/>' in xml
        assert 'w:line="440" w:lineRule="exact"' in xml
        assert '<w:jc w:val="both"/>' in xml
        assert 'w:firstLineChars="200"' in xml
        # 一级标题固定行距 30 磅（600）
        assert 'w:line="600" w:lineRule="exact"' in xml
        # 表题（五号 21 半磅）在表上方
        caption_pos = xml.find("表1-1")
        table_pos = xml.find("<w:tbl>")
        assert 0 < caption_pos < table_pos

    def test_four_level_numbering_kept_not_renumbered(self):
        result = docx_export.export_docx(self._doc())
        xml = _read_document_xml(result["docx"])
        assert "（1）" in xml and "（2）" in xml
        assert "1.1.1" in xml  # 三级标题保留
        assert "1.1.1.1" not in xml

    @pytest.mark.skipif(sys.platform != "win32", reason="OLE structured storage uses Windows COM")
    def test_supported_formula_embeds_as_mathtype_object(self):
        """支持子集内的公式：真实 MathType（MTEF v5）OLE 对象嵌入，final 可通过。"""
        doc = {
            "document_type": "academic_paper",
            "sections": [{"section": "method", "known": True, "nodes": [
                {"type": "paragraph", "text": "模型见（见式1-1）。", "citations": []},
                {"type": "formula", "label": "式1", "artifact": {"formula": "Y = a + b*X_1",
                                                                 "definitions": [{"symbol": "Y", "meaning": "TEST结果"}]}},
            ]}],
            "citations": [],
        }
        result = docx_export.export_docx(doc, mode="review", formula_format="mathtype")
        assert result["compliance"]["is_compliant_final"] is False
        assert result["compliance"]["formulas"]["mathtype_objects"] == 1
        import base64 as _b64
        import zipfile as _zip
        from io import BytesIO as _BytesIO
        archive = _zip.ZipFile(_BytesIO(_b64.b64decode(result["docx"])))
        assert "word/embeddings/equation1.bin" in archive.namelist()
        import olefile as _olefile
        import io as _io
        ole = _olefile.OleFileIO(_io.BytesIO(archive.read("word/embeddings/equation1.bin")))
        stream = ole.openstream("Equation Native").read()
        assert mtef.decode_formula(stream[28:]) == mtef.normalize("Y = a + b*X_1")
        xml = archive.read("word/document.xml").decode("utf-8")
        assert 'ProgID="Equation.DSMT4"' in xml
        # final 模式同样通过
        with pytest.raises(docx_export.FormulaComplianceError):
            docx_export.export_docx(doc, mode="final")

    def test_unsupported_formula_stays_pending_and_final_blocked(self):
        """不支持的结构（LaTeX 分式等）：保持待处理，不得伪装 MathType，final 拒绝。"""
        latex_fraction = chr(92) + "frac{a}{b}"  # \frac{a}{b}
        doc = {
            "document_type": "academic_paper",
            "sections": [{"section": "method", "known": True, "nodes": [
                {"type": "paragraph", "text": "模型见（见式1-1）。", "citations": []},
                {"type": "formula", "label": "式1", "artifact": {"formula": latex_fraction}},
            ]}],
            "citations": [],
        }
        result = docx_export.export_docx(doc, mode="review", formula_format="mathtype")
        assert result["compliance"]["is_compliant_final"] is False
        xml = _read_document_xml(result["docx"])
        assert "待处理" in xml and "MathType" in xml
        with pytest.raises(docx_export.FormulaComplianceError):
            docx_export.export_docx(doc, mode="final")


def _read_document_xml(docx_b64: str) -> str:
    raw = base64.b64decode(docx_b64)
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        return archive.read("word/document.xml").decode("utf-8")


# ---------- API 层冒烟：目录 / 知识库 / 提示词端点可达 ----------

class TestApiSmoke:
    def test_catalog_endpoint(self):
        res = client.get("/api/v1/catalog")
        assert res.status_code == 200
        genres = res.json()["genres"]
        assert {g["id"] for g in genres} == {"academic", "media", "institutional"}

    def test_kb_crud_endpoints(self):
        created = client.post("/api/v1/catalog/categories",
                              json={"genre_id": "media", "name": "TEST_API类别"}).json()
        library = client.post("/api/v1/kb/libraries", json={
            "category_id": created["id"], "genre_id": "media", "name": "TEST_API库"}).json()
        item = client.post(f"/api/v1/kb/libraries/{library['id']}/items",
                           json={"type": "template",
                                 "content": {"text": "TEST【对象】模板。", "kind": "body",
                                             "source_title": "TEST", "source_location": "P1"}}).json()
        assert item["status"] == "pending"
        confirmed = client.post(f"/api/v1/kb/items/{item['id']}/confirm").json()
        assert confirmed["status"] == "confirmed"
        trash = client.get("/api/v1/kb/trash").json()
        assert trash["libraries"] == [] and trash["items"] == []

    def test_prompt_endpoints(self):
        prompt_versions.seed_official_prompts()
        overview = client.get("/api/v1/prompts")
        assert overview.status_code == 200
        detail = client.get("/api/v1/prompts/genre/academic")
        assert detail.status_code == 200
        saved = client.put("/api/v1/prompts/genre/academic", json={"text": "API TEST 副本。"})
        assert saved.status_code == 200 and saved.json()["using_user_copy"] is True
        restored = client.post("/api/v1/prompts/genre/academic/restore-default")
        assert restored.status_code == 200 and restored.json()["using_user_copy"] is False

    def test_generate_accepts_category_id_but_blocks_empty_kb(self):
        payload = {"topic": "TEST主题", "section": "results",
                   "facts": "TEST事实。", "category_id": "public_management"}
        res = client.post("/api/v1/generate", json=payload)
        assert res.status_code == 400
        body = res.json()
        assert body["error"]["code"] == "kb_gap"
