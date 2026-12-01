# 资料获取与确认入库

更新于 2026-10-25。本说明对应实际应用代码，范围为 M1 和 M2 首批来源。写作规则继续采用 v0.4，没有增加文体或放宽知识库要求。

2026-12-01 补充。暂存区新增平台原文和字幕导入。YouTube、Reddit 和 X 已验证公开题录预览。入口及实测边界见 [平台资料接入](PLATFORM_SOURCES.md)。

## 页面操作

最新收口结果和实际操作证据见 [剩余事项收口验收](acceptance/剩余事项收口验收-2026-10-25.md)。多章节编辑区可直接修改章节标题，在导出菜单点击“检查来源与终稿”查看当前稿件的表达、公式、图表和引用来源，以及缺口。修改正文后需重新检查。

登录后打开侧栏的知识库，选择细分类，展开“获取学术、机构与平台资料”。可以用 Crossref、OpenAlex、Semantic Scholar 和已安装的 paper-search-mcp 检索题录，也可以填写机构原文或开放 PDF 的公开链接。选择“开放全文定位（输入 DOI）”可查找开放版本地址。每次最多 20 条。

题录或摘要先进入本人当前类别的暂存区。打开预览后，可以选择题录列出的附件链接，再点击获取。全文与原题录建立关联，保留 DOI、标题、作者、时间和许可字段。链接可访问不等于用户具有任意再分发权限，应用不自动发布资料。

选择目标知识库并提取候选后，资料、句式和词语都处于待确认状态。核对原文后逐项勾选确认。也可以在原有知识库条目界面确认，两种入口读取同一份条目状态。已确认资料和原句式可以在预览底部手动填槽试写，事实槽值必须能回到本次资料。未启用模型时，这个入口也可使用。

PDF 分栏和换行可能使候选成为片段、标题或参考文献。必须人工筛选，不能把自动提取数量当作正文模板质量或正式材料评审结果。正文、标题和其他用途由知识库模板用途决定，缺少适用模板时继续报告缺口。

原有文档上传和解析入口保留。已经保存在文档资料库的材料，可以从本页导入暂存区。若上传时保存了原文件，暂存来源和整库备份保留该原文件。

## 状态

| 信息 | 实际含义 |
| --- | --- |
| bibliography / abstract / full_text | 题录、摘要和全文，分别记录，不互相冒充 |
| parsed / partial | 已解析或部分解析；PDF 阅读顺序提示与缺页分别处理 |
| reading_status=not_read | 获取或解析没有自动登记为已阅读全文 |
| verification_status=not_verified | 没有声称完成独立事实核验 |
| pending / user_confirmed_selection | 候选未确认，或已有所选条目被用户确认，不表示整份材料被核验 |
| queued / running / completed | 排队、执行、任务要求的资料取得完成 |
| partial / failed / waiting_auth | 部分成功、失败、需要认证或权限 |
| cancelled / interrupted | 已取消，或服务曾中断；可以从已保存进度恢复 |

采集中的网络错误只对 502、503、504 和连接异常做一次有上限的读取重试。401、403、429 如实报告，不自动获取账号、绕过验证或无限重试。Semantic Scholar 检索收到 429 时改由 OpenAlex 查询，资料的实际 provider 为 openalex，保留请求来源、替代原因，并在页面显示提示。任务完成表示取得替代资料，不表示 Semantic Scholar 已恢复。取消是协作式的，当前网络调用可能仍需结束，取消后的结果不会继续入库。

## 来源与可用边界

