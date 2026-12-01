"""词级 diff（迭代 3 反馈闭环）：text_diff 服务与 /api/v1/diff 契约。"""

from fastapi.testclient import TestClient

from app.main import app
from app.services.text_diff import word_diff

client = TestClient(app)


def _changed_originals(result):
    return [s["original"] for s in result["segments"] if s["op"] != "insert"]


def _changed_edited(result):
    return [s["edited"] for s in result["segments"] if s["op"] != "delete"]


def test_identical_texts_single_equal_segment():
    result = word_diff("研究方法与数据来源一致。", "研究方法与数据来源一致。")
    assert len(result["segments"]) == 1
    assert result["segments"][0]["op"] == "equal"
    assert result["summary"] == {
        "insert_ops": 0,
        "delete_ops": 0,
        "replace_ops": 0,
        "chars_added": 0,
        "chars_removed": 0,
    }


def test_latin_diff_is_word_level():
    # 词级：model→models 必须整词替换，不得拆成字符级碎片
    result = word_diff("the model", "the models")
    changes = [s for s in result["segments"] if s["op"] != "equal"]
    assert len(changes) == 1
    assert changes[0]["op"] == "replace"
    assert changes[0]["original"] == "model"
    assert changes[0]["edited"] == "models"
    assert result["summary"]["replace_ops"] == 1


def test_chinese_diff_is_char_level_with_replace_segment():
    result = word_diff("研究方法与数据", "研究设计与数据集")
    ops = [s["op"] for s in result["segments"]]
    assert ops == ["equal", "replace", "equal", "insert"]
    replace_seg = result["segments"][1]
    assert replace_seg["original"] == "方法"
    assert replace_seg["edited"] == "设计"
    assert result["summary"] == {
        "insert_ops": 1,
        "delete_ops": 0,
        "replace_ops": 1,
        "chars_added": 3,
        "chars_removed": 2,
    }


def test_segments_roundtrip_both_sides_with_offsets():
    original = "本次调研覆盖了 3,264 家企业，回收率为 0.87。"
    edited = "本次调研累计覆盖 3,264 家企业，有效回收率为 0.872。"
    result = word_diff(original, edited)
    assert "".join(_changed_originals(result)) == original
    assert "".join(_changed_edited(result)) == edited
    for seg in result["segments"]:
        if seg["op"] != "insert":
            assert original[seg["original_start"] : seg["original_end"]] == seg["original"]
        else:
            assert seg["original_start"] == seg["original_end"]
        if seg["op"] != "delete":
            assert edited[seg["edited_start"] : seg["edited_end"]] == seg["edited"]
        else:
            assert seg["edited_start"] == seg["edited_end"]


def test_delete_all_single_segment():
    result = word_diff("全文内容将被清空。", "")
    changes = [s for s in result["segments"] if s["op"] != "equal"]
    assert len(changes) == 1
    assert changes[0]["op"] == "delete"
    assert changes[0]["original"] == "全文内容将被清空。"
    assert result["summary"]["chars_removed"] == len("全文内容将被清空。")
    assert result["summary"]["chars_added"] == 0


def test_api_diff_endpoint_contract():
    resp = client.post(
        "/api/v1/diff",
        json={"original": "治理效能持续提升。", "edited": "治理效能显著提升。"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert set(data.keys()) == {"segments", "summary"}
    for seg in data["segments"]:
        assert set(seg.keys()) == {
            "op", "original", "edited",
            "original_start", "original_end", "edited_start", "edited_end",
        }
    assert set(data["summary"].keys()) == {
        "insert_ops", "delete_ops", "replace_ops", "chars_added", "chars_removed",
    }


def test_api_diff_allows_empty_edited():
    resp = client.post("/api/v1/diff", json={"original": "全文保留。", "edited": ""})
    assert resp.status_code == 200
    assert resp.json()["summary"]["delete_ops"] >= 1


def test_api_diff_rejects_empty_original():
    resp = client.post("/api/v1/diff", json={"original": "", "edited": "任意"})
    assert resp.status_code == 422


def test_api_diff_rejects_oversized_original():
    resp = client.post("/api/v1/diff", json={"original": "字" * 50_001, "edited": "x"})
    assert resp.status_code == 422
