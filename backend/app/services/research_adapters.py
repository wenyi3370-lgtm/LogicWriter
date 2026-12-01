"""Read-only acquisition adapters. No arbitrary commands, MCP tools or cookies.

Adapters share search/fetch records so REST, locally registered CLI and MCP
implementations can be added without bypassing staging and confirmation.
"""
import base64
import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.services import document_parser

MAX_BYTES = 8 * 1024 * 1024


class AcquisitionError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def public_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise AcquisitionError("invalid_url", "只支持无认证信息的公开 HTTP(S) 链接。")
    if parsed.port not in (None, 80, 443):
        raise AcquisitionError("invalid_url", "资料链接只支持公开网站标准端口。")
    if any(re.search(r"(?:token|api[_-]?key|auth|password|cookie|secret|signature)", k.split("=", 1)[0], re.I)
           for k in parsed.query.split("&")):
        raise AcquisitionError("invalid_url", "链接含认证参数，请使用原始公开链接。")
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        raise AcquisitionError("network_error", "来源域名解析失败。") from None
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise AcquisitionError("invalid_url", "不能获取本机或内部网络地址。")
    return url


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_url(url: str, _attempt: int = 0) -> tuple[bytes, str, str]:
    public_url(url)
    try:
        request = Request(url, headers={"User-Agent": "LogicWriter/1.0 (research reader)", "Accept": "*/*"})
        with build_opener(_Redirect()).open(request, timeout=20) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise AcquisitionError("too_large", "来源超过 8 MB，请手动上传有权使用的文件。")
            return raw, response.headers.get("Content-Type", ""), response.geturl()
    except HTTPError as exc:
        if exc.code in (502, 503, 504) and _attempt == 0:
            return read_url(url, _attempt=1)
        code = "waiting_auth" if exc.code in (401, 403) else "rate_limited" if exc.code == 429 else "http_error"
        raise AcquisitionError(code, f"来源返回 HTTP {exc.code}，未取得请求资料。") from None
    except (URLError, TimeoutError, OSError):
        if _attempt == 0:
            return read_url(url, _attempt=1)
        raise AcquisitionError("network_error", "来源连接失败或超时，进度已保留，可恢复。") from None


def read_json(url: str) -> dict:
    raw, _, _ = read_url(url)
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        raise AcquisitionError("parse_failed", "来源未返回有效 JSON。") from None


@dataclass
class Source:
    provider: str
    external_id: str
    url: str
    title: str = ""
    authors: list = field(default_factory=list)
    publisher: str = ""
    published_at: str = ""
    language: str = ""
    content_level: str = "bibliography"
    text: str = ""
    raw: str = ""
    mime: str = "application/json"
    positions: list = field(default_factory=list)
    attachments: list = field(default_factory=list)
    license: str = ""
    publication_role: str = "unknown"
    parse_status: str = "parsed"
    warnings: list = field(default_factory=list)
    bibliographic_metadata: dict = field(default_factory=dict)
    source_metadata: dict = field(default_factory=dict)


class Adapter(Protocol):
    transport: str
    def search(self, query: str, limit: int) -> list[Source]: ...
    def fetch(self, url: str) -> Source: ...


class _HTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts, self.meta, self.links = [], {}, []
        self.title, self.in_title = "", False
    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag in {"script", "style", "noscript"}:
            self.skip += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            self.meta[data.get("name") or data.get("property") or ""] = data.get("content", "")
        if tag in {"p", "div", "br", "h1", "h2", "article", "section", "li"}:
            self.parts.append("\n")
        if tag == "a" and data.get("href"):
            self.links.append(data["href"])
    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"}:
            self.skip = max(0, self.skip - 1)
        if tag == "title":
            self.in_title = False
        if tag in {"p", "div", "h1", "h2", "li"}:
            self.parts.append("\n")
    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if not self.skip:
            self.parts.append(data)


class _Article(_HTML):
    """Prefer the site's article/main container, retaining the original raw HTML."""
    def __init__(self):
        super().__init__()
        self.depth, self.target = 0, None
        self.locator = ""
    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        void = tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
        if not void:
            self.depth += 1
        marker = data.get("id", "") + " " + data.get("class", "")
        if self.target is None and (tag in {"article", "main"} or re.search(
                r"UCAP-CONTENT|TRS_Editor|article[-_]content|article-body", marker, re.I)):
            self.target = self.depth
            self.locator = data.get("id") or tag
        if self.target is not None:
            super().handle_starttag(tag, attrs)
    def handle_endtag(self, tag):
        if self.target is not None:
            super().handle_endtag(tag)
            if self.depth == self.target:
                self.target = None
        self.depth = max(0, self.depth - 1)
    def handle_data(self, data):
        if self.target is not None:
            super().handle_data(data)


