"""规则注册表：全部写作规则的统一元数据与每用户启停。

设计（docs/WRITING_RULES.md）：
- 每条规则带 category（fact / user / logic / style / format / prompt_fact /
  prompt_logic / prompt_preference）、scope（适用范围说明）、priority（冲突时
  数值小者胜）、suggestion_only（风格类只建议、不自动修改）与 version；
- 事实与引用类（fact）和用户显式要求（user）**不可停用**——API 拒绝、
  应用侧再兜底一次；文体包/skill 的 ignore 名单同样压不住这两类；
- 每用户停用清单存 workspace_records（settings 集合，键 `<user_id>:rules`），
  与隐私设置同款归属方式。
"""

from app.core import request_context
from app.repositories import workspace_repository as store

REGISTRY_VERSION = "2026-10.4"

_SETTINGS_COLLECTION = "settings"
_RULES_SUFFIX = ":rules"

# —— 内置 lint 规则族（prefix 匹配 issue.rule_id）——
# priority：0 事实与引用 > 1 用户显式要求 > 2 章节逻辑 > 3 skill 证据边界
# > 4 表达与格式偏好。
BUILTIN_RULES = [
    {
        "id": "fabrication", "prefix": "fabrication:", "category": "fact",
        "priority": 0, "locked": True, "suggestion_only": False,
        "layer": "check", "scope": "所有文体、所有章节；仅约束数值与拉丁实体",
        "description": "事实核对：输出中的数值与拉丁实体必须来自用户提供的 facts 或主题；单位与变化方向不一致时提示人工核对（不自动改稿）。",
        "version": "1.1.0",
    },
    {
        "id": "negative", "prefix": "negative:", "category": "user",
        "priority": 1, "locked": True, "suggestion_only": True,
        "layer": "check", "scope": "用户在请求中给出的禁用表达",
        "description": "用户禁用词：命中即报 error。自建议制起不再自动删除，改为给出改写建议，避免破坏语法。",
        "version": "2.0.0",
    },
    {
        "id": "logic", "prefix": "logic:", "category": "logic",
        "priority": 2, "locked": False, "suggestion_only": True,
        "layer": "check", "scope": "各文体的章节（pack 的 forbidden_patterns 与内置章节规则）",
        "description": "章节逻辑：结果章不提前解释机制、方法章不报结果、综述按机制分类等任务边界要求。",
        "version": "1.0.0",
    },
    {
        "id": "punctuation", "prefix": "punctuation:", "category": "style",
        "priority": 4, "locked": False, "suggestion_only": False,
        "layer": "lint", "scope": "所有文体；破折号与分号一律禁止（无 allow 放行）",
        "description": "标点纪律：所有文体默认禁止破折号与分号（政策报告与数字治理模式不再放行）；引号仅用于真实引用；数学减号与必要标识符不受影响；机器可安全替换的由修订器统一处理。",
        "version": "2.0.0",
    },
    {
        "id": "format", "prefix": "format:", "category": "format",
        "priority": 4, "locked": False, "suggestion_only": False,
        "layer": "lint", "scope": "所有文体",
        "description": "格式清理：去除 Markdown 记号残留，正文输出规范纯文本。",
        "version": "1.0.0",
    },
    {
        "id": "sentence", "prefix": "sentence:", "category": "style",
        "priority": 4, "locked": False, "suggestion_only": True,
        "layer": "lint", "scope": "所有领域；skill 可放行个别表达（preserve_expressions）",
        "description": "AI 句式：不是…而是、不仅…更、值得注意的是等模板化表达。只建议改写，不自动删除。",
        "version": "2.0.0",
    },
    {
        "id": "neologism", "prefix": "neologism:", "category": "style",
        "priority": 4, "locked": False, "suggestion_only": True,
        "layer": "lint", "scope": "按领域词表（public_management / general_academic），pack 可替换词表",
        "description": "高风险抽象词：口径、冻结、闭环、赋能等。建议核对真实语料后替换，不自动删除。",
        "version": "2.0.0",
    },
    {
        "id": "defensive", "prefix": "defensive:", "category": "style",
        "priority": 4, "locked": False, "suggestion_only": True,
        "layer": "lint", "scope": "除 limitations 章外；skill 模式整体放行（保留研究边界）",
        "description": "无必要防御性限定。建议改写为直接陈述；局限性章节与研究边界表述不适用本条。",
        "version": "2.0.0",
    },
    # —— 第一部分改造：知识库原句式与词语（共同强制要求，不可停用）——
    {
        "id": "kb_source", "prefix": "kb_source:", "category": "fact",
        "priority": 1, "locked": True, "suggestion_only": False,
        "layer": "check", "scope": "启用细分类知识库的生成与修改任务",
        "description": "知识库原句式与词语：正文与标题必须采用已确认模板填槽与已确认词条，逐句标注来源；未匹配句不得作为通过交付，空库或缺模板时停止生成，不转入自由写作。",
        "version": "1.0.0",
    },
]

