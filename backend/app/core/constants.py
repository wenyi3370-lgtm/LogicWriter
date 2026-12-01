"""写作规则常量：章节逻辑、话语功能、禁用模式、替换表。

这些是「产品规则」而非代码逻辑，集中放在一处便于校对与扩展。
"""

from typing import Dict, List

# 每个章节应该完成的逻辑任务
SECTION_LOGIC: Dict[str, List[str]] = {
    "results": [
        "只报告已经得到的结果",
        "优先给出具体数值或差异",
        "必要时进行组间比较",
        "不主动扩展到局限性或外部效度",
    ],
    "literature_review": [
        "先确定分类维度",
        "按解释机制而非简单国内外分类",
        "每一类先概括再举代表性研究",
        "最后明确已有研究不足与本文切入点",
    ],
    "method": [
        "说明研究对象或数据",
        "定义变量或核心概念",
        "说明方法与步骤",
        "只解释必要的参数与约束",
    ],
    "discussion": [
        "先回到核心发现",
        "解释可能机制",
        "与已有研究进行联系",
        "区分证据支持的解释与推测",
    ],
    "limitations": [
        "只讨论真实存在的限制",
        "说明限制影响到哪一类结论",
        "避免泛泛而谈",
        "给出可执行的后续改进方向",
    ],
    "research_question": [
        "从已有现象或文献缺口出发",
        "把问题落到可回答的关系上",
        "避免宏大叙事",
        "使用清晰、可操作的问题表述",
    ],
}

DEFAULT_SECTION = "results"

# 章节 -> 话语功能
SECTION_FUNCTION: Dict[str, str] = {
    "results": "result_reporting",
    "literature_review": "evidence_synthesis",
    "method": "procedure_definition",
    "discussion": "mechanism_interpretation",
    "limitations": "boundary_statement",
    "research_question": "problem_definition",
}

DEFAULT_DISCOURSE_FUNCTION = "general_writing"

# AI 高频句式：(rule_id, 正则, 说明)。rule_id 进入 issue.rule_id，供编辑器定位
AI_PATTERNS = [
    ("ai_contrast", r"不是.{0,20}而是", "避免'不是A，而是B'式对照句"),
    ("ai_progressive", r"不仅.{0,20}更", "避免'不仅…更…'式递进句"),
    ("ai_cliche_core", r"核心在于", "高频AI套话"),
    ("ai_cliche_noteworthy", r"值得注意的是", "高频AI套话"),
    ("ai_cliche_point_out", r"需要指出的是", "高频AI套话"),
    ("ai_abstraction_loop", r"形成.{0,8}闭环", "抽象化AI表达"),
    ("ai_abstraction_empower", r"赋能", "高频抽象词"),
    ("ai_abstraction_underlying", r"底层逻辑", "宏大抽象表达"),
]

# 领域内高风险抽象词
SUSPICIOUS_TERMS: Dict[str, List[str]] = {
    "public_management": ["口径", "冻结", "带宽", "穿透", "锚点", "闭环", "赋能", "抓手", "底层逻辑"],
    "general_academic": ["冻结", "带宽", "锚点", "闭环", "赋能"],
}
DEFAULT_DOMAIN = "public_management"

# 无必要防御性限定
DEFENSIVE_PATTERNS = [
    "在当前口径下",
    "在本文所设定的评价口径下",
    "这并不意味着",
    "尚不能说明",
    "需要谨慎解释",
    "不能据此得出",
    "在特定条件下",
    "在一定程度上",
]

# 违规表达 -> 替换写法。只保留「词换词」的机械替换（语法安全）；
# 纯删除类条目（值得注意的是、在当前口径下等）已于建议制改版移除——
# 它们现在只由 Linter 提出建议，不再自动删改（docs/WRITING_RULES.md 变更记录）。
REPLACEMENTS: Dict[str, str] = {
    "形成完整闭环": "形成完整流程",
    "治理闭环": "治理流程",
    "政策带宽": "政策空间",
    "冻结研究对象": "确定研究对象",
    "统一评价口径": "统一评价标准",
    "赋能": "支持",
    "底层逻辑": "运行方式",
}

# v0.3 Rewriter：替换表条目的诊断类别（历史契约；删除类条目已移除）。
REPLACEMENT_CATEGORY: Dict[str, str] = {}