class PublicWeb:
    transport = "rest"
    def search(self, query: str, limit: int) -> list[Source]:
        raise AcquisitionError("unsupported", "机构资料请导入原始公开链接，或上传原文件。")
    def fetch(self, url: str) -> Source:
        raw, mime, resolved = read_url(url)
        if "pdf" in mime or raw.startswith(b"%PDF"):
            parsed = document_parser.parse_document("source.pdf", raw)
            source = Source("public_web", resolved, url, title=parsed["title"], text=parsed["text"],
                            content_level="full_text", mime=mime, positions=parsed.get("passages", []))
            source.warnings = parsed.get("warnings", [])
            if any("未提取到文字" in w for w in source.warnings):
                source.parse_status = "partial"
        else:
            charset = re.search(br'charset=["\s]*([a-zA-Z0-9_-]+)', raw[:5000])
            encoding = charset.group(1).decode() if charset else "utf-8"
            try:
                html = raw.decode(encoding)
            except (UnicodeError, LookupError):
                html = raw.decode("gb18030", errors="replace")
            page = _HTML()
            page.feed(html)
            article = _Article()
            article.feed(html)
            # Keep exact parsed spans and offsets. No AI summary is substituted.
            text = "\n".join(p.strip() for p in "".join(article.parts or page.parts).splitlines() if p.strip())
            if len(text) < 40 or any(s in page.title.lower() for s in ("captcha", "access denied", "verify you")):
                raise AcquisitionError("access_unavailable", "未取得可解析正文，可能需要登录或人工验证。")
            source = Source("public_web", resolved, url, title=page.meta.get("og:title") or page.title.strip(),
                            text=text[:100000], content_level="full_text", mime=mime,
                            authors=[page.meta["author"]] if page.meta.get("author") else [],
                            publisher=page.meta.get("publisher") or page.meta.get("og:site_name", ""),
                            published_at=(page.meta.get("article:published_time") or page.meta.get("PubDate") or
                                          page.meta.get("firstpublishedtime", "")),
                            language=page.meta.get("dc.language", ""),
                            parse_status="partial" if len(text) > 100000 else "parsed")
            source.attachments = [{"url": urljoin(resolved, a)} for a in page.links
                                  if re.search(r"\.(pdf|docx?|xlsx?)(?:\?|$)", a, re.I)][:50]
            source.bibliographic_metadata = {"html_container": article.locator or "body",
                                             "page_metadata": page.meta}
        source.raw = base64.b64encode(raw).decode("ascii")
        return source


class Crossref(PublicWeb):
    def search(self, query: str, limit: int) -> list[Source]:
        items = read_json("https://api.crossref.org/works?" + urlencode({"query": query, "rows": limit}))["message"]["items"]
        results = []
        for item in items:
            page = _HTML()
            page.feed(item.get("abstract", ""))
            abstract = "".join(page.parts).strip()
            date = item.get("published", {}).get("date-parts", [[]])[0]
            source = Source("crossref", item.get("DOI", ""), item.get("URL", ""),
                            title=" ".join(item.get("title", [])),
                            authors=[" ".join([a.get("given", ""), a.get("family", "")]).strip() for a in item.get("author", [])],
                            publisher=item.get("publisher", ""), published_at="-".join(map(str, date)),
                            language=item.get("language", ""), content_level="abstract" if abstract else "bibliography",
                            text=abstract, raw=base64.b64encode(json.dumps(item, ensure_ascii=False).encode()).decode(),
                            license=(item.get("license") or [{}])[0].get("URL", ""))
            source.attachments = [{"url": link["URL"], "mime": link.get("content-type", ""),
                                   "access": "not_checked"} for link in item.get("link", []) if "URL" in link]
            results.append(source)
        return results