| 来源 | 本轮实现 |
| --- | --- |
| Crossref | 官方 REST 题录和可取得摘要；保存原始 JSON，附件按选择另取 |
| OpenAlex / open_access | 官方 REST 题录、按原索引还原的摘要、DOI 开放版本定位；保留版本与许可。链接不算已取得全文。本次已实际从列出的 arXiv 地址取得原始 PDF |
| Semantic Scholar | 匿名相关性和 bulk 探测均返回 429。现有检索在 429 时显式使用 OpenAlex，页面标注实际来源，不计为 S2 原服务恢复 |
| 公开网站与开放 PDF | 实际读取 HTML 或 PDF，优先提取 article/main/机构正文容器，保留原始响应、附件链接、位置与哈希 |
| instsci | 新增本地账号隔离启动器，实际 doctor 通过，两个独立目录 session-doctor 均无会话，配套浏览器在全新临时目录成功打开空白页。仍需用户在本机登录及验证目标文献权限，不读取或复制全局 profile。下载后从已有上传入口导入 |
| Unpaywall | 原 API 要求联系邮箱，搜索端点已退役。此轮用 OpenAlex DOI 定位替代，不要求填假邮箱或新增账号，不声称调用过 Unpaywall |
| paper-search-mcp | 已安装独立运行环境并实际初始化、枚举工具、查询 Crossref。页面提供 MCP 检索和 DOI 精确题录查询。固定 MIT 项目提交 e3d70462c17e450f3d5fefdc98e66d5b1a5a82ba |

公开原始发布与转载以 `publication_role` 分别登记。无法确定时为 unknown。获取时间使用服务端时间，发布时间只保存来源实际提供的字段。未知发布主体、语言或时间不猜填。