# Linter 风险分权重
RISK_PER_ISSUE = 12
RISK_PER_EM_DASH = 8
RISK_PER_SEMICOLON = 6
RISK_CEILING = 100

# 语料来源优先级（正式版目标，当前 Demo 全部落在 demo_academic_corpus）
SOURCE_PRIORITY = [
    "user_corpus",
    "domain_papers",
    "same_genre_articles",
    "general_academic_corpus",
    "free_generation",
]

# ---------------- v0.2（Review + User Corpus）新增 ----------------

# 文体两级选择的第一级。v1.0 开放学术论文与政策报告，其余为占位（补充规划第十章第 1 条）
DOCUMENT_TYPES: Dict[str, Dict[str, str]] = {
    "academic_paper": {"label": "学术论文", "status": "open"},
    "policy_report": {"label": "政策报告", "status": "open"},
    "media_article": {"label": "媒体文章", "status": "open"},
    "institution_publicity": {"label": "机构宣传稿", "status": "open"},
    "government_doc": {"label": "公文", "status": "coming_soon"},
    "social_media": {"label": "社交媒体", "status": "coming_soon"},
}
DEFAULT_DOCUMENT_TYPE = "academic_paper"

# Review 结果的六类展示（补充规划第十章第 4 条）+ 迭代 2 的事实核对类。
# issue type -> 展示类别；negative_constraint 归入词汇类，但保留「用户负面条件」字样
REVIEW_CATEGORIES: Dict[str, str] = {
    "punctuation": "punctuation",
    "format": "format",
    "neologism": "vocabulary",
    "negative_constraint": "vocabulary",
    "sentence": "sentence_pattern",
    "defensive": "defensiveness",
    "logic": "logic",
    "fabrication": "fabrication",
}
REVIEW_CATEGORY_LABELS: Dict[str, str] = {
    "punctuation": "Punctuation 标点",
    "format": "Format 格式",
    "vocabulary": "Vocabulary 词汇",
    "sentence_pattern": "Sentence Pattern 句式",
    "defensiveness": "Defensiveness 防御性",
    "logic": "Logic 章节逻辑",
    "fabrication": "Fabrication 事实核对",
}

# Section Pack 的「限制行为」落到可正则检测的规则（补充规划第四章表格）。
# (正则, 违规说明)
SECTION_LOGIC_RULES: Dict[str, List[tuple]] = {
    "results": [
        (r"局限|未来研究|后续研究", "结果部分不应主动扩展到局限性，放到 limitations 章节"),
        (r"可能由于|机制在于|背后的原因|深层原因", "结果部分应限制机制解释，机制讨论属于 discussion 章节"),
    ],
    "method": [
        (r"结果显示|结果表明确实|显著为正|显著为负|提高\d|下降\d", "方法部分不应提前报告结果"),
    ],
    "literature_review": [
        (r"国内外", "文献综述避免简单的国内外分类，应按解释机制组织"),
    ],
    "discussion": [
        (r"本研究仍存在以下局限", "讨论部分不应转做局限性陈述，放到 limitations 章节"),
    ],
    "research_question": [
        (r"意义深远|重大意义|历史性", "研究问题避免宏大叙事，落到可回答的关系上"),
    ],
}

# Artifact Request 触发规则（补充规划第十章第 5 条：v0.2 只展示请求，不自动生成）。
# 结果类章节的事实含数值 -> 建议数据图；事实条数 >= 2 -> 建议表格
ARTIFACT_FIGURE_SECTIONS = {"results", "discussion"}
ARTIFACT_TABLE_MIN_FACTS = 2

# 用户语料切分参数
USER_SEGMENT_MIN_CHARS = 8
USER_SEGMENT_MAX_CHARS = 120

# 用户语料检索加权：基础分保证相关用户表达压过普通内置语料，每命中一个关键词再加权
USER_BASE_SCORE = 12.0
USER_KEYWORD_SCORE = 3.0

# ---------------- v1.0（Artifact 挂载 / Writer Profile）新增 ----------------

# Writer Profile：用户累计删除过的词再出现在候选表达中，按 删除次数 × 权重 降权
WRITER_PROFILE_PENALTY_PER_HIT = 5.0
# Profile 摘要最多展示的条目数
WRITER_PROFILE_TOP_LIMIT = 8