class SemanticScholar(PublicWeb):
    def search(self, query: str, limit: int) -> list[Source]:
        try:
            data = read_json("https://api.semanticscholar.org/graph/v1/paper/search?" + urlencode(
                {"query": query, "limit": limit, "fields": "title,authors,year,abstract,url,openAccessPdf,externalIds"}))
        except AcquisitionError as exc:
            if exc.code != "rate_limited":
                raise
            results = OpenAlex().search(query, limit)
            for source in results:
                source.warnings.append("Semantic Scholar 返回 HTTP 429，本条改由 OpenAlex 检索取得。")
                source.bibliographic_metadata["acquisition"] = {
                    "requested_provider": "semantic_scholar", "actual_provider": "openalex", "reason": "HTTP 429"}
            return results
        return [Source("semantic_scholar", item["paperId"], item.get("url", ""), title=item["title"],
                       authors=[a["name"] for a in item.get("authors", [])], published_at=str(item.get("year") or ""),
                       text=item.get("abstract") or "", content_level="abstract" if item.get("abstract") else "bibliography",
                       raw=base64.b64encode(json.dumps(item).encode()).decode(),
                       attachments=[item["openAccessPdf"]] if item.get("openAccessPdf") else []) for item in data.get("data", [])]


class OpenAlex(PublicWeb):
    @staticmethod
    def source(item: dict) -> Source:
        # Positions in the inverted index are supplied by OpenAlex, not generated prose.
        index = item.get("abstract_inverted_index") or {}
        tokens = sorted((position, word) for word, positions in index.items() for position in positions)
        abstract = " ".join(word for _, word in tokens)
        locations = [item.get("best_oa_location")] + (item.get("locations") or [])
        attachments, seen = [], set()
        for location in locations:
            if not location or not location.get("is_oa"):
                continue
            url = location.get("pdf_url") or location.get("landing_page_url")
            if url and url not in seen:
                seen.add(url)
                attachments.append({"url": url, "license": location.get("license") or "",
                                    "version": location.get("version") or "", "access": "oa_link_not_fetched"})
        best = item.get("best_oa_location") or {}
        source = Source("openalex", item["id"], item.get("doi") or item["id"], title=item.get("title") or "",
                        authors=[a["author"]["display_name"] for a in item.get("authorships", [])],
                        published_at=item.get("publication_date", ""), language=item.get("language") or "",
                        content_level="abstract" if abstract else "bibliography", text=abstract,
                        raw=base64.b64encode(json.dumps(item, ensure_ascii=False).encode()).decode(),
                        attachments=attachments, license=best.get("license") or "")
        source.bibliographic_metadata = {"doi": item.get("doi") or "", "open_access": item.get("open_access") or {}}
        return source

    def search(self, query: str, limit: int) -> list[Source]:
        data = read_json("https://api.openalex.org/works?" + urlencode({"search": query, "per-page": limit}))
        return [self.source(item) for item in data.get("results", [])]


class OpenAccess(OpenAlex):
    """DOI lookup replaces the email-dependent Unpaywall lookup, not full-text acquisition."""
    def search(self, query: str, limit: int) -> list[Source]:
        doi = query.strip().removeprefix("https://doi.org/").removeprefix("http://doi.org/").removeprefix("doi:")
        if not re.fullmatch(r"10\.\d{4,9}/\S+", doi, re.I):
            raise AcquisitionError("invalid_doi", "开放全文定位请输入 DOI，例如 10.1038/s41586-020-2649-2。")
        item = read_json("https://api.openalex.org/works/https://doi.org/" + quote(doi, safe="/"))
        source = self.source(item)
        source.bibliographic_metadata["acquisition"] = {"requested_provider": "open_access", "actual_provider": "openalex"}
        if not source.attachments:
            source.warnings.append("未找到开放版本地址。仅取得题录或摘要，可上传有权使用的全文。")
        return [source]