参考官方说明：[Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)、[OpenAlex 认证](https://help.openalex.org/api/authentication/)、[Semantic Scholar](https://www.semanticscholar.org/product/api)、[Unpaywall API](https://data.unpaywall.org/products/api)、[paper-search-mcp](https://github.com/bbutlerau/paper-search-mcp)。连接器开源许可和所取得文献的使用范围分别保存，二者不互相代替。

## 服务端入口

以下接口全部沿用现有登录会话，前缀为 `/api/v1/research`。

| 方法与路径 | 用途 |
| --- | --- |
| GET /adapters | 只读来源能力和未接通原因 |
| POST /jobs | 建立有用户、类别和数量上限的任务 |
| GET /jobs?category_id=...、GET /jobs/{id} | 当前用户的任务和检查点 |
| POST /jobs/{id}/run、/cancel、/resume | 执行、取消、恢复 |
| GET /sources?category_id=...、GET /sources/{id} | 暂存列表与解析预览 |
| GET /sources/{id}/original | 下载本人来源原始快照，以附件方式返回 |
| POST /sources/from-upload | 从本人已有文档资料库导入 |
| POST /sources/{id}/extract | 保存来源副本，提取待确认候选，重复调用不重复创建 |
| POST /sources/{id}/confirm | 确认所选条目，不伪造独立核验状态 |
| POST /compose | 用已确认模板和已确认事实资料手动填槽并展示来源 |
| POST /validate-document | 检查当前稿件，保存本用户的校验记录 |

任务创建示例，不含任何凭据。

```json
{
  "category_id": "用户实际选择的类别ID",
  "provider": "crossref",
  "query": "数字政府",
  "urls": [],
  "limit": 3
}
```

从题录选择获取附件时，附带 `reference_source_id`。服务端检查题录的用户和类别。任务本身只保存公开原链接，不接受 Cookie、API 密钥、账号密码或任意命令参数。URL 不允许认证参数、本机地址和内部网络地址，跳转也重新检查。

REST、CLI 和 MCP 使用 `research_adapters.Adapter` 接口。受信任的服务端启动代码可以通过 `register_read_tools(name, transport, bindings)` 注册 CLI 或 MCP 的 `search`、`fetch` 回调。回调每次收到当前用户 ID，必须在回调内部选择该用户独立的安全配置。该注册函数不接受发布、评论、点赞、删除等外部写工具，也不是接收任意命令的 HTTP 接口。尚未验证的账号适配器保持禁用，不默认复用单机全局账号。

### 可选连接器安装与本地认证

在项目根目录运行 `powershell -File backend/tools/install_paper_search.ps1`，需要已有 uv、Git 和后端 Python。固定提交的 MCP 及依赖安装在被 Git 忽略的 `.local-tools/paper-search`，不改变后端依赖环境。应用每次通过 stdio 初始化 MCP，只允许 search_crossref、get_crossref_work、search_openalex、get_openalex_work 四个读取工具。启动时不传递宿主机的 API 密钥、联系邮箱及其他共享认证变量。没有安装时能力接口如实显示缺少环境。

instsci 当前为本地交互入口，命令中的账号 ID 必须是要接入的 LogicWriter 本人账号。先运行诊断，再在本地完成登录，密钥和 Cookie 不发到聊天中。

```powershell
backend/.venv/Scripts/python.exe backend/tools/instsci_user.py --user-id <账号ID> doctor
backend/.venv/Scripts/python.exe backend/tools/instsci_user.py --user-id <账号ID> session-doctor
backend/.venv/Scripts/python.exe backend/tools/instsci_user.py --user-id <账号ID> cnki-login
backend/.venv/Scripts/python.exe backend/tools/instsci_user.py --user-id <账号ID> cnki-fetch --url <知网原链接> --title <原题名>
```

目录使用 `%LOCALAPPDATA%/LogicWriter/instsci/<账号ID的SHA256>`，不在资料库、共享快照、Git 或应用数据库备份中。配置和所有浏览器、Cookie、缓存、证据路径均限制在本人目录。不读取 `~/.instsci/config.json`。session-doctor 显式检查本人的 CNKI profile，不扫描其他浏览器。CLI 的 cnki-login 需要本机终端和可见浏览器，验证码由用户处理。登录成功仍不等于有目标论文下载权限。取得 PDF 后使用原有上传和确认入库流程。

## 保存与恢复

使用现有 SQLite 的 `workspace_records`，增加 `research_jobs`、`research_sources`、`kb_validation` 集合，没有另建数据库或新增 M1 表迁移。已有第一部分的 0005 迁移保持兼容，本次未对真实用户库执行迁移。

去重指纹包含用户和类别。原始内容和元数据变化生成新来源版本，不覆盖旧版本。完整来源副本保存在资料条目中，候选保留原文位置、原文快照、内容哈希、来源编号和版本。显式复制保存的私有材料不依赖上游继续可用。

现有管理员整库备份、恢复及恢复前回滚备份覆盖这些集合、原始内容和归属。恢复会退出原会话，按原有规则重新登录。运行中的写作或资料任务会阻止恢复，避免任务向刚恢复的库继续写入。外部认证本轮没有写入这些集合或系统备份。原有恢复接口仍有 200 MB 文件上限，大容量资料库尚未做压力验收。

## 合规终稿

先通过 `/validate-document` 检查当前 AST、标题、类别和本次事实，导出时提供返回的 `validation_id`。`/api/v1/export/docx` 会再次核对用户、当前稿件哈希、当前已确认知识库和实际缺口，不信任客户端的来源映射或通过标记。

正文编辑后须重新检查。来源条目修改、撤销确认、删除或库下架后，旧记录不能继续替当前文稿背书。终稿同时检查必要内容、词语与固定表达来源、事实槽、图表和公式状态。未完成项允许导出带缺口说明的审阅稿。审阅稿的 `is_compliant_final` 始终为 false。

依用户 2026-10-25 的明确变更，DOCX 默认使用 Word 原生 OMML 公式。检查和导出均可指定 `formula_format=word_native`（默认）或 `mathtype`（兼容）。当前公式缺少已确认原文、变量定义或转换失败时仍阻止终稿。公式检查记录绑定交付格式，变更格式须重查。未实际嵌入的图像、未完成产物来源核对、未核对的引用或复杂层级标题仍保留阻断。不能用测试文档或空白人工签署表替代真实稿件验收。