# —— 数字治理 skill 检查规则（digital_governance.check 产出）——
SKILL_RULES = [
    {"id": "skill:digital_governance:gap", "prefix": "skill:digital_governance:gap:",
     "category": "fact", "priority": 3, "locked": True, "suggestion_only": False,
     "version": "1.0.0", "scope": "选择数字治理 skill 的文稿",
     "description": "缺口断言边界：按本稿检索记录等级限制研究缺口/首次/填补空白类表述。"},
    {"id": "skill:digital_governance:causal", "prefix": "skill:digital_governance:causal:",
     "category": "fact", "priority": 3, "locked": True, "suggestion_only": False,
     "version": "1.0.0", "scope": "选择数字治理 skill 的文稿",
     "description": "因果边界：非实验材料不得写成已识别的因果影响。"},
    {"id": "skill:digital_governance:citation", "prefix": "skill:digital_governance:citation:",
     "category": "fact", "priority": 3, "locked": True, "suggestion_only": False,
     "version": "1.0.0", "scope": "选择数字治理 skill 的文稿",
     "description": "引用边界：作者年份必须在本稿选定的题录池内，不补写文献。"},
    {"id": "skill:digital_governance:style", "prefix": "skill:digital_governance:style:",
     "category": "style", "priority": 3, "locked": False, "suggestion_only": True,
     "version": "1.0.0", "scope": "选择数字治理 skill 的文稿",
     "description": "skill 标注的无依据修辞（值得玩味的是等）：建议改用有语料出处的表达。"},
    {"id": "skill:digital_governance:process_note", "prefix": "skill:digital_governance:process_note:",
     "category": "style", "priority": 3, "locked": False, "suggestion_only": True,
     "version": "1.0.0", "scope": "选择数字治理 skill 的文稿",
     "description": "检索过程免责声明与机械导航句不进正文；保留非因果等实质性边界。"},
    {"id": "skill:digital_governance:semicolon", "prefix": "skill:digital_governance:semicolon:",
     "category": "style", "priority": 3, "locked": False, "suggestion_only": True,
     "version": "1.0.0", "scope": "选择数字治理 skill 的文稿",
     "description": "分号需要结构化列举或明确共享句式；skill 模式下作为人工核对提示。"},
]

# —— 提示词层规则（无 lint issue，登记以供审计与启停）——
PROMPT_RULES = [
    {"id": "prompt:facts_only", "version": "1.0.0", "category": "prompt_fact", "priority": 0, "locked": True,
     "suggestion_only": False, "scope": "所有 LLM 写作与修复提示词",
     "description": "系统提示：只允许使用用户事实中的数值与实体；材料未提供的研究步骤、政策、变量、文献与结论一律不补写。"},
    {"id": "prompt:section_tasks", "version": "1.0.0", "category": "prompt_logic", "priority": 2, "locked": False,
     "suggestion_only": False, "scope": "按文体 pack 的章节目的与写作要求",
     "description": "章节任务进提示词：本章目的、写作要求、逻辑任务、禁用模式说明。"},
    {"id": "prompt:skill_rules", "version": "1.0.0", "category": "prompt_fact", "priority": 3, "locked": True,
     "suggestion_only": False, "scope": "选择数字治理 skill 时",
     "description": "skill 规则进提示词：题录纪律、断言等级、概念界定、证据边界；写作方法与范例不当事实用。"},
    {"id": "prompt:user_preferences", "version": "1.0.0", "category": "prompt_preference", "priority": 5, "locked": False,
     "suggestion_only": True, "scope": "有纠错历史或自定义偏好的用户",
     "description": "用户偏好进提示词：历史删除过的表达与自定义避免/要求；优先级低于事实与逻辑任务，仅作参考。"},
    # —— 第一部分改造：分层规则进提示词（版本随 official_catalog 记录，任务可追溯）——
    {"id": "prompt:policy", "version": "0.1.0-draft", "category": "prompt_fact", "priority": 0, "locked": True,
     "suggestion_only": False, "scope": "所有写作任务",
     "description": "系统事实与引用要求：不得编造人物、机构、时间、数字、引语与核验状态；事实核验要求不能关闭。"},
    {"id": "prompt:knowledge_expression", "version": "0.3.0-draft", "category": "prompt_fact", "priority": 0, "locked": True,
     "suggestion_only": False, "scope": "所有文体、细分类及生成和修改任务",
     "description": "知识库表达约束：不准 AI 造词造句，正文与标题必须采用已确认原句式与词语并逐句标注来源；用户通过确认入库扩充表达。"},
    {"id": "prompt:common_expression", "version": "0.4.0-draft", "category": "prompt_preference", "priority": 4, "locked": False,
     "suggestion_only": True, "scope": "三类文体与九个细分类共用；用户可编辑自己的副本",
     "description": "通用表达规则：主动降低防御性表述、标点默认禁破折号分号、引语保真、最小修改；不能覆盖事实策略或知识库表达约束。"},
    {"id": "prompt:title_policy", "version": "0.3.0-draft", "category": "prompt_logic", "priority": 2, "locked": True,
     "suggestion_only": False, "scope": "所有文体标题（论文/媒体/机构稿分别对应库内模板）",
     "description": "标题模板规则：标题必须采用当前知识库已确认的对应标题原句式，槽位填入事实支持内容，附来源。"},
    {"id": "prompt:structure_policy", "version": "0.3.0-draft", "category": "prompt_logic", "priority": 2, "locked": True,
     "suggestion_only": False, "scope": "论文层级任务（媒体与机构稿不强制）",
     "description": "章节与过渡段：章与首个二级标题之间约300字过渡段，存在三级子标题时同样处理；四级编号用（1）（2）（3）。"},
    {"id": "prompt:word_format", "version": "0.3.0-draft", "category": "format", "priority": 2, "locked": True,
     "suggestion_only": False, "scope": "所有 Word 交付",
     "description": "Word 强制排版：黑体二号一级标题、仿宋二三级、宋体小四正文等七类样式，固定行距，图表按章编号并交叉引用。"},
    {"id": "prompt:mathtype", "version": "2026-10-25-word-native-v1", "category": "format", "priority": 2, "locked": True,
     "suggestion_only": False, "scope": "所有含公式的 Word 交付",
     "description": "用户确认改用 Word 原生可编辑公式 OMML，不依赖 MathType 授权。来源缺失、变量未核对或转换未完成时仍阻断合规终稿。"},
    {"id": "prompt:abstract", "version": "0.4.0-draft", "category": "prompt_logic", "priority": 2, "locked": True,
     "suggestion_only": False, "scope": "学术论文摘要",
     "description": "摘要五项：研究背景、研究对象、研究方法、主要结论、贡献；缺项列缺口不补造，不自动追加防御性结尾。"},
]

