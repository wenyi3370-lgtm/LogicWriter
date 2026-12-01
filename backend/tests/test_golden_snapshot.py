"""golden 快照回归：锁定链路确定性输出，替代对本机 v0.1 zip 的依赖。

快照文件 tests/golden/pipeline_snapshot.json 由 tools/update_golden.py 生成。
行为变化导致失败时：确认变化是预期的 → 运行再生成脚本 → 在提交说明里写明原因。
"""

import json
from pathlib import Path

import pytest

from tools.golden_cases import build_outputs

GOLDEN_FILE = Path(__file__).resolve().parent / "golden" / "pipeline_snapshot.json"


@pytest.fixture
def current_outputs() -> dict:
    return build_outputs()


def test_golden_snapshot_exists():
    assert GOLDEN_FILE.exists(), "快照缺失：运行 python tools/update_golden.py 生成"


def test_pipeline_matches_golden(current_outputs):
    golden = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))
    assert current_outputs["pipeline"] == golden["pipeline"], (
        "链路输出与 golden 快照不一致。若变化是预期行为："
        "运行 python tools/update_golden.py 再生成，并在提交说明中写明原因。"
    )


def test_rewrite_matches_golden(current_outputs):
    golden = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))
    assert current_outputs["rewrite"] == golden["rewrite"], (
        "Rewrite 输出与 golden 快照不一致。若变化是预期行为："
        "运行 python tools/update_golden.py 再生成，并在提交说明中写明原因。"
    )


def test_golden_covers_both_genres_with_llm_off(current_outputs):
    sources = {o["draft_source"] for o in current_outputs["pipeline"]}
    assert sources == {"blocked"}, "快照必须在 LLM 关闭状态生成"

    from tools.golden_cases import PIPELINE_CASES

    doc_types = {c.get("document_type", "academic_paper") for c in PIPELINE_CASES}
    assert doc_types == {"academic_paper", "policy_report"}, "快照用例应覆盖两种已开放文体"