class PaperSearchMCP(PublicWeb):
    transport = "mcp"
    def search(self, query: str, limit: int) -> list[Source]:
        from app.services import paper_search_connector
        try:
            doi = query.strip().removeprefix("https://doi.org/").removeprefix("doi:")
            if re.fullmatch(r"10\.\d{4,9}/\S+", doi, re.I):
                raw = paper_search_connector.call("get_crossref_work", {"doi": doi})
                date = (raw.get("published", {}).get("date-parts") or [[]])[0]
                items = [{"doi": raw.get("DOI"), "url": raw.get("URL"), "title": " ".join(raw.get("title") or []),
                          "authors": [" ".join(filter(None, [author.get("given"), author.get("family")]))
                                      for author in raw.get("author") or []],
                          "year": "-".join(map(str, date)), "publisher": raw.get("publisher"),
                          "abstract": raw.get("abstract"), "raw_work": raw}]
            else:
                items = paper_search_connector.call("search_crossref", {"query": query, "rows": limit})
        except ValueError as exc:
            raise AcquisitionError("mcp_read_failed", str(exc)) from None
        if not isinstance(items, list):
            raise AcquisitionError("parse_failed", "MCP 题录结果格式不正确。")
        sources = []
        for item in items[:limit]:
            abstract = _HTML()
            abstract.feed(item.get("abstract") or "")
            text = "".join(abstract.parts).strip()
            source = Source("paper_search_mcp", item.get("doi") or item.get("url") or "",
                            item.get("url") or "", title=item.get("title") or "", authors=item.get("authors") or [],
                            publisher=item.get("publisher") or "", published_at=str(item.get("year") or ""),
                            text=text, content_level="abstract" if text else "bibliography",
                            raw=base64.b64encode(json.dumps(item, ensure_ascii=False).encode()).decode())
            source.bibliographic_metadata = {"upstream": "crossref", "transport": "mcp",
                                             "connector_revision": paper_search_connector.REVISION}
            raw_work = item.get("raw_work") or {}
            source.attachments = [{"url": link["URL"], "mime": link.get("content-type", ""), "access": "not_checked"}
                                  for link in raw_work.get("link") or [] if link.get("URL")]
            sources.append(source)
        return sources


ADAPTERS: dict[str, Adapter] = {"crossref": Crossref(), "public_web": PublicWeb(),
                               "semantic_scholar": SemanticScholar(), "openalex": OpenAlex(),
                               "open_access": OpenAccess(), "paper_search_mcp": PaperSearchMCP()}
_READ_TOOLS: dict[str, tuple[str, dict]] = {}


def register_read_tools(name: str, transport: str, bindings: dict) -> None:
    """Trusted startup registration, never an endpoint accepting shell/tool names.

    Bindings receive the owner id and structured read arguments. A CLI/MCP
    integration must resolve that user's local credential/profile inside the
    binding; credentials are neither arguments from the client nor source data.
    """
    if transport not in {"cli", "mcp"} or not bindings or not set(bindings) <= {"search", "fetch"}:
        raise ValueError("只允许注册 search/fetch 读取工具。")
    if name in ADAPTERS or name in _READ_TOOLS or not all(callable(v) for v in bindings.values()):
        raise ValueError("来源名称重复或读取工具不可调用。")
    _READ_TOOLS[name] = (transport, dict(bindings))


def resolve(name: str, user_id: str) -> Adapter:
    if name in ADAPTERS:
        return ADAPTERS[name]
    if name not in _READ_TOOLS:
        raise AcquisitionError("unsupported", "该来源未接通。")
    transport, bindings = _READ_TOOLS[name]
    class ScopedReader:
        def search(self, query, limit):
            if "search" not in bindings:
                raise AcquisitionError("unsupported", "该来源没有检索工具。")
            return bindings["search"](user_id, {"query": query, "limit": limit})
        def fetch(self, url):
            if "fetch" not in bindings:
                raise AcquisitionError("unsupported", "该来源没有获取工具。")
            return bindings["fetch"](user_id, {"url": url})
    reader = ScopedReader()
    reader.transport = transport
    return reader


def capabilities() -> list[dict]:
    from app.services import paper_search_connector
    available = [{"id": name, "transport": adapter.transport, "read_only": True,
                  "actions": ["search"] if name == "paper_search_mcp" else ["search", "fetch"]}
                 for name, adapter in ADAPTERS.items() if name != "paper_search_mcp" or paper_search_connector.installed()]
    if not paper_search_connector.installed():
        available.append({"id": "paper_search_mcp", "transport": "mcp", "read_only": True, "actions": [],
                          "status": "not_installed", "reason": "请在本地运行 backend/tools/install_paper_search.ps1。"})
    return available + [
                {"id": name, "transport": transport, "read_only": True, "actions": list(bindings)}
                for name, (transport, bindings) in _READ_TOOLS.items()] + [
                {"id": "instsci", "transport": "cli", "read_only": True, "actions": [],
                 "status": "needs_user_login", "reason": "已提供各账号独立目录。请本地运行 backend/tools/instsci_user.py --user-id <当前账号ID> cnki-login。下载后通过上传入口导入，登录并不证明全文权限。"},
                {"id": "unpaywall", "transport": "rest", "read_only": True, "actions": [],
                 "status": "replaced", "reason": "DOI 开放版本定位改用 OpenAlex，无需联系邮箱。请选择 open_access。"}]
