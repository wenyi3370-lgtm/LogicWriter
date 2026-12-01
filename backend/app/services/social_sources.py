"""Import an authorised social-source copy without sharing platform sessions."""

import base64
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from app.services.research_adapters import Source, read_json

MAX_IMPORT_BYTES = 1_000_000
PLATFORMS = {
    "xiaohongshu": ("小红书", {"www.xiaohongshu.com", "xiaohongshu.com"}),
    "youtube": ("YouTube", {"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"}),
    "douyin": ("抖音", {"www.douyin.com", "douyin.com"}),
    "reddit": ("Reddit", {"www.reddit.com", "reddit.com", "old.reddit.com"}),
    "x": ("X", {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}),
}

LEVELS = {
    "xiaohongshu": {"post", "comment"},
    "youtube": {"post", "comment", "subtitle", "automatic_transcript"},
    "douyin": {"post", "comment", "subtitle", "automatic_transcript"},
    "reddit": {"post", "comment"},
    "x": {"post", "comment"},
}

TIMESTAMP = r"(?:\d{2,}:)?[0-5]\d:[0-5]\d[,.]\d{3}"
CUE = re.compile(rf"^({TIMESTAMP})[ \t]+-->[ \t]+({TIMESTAMP})(?:[ \t][^\n]*)?$")
ITEM_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def reference(platform: str, link: str) -> tuple[str, str, str]:
    """Return canonical URL, linked item ID and parent ID when present in the link."""
    if platform not in PLATFORMS:
        raise ValueError("请选择支持的平台。")
    url = urlsplit(link.strip())
    if (url.scheme != "https" or url.hostname not in PLATFORMS[platform][1] or
            url.username or url.password or url.port not in {None, 443}):
        raise ValueError("请输入该平台的 HTTPS 原文链接。短链接请先在平台打开。")

    if platform == "youtube":
        params = parse_qs(url.query)
        match = re.fullmatch(r"/(?:shorts/|live/|embed/)?([A-Za-z0-9_-]{11})/?", url.path)
        video = params.get("v", [""])[0] if url.path == "/watch" else match[1] if match else ""
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
            comment = params.get("lc", [""])[0]
            if ITEM_ID.fullmatch(comment):
                return f"https://www.youtube.com/watch?v={video}&lc={comment}", comment, video
            return f"https://www.youtube.com/watch?v={video}", video, ""
    elif platform == "xiaohongshu":
        match = re.fullmatch(r"/(?:explore|discovery/item)/([0-9a-fA-F]{24})/?", url.path)
        if match:
            return f"https://www.xiaohongshu.com/explore/{match[1]}", match[1], ""
    elif platform == "douyin":
        match = re.fullmatch(r"/(video|note)/([0-9]{8,24})/?", url.path)
        if match:
            return f"https://www.douyin.com/{match[1]}/{match[2]}", match[2], ""
    elif platform == "reddit":
        match = re.fullmatch(r"/r/([A-Za-z0-9_]+)/comments/([a-z0-9]+)(?:/[A-Za-z0-9_-]+(?:/([a-z0-9]+))?)?/?", url.path)
        if match:
            post = match[2]
            if match[3]:
                return f"https://www.reddit.com/r/{match[1]}/comments/{post}/_/{match[3]}/", match[3], post
            return f"https://www.reddit.com/r/{match[1]}/comments/{post}/", post, ""
    elif platform == "x":
        match = re.fullmatch(r"/([A-Za-z0-9_]+/status|i/web/status)/([0-9]{1,25})/?", url.path)
        if match:
            return f"https://x.com/{match[1]}/{match[2]}", match[2], ""
    raise ValueError("未能从这个链接确认原文编号，请使用展开后的单条内容原链接。")


def _seconds(timestamp: str) -> float:
    total = 0.0
    for component in timestamp.replace(",", ".").split(":"):
        total = total * 60 + float(component)
    return total


