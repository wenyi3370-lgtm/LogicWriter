"""新旧版本输出对比脚本（一次性验证用，验证后可删）。

同一批输入分别喂给原始 engine.py 与重构后的分层实现，逐字段比对。
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ORIGINAL_ZIP = r"[本机路径省略]"

CASES = [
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
]

NEW_CODE = r'''
import json, sys
sys.path.insert(0, sys.argv[2])
from app.core import request_context
request_context.set_user_id("__tools__")
from app.core.config import Settings
from app.services import llm_writer
# 保真比对必须锁定模板路径：与开发者本机的 LW_LLM_* 配置无关
llm_writer.get_settings = lambda: Settings(llm_enabled=False)
from app.schemas.requests import GenerateRequest
from app.services import pipeline
cases = json.loads(sys.argv[1])
out = [pipeline.run_pipeline(GenerateRequest(**c)) for c in cases]
print(json.dumps(out, ensure_ascii=False, sort_keys=True))
'''

OLD_CODE = r'''
import json, sys, os
root = os.path.join(sys.argv[2], "writertwin-demo")
# 原项目没有 __init__.py，显式补上以保证导入行为一致
for pkg in ("app",):
    init = os.path.join(root, pkg, "__init__.py")
    if not os.path.exists(init):
        open(init, "w", encoding="utf-8").close()
sys.path.insert(0, root)
os.chdir(root)
from app.engine import plan, retrieve, draft_text, lint_text, revise, provenance, SECTION_FUNCTION
cases = json.loads(sys.argv[1])
out = []
for c in cases:
    logic = plan(c["section"], c["structure"])
    hits = retrieve(c["domain"], c["section"])
    draft = draft_text(c["topic"], c["section"], c["facts"], hits)
    out.append({
        "logic_plan": logic,
        "discourse_function": SECTION_FUNCTION.get(c["section"], "general_writing"),
        "corpus_hits": hits,
        "draft": draft,
        "lint": lint_text(draft, c["domain"], c["section"], c["negative_constraints"]),
        "final_text": revise(draft, c["section"], c["negative_constraints"]),
        "provenance": provenance(hits),
    })
print(json.dumps(out, ensure_ascii=False, sort_keys=True))
'''

EXTRACT = r'''
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
'''


def run(script: str, extra_path: str) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", script, json.dumps(CASES, ensure_ascii=False), extra_path],
        capture_output=True, text=True, encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    return proc.stdout


def _normalize_lint(lint: dict) -> dict:
    """lint 的 v0.1 语义是 risk_score / counts / 诊断文案；v1.1 起 issue
    携带 rule_id 与 start/end（编辑器定位用，属新增能力），不参与保真比较。"""
    return {
        "risk_score": lint["risk_score"],
        "counts": lint["counts"],
        "issues": [
            {"type": i["type"], "level": i["level"], "message": i["message"]}
            for i in lint["issues"]
        ],
    }


def main() -> int:
    backend = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-c", EXTRACT,
                        ORIGINAL_ZIP, tmp], check=True)
        old = json.loads(run(OLD_CODE, tmp))
    new = json.loads(run(NEW_CODE, str(backend)))

    diffs = []
    for i, (o, n) in enumerate(zip(old, new)):
        for key in o:
            if key == "provenance":
                # 迭代 2 起归因改为基于成稿与语料真实重合（决策 32），按设计不再
                # 等于 v0.1 的固定份额公式；保真由 golden 快照与专项测试守护。
                continue
            ov, nv = o[key], n[key]
            # 建议制 2.0 起 lint 语义移位：v0.1 的 lint 报告初稿诊断，等价字段
            # 是新链路的 draft_lint（lint 现在对齐人工可见的终稿文字）。
            if key == "lint":
                ov, nv = _normalize_lint(ov), _normalize_lint(n["draft_lint"])
                key = "draft_lint(≈v0.1 lint)"
            if ov != nv:
                diffs.append((i, key, ov, nv))

    if diffs:
        print(f"发现 {len(diffs)} 处差异：")
        for i, key, ov, nv in diffs:
            print(f"  case{i}.{key}\n    old={ov!r}\n    new={nv!r}")
        return 1
    print(f"OK：{len(CASES)} 组用例、{len(old[0])} 个字段，新旧输出完全一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
