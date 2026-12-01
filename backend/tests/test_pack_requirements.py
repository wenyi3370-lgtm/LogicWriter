"""Genre Pack 章节写作要求（label / purpose / writing_prompt）完整性。

「扩展新文体 = 加 pack 文件」的约定依赖这些字段驱动提示词与前端章节
下拉（HANDOFF 第 5 节），新 pack 缺字段应当在测试期暴露。
"""

import pytest

from app.services import genre_pack

OPEN_GENRES = ["academic_paper", "policy_report"]


@pytest.mark.parametrize("genre", OPEN_GENRES)
def test_every_section_has_writing_requirements(genre):
    pack = genre_pack.load_pack(genre)
    for sid, meta in pack["sections"].items():
        assert meta.get("label"), f"{genre}.{sid} 缺少 label"
        assert meta.get("purpose"), f"{genre}.{sid} 缺少 purpose"
        assert meta.get("writing_prompt"), f"{genre}.{sid} 缺少 writing_prompt"
        assert sid in pack["structure"], f"{genre}.{sid} 不在 structure 中"


@pytest.mark.parametrize("genre", OPEN_GENRES)
def test_structure_and_sections_aligned(genre):
    pack = genre_pack.load_pack(genre)
    assert set(pack["structure"]) == set(pack["sections"].keys())
