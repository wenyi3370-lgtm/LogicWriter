"""服务层 — 文本修订：产出最终文本（建议制，非破坏性）。

自写作规则建议制改版（docs/WRITING_RULES.md 变更记录 2.0.0）起，修订器
只做**语法安全**的机械处理：词换词替换、标点规范化、Markdown 清理、
段落结构保留。不再自动删除任何词语或整句——用户禁用词、防御性限定、
「这并不意味着」整句都只由 Linter/重写器提出建议，由人工决定。

`negatives` 参数保留（调用方契约不变），但语义改为"检查口径"而非
"删除口径"：禁用词命中一律走检查报告，不在这里改稿。
"""

import re
from typing import Any, Dict, List, Optional

from app.core.constants import REPLACEMENTS

_BOLD_PATTERN = re.compile(r"\*\*([^*]+)\*\*")
_HEADING_PATTERN = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_DUP_COMMA = re.compile(r"，{2,}")
_DUP_PERIOD = re.compile(r"。{2,}")

# 中文（含 CJK 标点与全角符号）字符区间。中文内部不留空白；
# 拉丁字母/数字之间的空白折叠为单个空格，避免「GDPgrew5.2percent」这类粘连。
_CJK_CLASS = (
    "\u4e00-\u9fff"  # CJK 统一表意文字
    "\u3400-\u4dbf"  # 扩展 A
    "\u3000-\u303f"  # CJK 符号和标点（。、《》等）
    "\uff00-\uffef"  # 全角符号（，！？；：等）
    "\u2014\u2026"   # 破折号、省略号
)


def _collapse_whitespace(text: str) -> str:
    text = re.sub(rf"(?<=[{_CJK_CLASS}])\s+", "", text)
    text = re.sub(rf"\s+(?=[{_CJK_CLASS}])", "", text)
    return re.sub(r"\s+", " ", text)


def _normalize_punctuation(text: str) -> str:
    """标点纪律（第一部分改造）：所有文体默认禁止破折号与分号——不再有
    allow_* 放行路径。数学减号与必要标识符不受影响：

    - 破折号只匹配全角双破折号「——」（减号 - / − 不会被误判）；
    - 分号替换前先把「拉丁字母/数字/下标上下文中的半角分号」保护起来
      （如 p<0.05; **、URL、ETL 标识符），这类分号属于必要标识符，留给
      检查报告人工判断，不机械替换（v0.4 通用表达规则 8）。
    """
    guards: list[tuple[str, str]] = []
    for index, match in enumerate(re.finditer(r"[\w&=#)%\]]\s*;\s*[\w&=#(%\[*]", text)):
        marker = f"\ue002{index}\ue003"
        guards.append((marker, match.group(0)))
        text = text.replace(match.group(0), marker)
    text = text.replace("——", "，")
    text = text.replace("；", "。").replace(";", "。")
    text = _DUP_COMMA.sub("，", text)
    text = _DUP_PERIOD.sub("。", text)
    for marker, original in guards:
        text = text.replace(marker, original)
    return _collapse_whitespace(text)


def _strip_markdown(text: str) -> str:
    text = _BOLD_PATTERN.sub(r"\1", text)
    return _HEADING_PATTERN.sub("", text)


def revise(
    text: str,
    section: str,
    negatives: List[str],
    language_rules: Optional[Dict[str, Any]] = None,
) -> str:
    """依次执行：替换表（词换词）→ 标点规范 → 去Markdown，按段处理保留结构。

    language_rules 来自 Genre Pack（v1.0）；第一部分改造起破折号与分号在
    所有文体一律规范化（allow_* 标志不再放行），必要标识符由上下文守卫保护。
    """
    out = text
    out, protected = protect_titles(out, language_rules)
    if not (language_rules or {}).get('preserve_source_terms'):
        for old, new in REPLACEMENTS.items():
            if new:
                out = out.replace(old, new)
    if (language_rules or {}).get('preserve_paragraphs'):
        out = '\n\n'.join(_normalize_punctuation(part)
                          for part in re.split(r'\n\s*\n', out))
    else:
        out = _normalize_punctuation(out)
    out = _strip_markdown(out)
    for marker, title in protected.items():
        out = out.replace(marker, title)
    return out.strip()


def protect_titles(text: str, language_rules: dict | None) -> tuple[str, dict]:
    """保护 pack 指定书名（如 skill 题录）不被标点/替换规则改写。"""
    protected = {}
    for index, title in enumerate((language_rules or {}).get('protected_titles', [])):
        marker = f'\ue000{index}\ue001'
        quoted = '《' + title + '》'
        if quoted in text:
            text = text.replace(quoted, marker)
            protected[marker] = quoted
    return text, protected
