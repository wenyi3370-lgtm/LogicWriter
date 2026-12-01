from fastapi.testclient import TestClient
import pytest

from app.core import request_context
from app.main import app
from app.services import auth_service, catalog_seed, genre_catalog, knowledge_base, research, social_sources


CAPTIONS = (
    "WEBVTT\n\n"
    "00:00:02.500 --> 00:00:06.700\n"
    "2024年采用访谈法分析公共服务。\n\n"
    "00:00:07.000 --> 00:00:09.000\n"
    "公共服务数据来自公开记录。"
).encode()


@pytest.mark.parametrize(("platform", "link", "item_id"), [
    ("xiaohongshu", "https://www.xiaohongshu.com/explore/1234567890abcdef12345678?xsec_token=omitted", "1234567890abcdef12345678"),
    ("youtube", "https://youtu.be/jNQXAC9IVRw?si=omitted", "jNQXAC9IVRw"),
    ("douyin", "https://www.douyin.com/video/1234567890123456789?from=omitted", "1234567890123456789"),
    ("reddit", "https://www.reddit.com/r/announcements/comments/3cbo4m/we_apologize/?share=omitted", "3cbo4m"),
    ("x", "https://twitter.com/example/status/1234567890?s=omitted", "1234567890"),
])
def test_platform_links_are_canonicalized(platform, link, item_id):
    source = social_sources.from_copy(platform, "post", link, "", "", "", "", "", "", "post.txt", b"example")
    assert source.external_id == item_id
    assert "omitted" not in source.url
    assert source.content_level == "post" and source.text == "example"
    with pytest.raises(ValueError, match="HTTPS"):
        social_sources.reference(platform, "https://unrelated.example/" + item_id)


def test_comment_parent_and_caption_type_are_explicit():
    source = social_sources.from_copy("reddit", "comment",
        "https://www.reddit.com/r/test/comments/post123/name/comment4/", "", "", "", "", "", "",
        "reply.txt", b"reply")
    assert source.external_id == "comment4"
    assert source.source_metadata["parent_external_id"] == "post123"
    with pytest.raises(ValueError, match="原帖编号"):
        social_sources.from_copy("x", "comment", "https://x.com/i/web/status/123",
                                "", "", "", "", "", "", "reply.txt", b"reply")
    with pytest.raises(ValueError, match="SRT"):
        social_sources.from_copy("youtube", "subtitle", "https://youtu.be/jNQXAC9IVRw",
                                "", "", "", "", "", "", "reply.txt", b"reply")
    with pytest.raises(ValueError, match="时间"):
        social_sources.from_copy("youtube", "subtitle", "https://youtu.be/jNQXAC9IVRw",
                                "", "", "", "", "", "", "broken.vtt", b"WEBVTT\n\ntext only")


def test_caption_api_preserves_original_time_scope_and_user_confirmation():
    catalog_seed.ensure_official_catalog()
    uid = request_context.require_user_id()
    category = genre_catalog.create_category(uid, "media", "平台资料测试")["id"]
    library = knowledge_base.create_library(uid, category, "media", "资料库")["id"]
    client = TestClient(app)
    fields = {"category_id": category, "platform": "youtube", "content_level": "subtitle",
              "original_url": "https://www.youtube.com/watch?v=jNQXAC9IVRw&si=omitted", "language": "zh-CN"}
    url = "/api/v1/research"
    def upload(data):
        response = client.post(url + "/social/import", data=data, files={"file": ("clip.vtt", CAPTIONS, "text/vtt")})
        assert response.status_code == 200, response.text
        return response.json()
    source = upload(fields)
    assert upload(fields)["id"] == source["id"]
    assert upload({**fields, "content_level": "automatic_transcript"})["id"] != source["id"]
    assert source["verification_status"] == "not_verified" and source["confirmation_status"] == "pending"
    assert [p["start_seconds"] for p in source["positions"]] == [2.5, 7]
    for position in source["positions"]:
        assert source["text"][position["start"]:position["end"]] == position["text"]
    endpoint = url + "/sources/" + source["id"]
    assert client.get(endpoint + "/original").content == CAPTIONS
    result = client.post(endpoint + "/extract", json={"library_id": library}).json()
    assert result["candidate_ids"]
    assert not knowledge_base.confirmed_context(uid, category)["templates"]
    templates = [i for i in knowledge_base.list_items(uid, library) if i["content"]["type"] == "template"]
    assert any("字幕时间" in i["content"]["source_location"] for i in templates)
    response = client.post(endpoint + "/confirm", json={
        "library_id": library, "item_ids": [result["material_id"], *result["candidate_ids"]]})
    assert response.status_code == 200
    assert knowledge_base.confirmed_context(uid, category)["templates"]
    second = auth_service.create_user("separate_social_user", "member-test-password", role="member")["id"]
    with pytest.raises(ValueError):
        research.preview(second, source["id"])
    other_category = genre_catalog.create_category(uid, "media", "另一分类")["id"]
    assert research.sources(uid, other_category) == []


def test_public_preview_never_enters_sources(monkeypatch):
    catalog_seed.ensure_official_catalog()
    uid = request_context.require_user_id()
    category = genre_catalog.create_category(uid, "media", "公开题录预览测试")["id"]
    def response(url):
        assert url.startswith("https://www.youtube.com/oembed?")
        assert "omitted" not in url
        return {"title": "Public title", "author_name": "Public author", "html": "<iframe>ignored</iframe>"}
    monkeypatch.setattr(social_sources, "read_json", response)
    result = TestClient(app).post("/api/v1/research/social/preview", json={
        "platform": "youtube", "original_url": "https://youtu.be/jNQXAC9IVRw?si=omitted"}).json()
    assert result["content_level"] == "bibliography" and result["stored"] is False
    assert "html" not in result and research.sources(uid, category) == []