def _captions(raw: str) -> tuple[str, list[dict]]:
    parts = []
    positions = []
    offset = 0
    for index, block in enumerate(re.split(r"\n[ \t]*\n", raw.strip()), 1):
        lines = block.splitlines()
        first = lines[0].strip()
        if re.match(r"^(?:WEBVTT(?:\s|$)|NOTE(?:\s|$)|STYLE$|REGION$)", first):
            continue
        marker = 0 if CUE.fullmatch(first) else 1
        timing = CUE.fullmatch(lines[marker].strip()) if marker < len(lines) else None
        text = "\n".join(lines[marker + 1:]).strip()
        if not timing or not text or _seconds(timing[1]) >= _seconds(timing[2]):
            raise ValueError(f"字幕第 {index} 段时间或正文无效。请上传有效的 SRT 或 WebVTT。")
        if parts:
            offset += 1
        start = offset
        offset += len(text)
        parts.append(text)
        positions.append({"start": start, "end": offset, "text": text,
                          "locator": f"字幕时间 {timing[1]} 至 {timing[2]}",
                          "start_seconds": _seconds(timing[1]), "end_seconds": _seconds(timing[2])})
    if not positions:
        raise ValueError("没有读取到带时间的字幕正文。")
    return "\n".join(parts), positions


def from_copy(platform: str, level: str, link: str, title: str, author: str,
              published_at: str, language: str, comment_id: str, parent_id: str,
              filename: str, raw: bytes) -> Source:
    if level not in LEVELS.get(platform, set()):
        raise ValueError("该平台不支持所选资料类型。")
    if not raw or len(raw) > MAX_IMPORT_BYTES:
        raise ValueError("请选择不超过 1 MB 的原始文本或字幕文件。")
    url, external_id, parent = reference(platform, link)
    if level == "comment":
        if platform == "x":
            if not re.fullmatch(r"[0-9]{1,25}", parent_id) or external_id == parent_id:
                raise ValueError("X 回复须填写不同于回复编号的原帖编号。")
            parent = parent_id
        elif not parent:
            if platform not in {"xiaohongshu", "douyin"} or not ITEM_ID.fullmatch(comment_id):
                raise ValueError("请提供评论原链接或平台评论编号。")
            parent, external_id = external_id, comment_id
        if comment_id and comment_id != external_id:
            raise ValueError("链接与填写的评论编号不一致。")
    elif parent or comment_id or parent_id:
        raise ValueError("非评论资料请使用原帖或原视频链接，不填写评论编号。")

    decoded = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if not decoded.strip() or "\x00" in decoded:
        raise ValueError("没有可解析的 UTF-8 原文。")
    suffix = filename.lower().rsplit(".", 1)[-1]
    if level in {"subtitle", "automatic_transcript"}:
        if suffix not in {"srt", "vtt"}:
            raise ValueError("字幕或自动转写需要 SRT 或 VTT 文件，以保留原始时间位置。")
        text, positions = _captions(decoded)
    else:
        if suffix != "txt":
            raise ValueError("帖子和评论请各自保存为 UTF-8 TXT 后再导入。")
        text, positions = decoded.strip(), []
    name = PLATFORMS[platform][0]
    return Source(platform, external_id, url, title=title.strip() or f"{name} · {external_id}",
                  authors=[author.strip()] if author.strip() else [], published_at=published_at.strip(),
                  language=language.strip(), content_level=level, text=text,
                  raw=base64.b64encode(raw).decode(), mime={"vtt": "text/vtt", "srt": "application/x-subrip"}.get(suffix, "text/plain"),
                  positions=positions, warnings=["由用户提供原文副本，平台元数据和事实尚未独立核验。"],
                  source_metadata={"capture_method": "user_copy", **({"parent_external_id": parent} if parent else {})})


def public_preview(platform: str, link: str) -> dict:
    """Return only public oEmbed metadata, without caching HTML or transcript claims."""
    url, external_id, parent_id = reference(platform, link)
    endpoints = {"youtube": "https://www.youtube.com/oembed", "x": "https://publish.twitter.com/oembed",
                 "reddit": "https://www.reddit.com/oembed"}
    if platform not in endpoints or parent_id:
        raise ValueError("该链接暂无公开元数据接口，请用有权使用的副本导入。")
    embed_url = "https://twitter.com" + urlsplit(url).path if platform == "x" else url
    data = read_json(endpoints[platform] + "?" + urlencode({"url": embed_url, "format": "json", "omit_script": "true"}))
    if not isinstance(data, dict):
        raise ValueError("平台没有返回可用的公开题录。")
    title = data.get("title") or ""
    author = data.get("author_name") or ""
    if not isinstance(title, str) or not isinstance(author, str) or not (title or author):
        raise ValueError("平台没有返回可用的公开题录。")
    return {"platform": platform, "url": url, "external_id": external_id, "title": title[:300],
            "author": author[:200], "content_level": "bibliography", "stored": False}