_RULES = BUILTIN_RULES + SKILL_RULES + PROMPT_RULES


class RuleError(ValueError):
    pass


def all_rules() -> list[dict]:
    return [dict(rule) for rule in _RULES]


def registry_version() -> str:
    return REGISTRY_VERSION


def find(rule_id: str) -> dict | None:
    for rule in _RULES:
        if rule["id"] == rule_id:
            return dict(rule)
    return None


def _settings_record_id() -> str:
    return f"{request_context.require_user_id()}{_RULES_SUFFIX}"


def disabled_rule_ids() -> frozenset[str]:
    """当前用户的停用清单（规则 id 集合）。"""
    record = store.get(_SETTINGS_COLLECTION, _settings_record_id())
    if not record:
        return frozenset()
    return frozenset(record["payload"].get("disabled", []))


def set_enabled(rule_id: str, enabled: bool) -> dict:
    """启停一条规则；事实/用户/提示词事实类拒绝停用。"""
    rule = find(rule_id)
    if not rule:
        raise RuleError("规则不存在，请刷新后重试。")
    if not enabled and rule.get("locked"):
        raise RuleError("该规则属于事实与引用或用户显式要求，不能停用。")
    record_id = _settings_record_id()
    record = store.get(_SETTINGS_COLLECTION, record_id)
    disabled = set(record["payload"].get("disabled", [])) if record else set()
    if enabled:
        disabled.discard(rule_id)
    else:
        disabled.add(rule_id)
    payload = {"disabled": sorted(disabled), "registry_version": REGISTRY_VERSION}
    saved = store.put(_SETTINGS_COLLECTION, record_id, payload)
    return {"rule_id": rule_id, "enabled": enabled, "disabled": sorted(saved["payload"]["disabled"])}


def suppressor(disabled: frozenset[str] | set[str] | None = None,
               language_rules: dict | None = None):
    """返回 should_suppress(rule_id) 判定函数。

    合并「用户停用清单」与「pack/skill 的 ignore_rule_ids」，但对事实、
    用户显式要求与 skill 证据边界类规则一律放行——优先级阶梯中它们
    高于任何表达偏好，不允许被偏好类开关压掉。
    """
    entries = [rule for rule in _RULES if not rule.get("locked")]
    protected = [rule for rule in _RULES if rule.get("locked")]
    user_disabled = disabled if disabled is not None else disabled_rule_ids()

    def _matches(rule: dict, rule_id: str) -> bool:
        if rule["id"] == rule_id:
            return True
        prefix = rule.get("prefix")
        return bool(prefix) and rule_id.startswith(prefix)

    def should_suppress(rule_id: str) -> bool:
        for rule in protected:
            if _matches(rule, rule_id):
                return False
        for rule in entries:
            if _matches(rule, rule_id) and rule["id"] in user_disabled:
                return True
        for ignored in (language_rules or {}).get("ignore_rule_ids", []):
            if rule_id == ignored or rule_id.startswith(ignored + ":") or ignored.endswith(":*") and rule_id.startswith(ignored[:-1]):
                return True
        return False

    return should_suppress
