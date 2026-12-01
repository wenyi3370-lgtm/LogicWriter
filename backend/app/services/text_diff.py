"""词级 diff：生成稿与用户修改之间的逐段对比（迭代 3 反馈闭环）。

分词为「空白串 / 拉丁词 / 单字符（含 CJK 与全角标点）」三类 token，三个分支
合起来覆盖任意字符，因此 ''.join(tokens) == 原文恒成立；拉丁按词、中文按字，
difflib.SequenceMatcher 对 token 序列比对。get_opcodes 的 replace 标签本身就是
「删除+新增」的合并形态，与前端 Rewrite 清单的 from/to 对齐；相邻的 delete 与
insert 之间必有 equal 段（difflib 按最长匹配块递归划分），无需再合并。纯函数。
"""

import re
from difflib import SequenceMatcher
from typing import Any, Dict, List

_TOKEN_RE = re.compile(r"\s+|[A-Za-z0-9]+|.", re.DOTALL)


def _tokenize(text: str) -> List[str]:
    return _TOKEN_RE.findall(text)


def _token_starts(tokens: List[str]) -> List[int]:
    """每个 token 起始字符偏移（累进长度，供段级偏移换算）。"""
    starts: List[int] = []
    pos = 0
    for token in tokens:
        starts.append(pos)
        pos += len(token)
    return starts


def _span(text: str, starts: List[int], tokens: List[str], i1: int, i2: int) -> str:
    """token 区间 [i1, i2) 对应的原文切片；空区间返回空串。"""
    if i1 >= i2:
        return ""
    end = starts[i2 - 1] + len(tokens[i2 - 1])
    return text[starts[i1] : end]


def _boundary(starts: List[int], tokens: List[str], text_len: int, index: int) -> int:
    """插入/删除边界处的字符偏移：index 在范围内取 token 起点，越界取文本末尾。"""
    return starts[index] if index < len(tokens) else text_len


def word_diff(original: str, edited: str) -> Dict[str, Any]:
    """返回 {segments, summary}。

    segments 每段含 op（equal/insert/delete/replace）、双方文本与双方起止
    字符偏移——偏移供编辑器项做位置锚定，不只服务于本次渲染。
    summary 汇总修改处数与增删字符数（不含 equal 段）。
    """
    a = _tokenize(original)
    b = _tokenize(edited)
    a_starts = _token_starts(a)
    b_starts = _token_starts(b)

    segments: List[Dict[str, Any]] = []
    summary = {
        "insert_ops": 0,
        "delete_ops": 0,
        "replace_ops": 0,
        "chars_added": 0,
        "chars_removed": 0,
    }

    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        orig_text = _span(original, a_starts, a, i1, i2)
        edited_text = _span(edited, b_starts, b, j1, j2)
        segments.append(
            {
                "op": tag,
                "original": orig_text,
                "edited": edited_text,
                "original_start": _boundary(a_starts, a, len(original), i1),
                "original_end": _boundary(a_starts, a, len(original), i2),
                "edited_start": _boundary(b_starts, b, len(edited), j1),
                "edited_end": _boundary(b_starts, b, len(edited), j2),
            }
        )
        if tag == "insert":
            summary["insert_ops"] += 1
            summary["chars_added"] += len(edited_text)
        elif tag == "delete":
            summary["delete_ops"] += 1
            summary["chars_removed"] += len(orig_text)
        elif tag == "replace":
            summary["replace_ops"] += 1
            summary["chars_added"] += len(edited_text)
            summary["chars_removed"] += len(orig_text)

    return {"segments": segments, "summary": summary}
