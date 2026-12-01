"""golden 快照的用例集与输出构建，供回归测试与再生成脚本共用。

快照锁定当前链路的确定性输出（LLM 关闭状态）：任何行为变化都会造成
快照 diff，必须显式再生成并审查。这是对 compare_with_original.py
（依赖本机 v0.1 zip）的替代性回归安全网。
"""

import json
from typing import Any, Dict, List

from app.schemas.requests import GenerateRequest, RewriteRequest
from app.services import pipeline, rewriter

# 与 tools/compare_with_original.py 相同的 6 组 v0.1 用例，另加跨文体与边界用例
PIPELINE_CASES: List[Dict[str, Any]] = [
    {"topic": "人工智能与博物馆数字传播", "section": "results", "domain": "public_management",
     "facts": "模型A的F1值为0.872，比基线模型提高4.6个百分点\n技术体验对持续参与意愿的影响显著为正",
     "structure": "", "negative_constraints": ["赋能", "闭环"]},
    {"topic": "数字治理", "section": "literature_review", "domain": "public_management",
     "facts": "已有研究关注技术赋能", "structure": "", "negative_constraints": []},
    {"topic": "数字治理", "section": "method", "domain": "general_academic",
     "facts": "样本为全国285个地级市", "structure": "先说明对象；再定义变量", "negative_constraints": []},
    {"topic": "数字治理", "section": "discussion", "domain": "general_academic",
     "facts": "结果显示效应显著为正", "structure": "", "negative_constraints": ["口径"]},
    {"topic": "数字治理", "section": "limitations", "domain": "public_management",
     "facts": "数据来源单一", "structure": "", "negative_constraints": []},
    {"topic": "数字治理", "section": "research_question", "domain": "public_management",
     "facts": "", "structure": "", "negative_constraints": []},
    # policy_report 全链路（分号合法、pack 章节任务）
    {"topic": "一网通办向基层延伸", "section": "implementation", "domain": "public_management",
     "facts": "3264条办件记录完成核验；材料齐全率提升到96%", "structure": "",
     "negative_constraints": [], "document_type": "policy_report"},
    {"topic": "一网通办向基层延伸", "section": "evaluation", "domain": "public_management",
     "facts": "满意率92%；未完成事项如实说明", "structure": "",
     "negative_constraints": ["赋能"], "document_type": "policy_report"},
    # 空事实 + 长自定义结构
    {"topic": "基层减负路径", "section": "results", "domain": "public_management",
     "facts": "", "structure": "一、先报告主结果\n二、再比较组间差异", "negative_constraints": []},
]

REWRITE_CASES: List[Dict[str, Any]] = [
    {"text": "在当前口径下，技术赋能形成治理闭环；值得注意的是，模型A的F1值为0.872。这并不意味着结论可以推广。",
     "section": "results", "domain": "public_management", "document_type": "academic_paper",
     "negative_constraints": ["赋能"], "goals": []},
    # 政策报告允许分号：Rewrite 不得改写分号（BE-04 回归）
    {"text": "执行情况已按月核对；未完成事项如实说明。取得显著成效。",
     "section": "implementation", "domain": "public_management", "document_type": "policy_report",
     "negative_constraints": [], "goals": []},
]


def build_outputs() -> Dict[str, Any]:
    """跑全部用例，返回可 JSON 化的完整输出（确定性字段全保留）。

    强制 LLM 关闭：快照必须与开发者本机的 LW_LLM_* 配置无关。
    """
    from app.core import request_context
    from app.core.config import Settings
    from app.services import llm_writer

    # 链路自多用户版起运行在用户上下文中：快照工具使用独立工具身份，
    # 不读写任何真实用户数据。
    request_context.set_user_id("__tools__")

    original = llm_writer.get_settings
    llm_writer.get_settings = lambda: Settings(llm_enabled=False)
    try:
        pipeline_outputs = []
        for case in PIPELINE_CASES:
            req = GenerateRequest(**case)
            from app.services.kb_expression import KBGapError
            try:
                out = pipeline.run_pipeline(req)
            except KBGapError as exc:
                out = {"draft_source": "blocked", "final_text": "", "error": str(exc)}
            pipeline_outputs.append({k: out[k] for k in sorted(out)})

        rewrite_outputs = []
        for case in REWRITE_CASES:
            req = RewriteRequest(**case)
            out = rewriter.run_rewrite(
                req.text, req.section, req.domain, req.negative_constraints, req.goals
            )
            rewrite_outputs.append({k: out[k] for k in sorted(out)})
    finally:
        llm_writer.get_settings = original

    return {"pipeline": pipeline_outputs, "rewrite": rewrite_outputs}


def dump_json(data: Dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
