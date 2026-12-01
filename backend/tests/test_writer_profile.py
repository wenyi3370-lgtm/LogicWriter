"""v1.0 Writer Profile：累计纠错显式化为偏好，并参与用户语料检索排序。"""

from fastapi.testclient import TestClient

from app.main import app
from app.services import correction_memory, language_engine, user_corpus, writer_profile

client = TestClient(app)


def test_empty_profile_shape():
    profile = writer_profile.build_profile()
    assert profile == {
        "total_corrections": 0,
        "disliked_patterns": [],
        "preferences": [],
    }
    assert writer_profile.style_penalty("任意文本") == 0.0


def test_profile_aggregates_removed_patterns():
    correction_memory.learn_correction("技术赋能形成了治理闭环。", "技术支持形成了治理流程。")
    correction_memory.learn_correction("运用赋能话语推进工作。", "运用支持话语推进工作。")
    profile = writer_profile.build_profile()
    assert profile["total_corrections"] == 2
    disliked = {d["pattern"]: d["count"] for d in profile["disliked_patterns"]}
    assert disliked["赋能"] == 2
    assert disliked["闭环"] == 1
    assert profile["preferences"], "应至少提炼出一条偏好陈述"


def test_disliked_patterns_ordered_by_count():
    for _ in range(3):
        correction_memory.learn_correction("赋能相关表述。", "支持相关表述。")
    correction_memory.learn_correction("闭环相关表述。", "流程相关表述。")
    disliked = writer_profile.disliked_patterns()
    assert disliked[0]["pattern"] == "赋能" and disliked[0]["count"] == 3
    assert disliked[1]["pattern"] == "闭环" and disliked[1]["count"] == 1


def test_profile_penalty_demotes_user_segments():
    # 两条用户语料，仅一条含「赋能」；未学习纠错时二者基础分相同
    # （入库切分会去掉句尾标点，比对时不含「。」）
    user_corpus.upload_articles(
        [
            {"title": "A", "content": "平台治理需要制度保障与资源投入。"},
            {"title": "B", "content": "平台治理需要赋能与资源投入。"},
        ],
        domain="public_management",
    )
    clean_text = "平台治理需要制度保障与资源投入"
    disliked_text = "平台治理需要赋能与资源投入"
    terms = ["平台治理"]
    before = language_engine.retrieve("public_management", "results", top_k=8, query_terms=terms)
    before_texts = [h["phrase"] for h in before if h["source"] == "user_corpus"]
    assert set(before_texts) == {clean_text, disliked_text}

    # 用户删除「赋能」后，Profile 应把含「赋能」的片段压到不含的之后
    correction_memory.learn_correction("平台治理需要赋能与资源投入。", "平台治理需要资源投入。")
    after = language_engine.retrieve("public_management", "results", top_k=8, query_terms=terms)
    user_texts = [h["phrase"] for h in after if h["source"] == "user_corpus"]
    assert clean_text in user_texts
    if disliked_text in user_texts:
        # 即使仍在 top_k，也必须排在干净片段之后
        assert user_texts.index(clean_text) < user_texts.index(disliked_text)
        # 且相对无 Profile 时发生降权：干净片段在前
    assert writer_profile.style_penalty(disliked_text) > 0
    assert writer_profile.style_penalty(clean_text) == 0.0


def test_penalty_only_applies_to_user_segments():
    """内置语料不受 Profile 降权影响（v0.1 基线保护）。"""
    correction_memory.learn_correction("技术赋能推动了发展。", "技术支持推动了发展。")
    hits = language_engine.retrieve("public_management", "results")
    assert hits  # 内置语料照常返回
    assert all(h["source"] != "user_corpus" or "赋能" not in h["phrase"] for h in hits)


def test_profile_endpoint():
    res = client.get("/api/v1/profile")
    assert res.status_code == 200
    data = res.json()["profile"]
    assert set(data) == {"total_corrections", "disliked_patterns", "preferences"}


def test_profile_endpoint_reflects_correction():
    client.post("/api/v1/corrections", json={"original": "治理赋能闭环表述。", "edited": "治理支持流程表述。"})
    res = client.get("/api/v1/profile")
    patterns = {d["pattern"] for d in res.json()["profile"]["disliked_patterns"]}
    assert {"赋能", "闭环"} <= patterns


def test_prompt_guidance_empty_without_corrections():
    """核心不变量：无纠错历史时提示词段为空串（调用方整段省略，提示词零变化）。"""
    assert writer_profile.prompt_guidance() == ""


def test_prompt_guidance_contains_disliked_and_preferences():
    correction_memory.learn_correction("技术赋能形成了治理闭环。", "技术支持形成了治理流程。")
    guidance = writer_profile.prompt_guidance()
    assert "用户在此前成稿中删除过这些表达" in guidance
    assert "赋能" in guidance and "闭环" in guidance
    assert "累计写作偏好" in guidance
    assert "用户倾向删除无必要的抽象词或防御性限定。" in guidance


def test_prompt_guidance_caps_at_top_limit():
    from app.core.constants import WRITER_PROFILE_TOP_LIMIT
    from app.repositories import correction_memory_repository

    # 直灌 10 条互不相同的删除词（次数同为 1，按词序稳定排序），只取前 8
    for i in range(10):
        correction_memory_repository.save_correction(f"原文{i}", f"编辑{i}", "results", [f"词{i}"], [])
    guidance = writer_profile.prompt_guidance()
    for i in range(WRITER_PROFILE_TOP_LIMIT):
        assert f"词{i}" in guidance
    assert "词8" not in guidance and "词9" not in guidance
