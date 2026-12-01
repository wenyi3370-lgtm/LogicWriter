# LogicWriter 交接文档

> 更新日期:2026-10-25（最新收口段优先，保留历史；§1-§8 为 2026-10-12 版整体状态，其中「单用户、无鉴权」等描述已被 §0 取代）
> 用途:让接手的人(或新的会话)不依赖聊天记录,就能了解项目现状、已做的决定、下一步怎么做。
> 代码层设计决策的完整记录在 `docs/ARCHITECTURE.md`(43 条,编号 20-43 属近两轮工作);整体回顾见 `docs/PROJECT_OVERVIEW.md`;快速上手见 `README.md`。
> 调查证据在 `.agents/tasks/improvement-plan.md`(已被 .gitignore 忽略,不在 git;丢失时以本文与 ARCHITECTURE 为准)。

---

## 平台资料和长文测评（2026-12-01）

本地应用新增五个平台的原文副本导入。YouTube、Reddit 和 X 的只读题录预览已实际请求。YouTube 样例使用发布者下载页的英文 SRT，26 段时间位置、原件下载与资料确认已验证。软件尚未取得平台内容读取授权，小红书和抖音以原链接与副本导入为入口。没有数据库迁移，继续沿用按账号和细分类隔离的资料暂存与备份。详见 [平台资料接入](PLATFORM_SOURCES.md)。

公开政策的五章实测复现了已确认整句混入其他章节。修复后，同一材料复测从 10 条串章降到 0 条，18 条预设原文全部保留。实施成效和部分结构缺口继续影响终稿资格。长文数据以临时库写入，原始输出在本地 `.agents/portfolio/`。详见 [长文测评](portfolio/LONGFORM.md)。

试用任务和测试稿已准备好。当前暂无参与者，尚没有真实用户操作数据。详见 [试用任务](portfolio/BETA_TRIAL.md)。

## 最新收口与资料获取（2026-10-25）

本轮剩余事项已完成实现、测试与当前公开资料样例的本人评审，详见 [剩余事项收口验收](acceptance/剩余事项收口验收-2026-10-25.md)，以下更早状态保留为历史。复杂层级不再一律拦截，已逐项检查标题来源、编号和过渡段。图表已实现真实 PNG 嵌入与当前资料的准确内容核对。参考文献逐处核对原话位置、书目及 DOI 等字段，不能用正确摘录授权无关论断。页面可编辑章节标题，并通过“检查来源与终稿”查看当前缺口及来源。编辑改动段落会移除旧引用依据。

本轮全量后端 557 项通过，最后书目字段及变量含义对应检查补充后定向 82 项通过。Ruff、前端渲染与四条实际登录态浏览器流程均通过。JUnit、实际 Word 编辑重开、PDF 渲染、本人评审记录和来源证据随验收报告交付。所有自动化均使用临时数据库。

Word 实机识别 9 个可编辑原生公式、1 张图和 1 个表格。修改公式后保存重开通过，求和、积分和矩阵已实际渲染核查。用户本人已在当前会话确认中国政府网真实资料样例评审通过，结论绑定该 Word/PDF 的哈希，仅适用于这份样例。证据位于 `docs/acceptance/evidence-completion-2026-10-25/`。旧 MathType 授权要求已由用户选择 Word 内置公式取代。知网本人登录和有权全文仍按用户 VPN 限制保留为暂缓范围，instsci 独立目录 doctor 再次通过。MCP、开放全文定位及原始 PDF、S2 限流明确替代、中文题录与开放 PDF、机构全流程均重新实测通过。新增依赖 `resvg-py==0.5.0`，没有真实数据库迁移或清库。

Word 原生公式变更已完成，详见 [实际交付与验证](acceptance/Word原生公式交付-2026-10-25.md)。全量后端 523 项通过，最后补充后的来源隔离和导出相关 31 项通过，Ruff 与前端渲染通过。实际 Word 编辑、保存、重开测试保留了全部 6 个原生公式及修改，未使用 computer use。

同日最新用户决定优先于以下 MathType 历史状态。用户明确改用 Word 内部公式编辑器，当前 DOCX 默认 `formula_format=word_native`，以 OMML 交付可编辑的行内和独立公式，无需 MathType 授权。MathType 已安装在 `D:/Program Files (x86)/MathType`，版本 7.12.3.470，但尚待授权启用，其历史格式继续保留为显式选项。已修复历史 OLE 的类标识、CompObj 及 MTEF 格式问题，新 Word 公式不经过该路径。Word 实机对象接口已识别 6 个原生公式，修改指数 2 为 3，保存重开后修改、数量和其余公式一致，全程未使用 computer use。公式来源和变量定义从当前授权已确认材料重查，不能以客户端通过标记升级终稿。新公式规则版本 `2026-10-25-word-native-v1`，未覆盖旧种子或私人提示词历史，没有数据库结构迁移。示例与证据在 `docs/acceptance/evidence-word-native-2026-10-25/`。知网按用户决定保留可启动状态，VPN、本人登录和全文权限未验证。

同日安装复核状态见 [MathType 安装与资料接入复核](acceptance/MathType安装与资料接入复核-2026-10-25.md)。MathType 7.12.3.470 官方安装包已实际下载，哈希与有效数字签名均核对通过，已成功启动实际安装器。安装器要求先关闭 Office/WPS，当前未完成安装与启用，不能标记 MathType 编辑验收完成。用户指定 admin 后，instsci 已打开该账号独立 CNKI 浏览器，等待本人认证，未把 LogicWriter 凭据用于知网。MCP、OpenAlex 定位与开放 PDF、S2 明确替代流程本次重新实测通过，相关回归 33 项通过。

同日接入追查更新优先于本段历史状态。paper-search-mcp 已在 `.local-tools/paper-search` 独立安装，实际完成 stdio 初始化、工具枚举、Crossref 检索与精确 DOI 查询，已接入知识库资料页面。Unpaywall DOI 定位改用 `open_access` 的 OpenAlex 接口，保留摘要、开放地址、许可和版本。真实登录态测试已取得 NumPy 论文的原始 arXiv PDF，66412 字符、1427 个来源位置，仍为待确认。已修正所选全文版本不能继承其他版本许可的问题。S2 匿名接口仍 429，检索会显式替代为 OpenAlex，页面不隐藏来源变化。instsci 的本地账号隔离启动器与两用户目录检查已通过，配套浏览器空白页启动通过，但尚需用户在本人目录登录，应用内不启动认证浏览器。MathType 已补查 32/64 位 COM，本机没有安装，结构检查报告改为 structure_verified，不能算应用编辑通过。最终全量后端 506 项通过，7 条依赖弃用提示，Ruff、前端渲染和真实页面接入测试通过。详见 [接入追查与修复](acceptance/资料接入追查与修复-2026-10-25.md)。

本段优先于下方 2026-10-24 的历史状态。执行报告见 [第一部分收口与 M1、M2 验收](acceptance/第一部分收口与M1-M2执行验收-2026-10-25.md)，操作和接口见 [资料获取说明](RESEARCH_SOURCES.md)。

已实际复现并修复未匹配内容仍算完整、无来源 AST 被算合规终稿、空细分类走旧自由生成三个问题。新写作、流式、后台任务、续写与修改都受当前授权知识库约束，历史任务仍可读取。受控正文不再被机械润色改成其他词句。后台任务现在传递细分类，缓存章节复用前重新核对来源。

终稿通过 `/api/v1/research/validate-document` 取得服务端当前稿件检查记录，DOCX 导出再验证所属用户、AST 与标题哈希，并重新读取已确认知识库。客户端映射和通过标记不能授权终稿。未核实槽、来源缺口、必要内容不足、图像占位、未核对产物与引用、复杂层级待检查或未完成公式验收都保留缺口，只能导出审阅稿。

M1 复用 `workspace_records` 的 `research_jobs`、`research_sources`、`kb_validation`，未另建库。知识库页面新增真实检索、获取、预览、选库、候选勾选确认、原句式填槽与来源展示。任务有数量上限、取消、部分成功、失败和检查点恢复，来源保留原始内容、哈希和版本。确认状态与现有知识库条目统一，未确认内容不能参与生成。

M2 已实测 Crossref 中文题录、OpenAlex 题录、中国政府网正文、中文开放 PDF 和 arXiv PDF。Semantic Scholar 本次返回 429。instsci 已检查本机能力，但应用用户独立认证和授权下载仍未接通，不复用默认共享 profile。Unpaywall 未配置邮箱，paper-search-mcp 未安装连接。只开放读取，不加入 M3、M4 社媒接入。

本轮最终全量后端 497 项通过，7 条依赖弃用提示；Ruff `app tests tools evals` 和前端渲染通过。真实登录态机构资料全流程通过。Word COM 已重新打开 TEST 排版文档核对全部预期段落及七类样式，通过；这不代表真实材料或 MathType 验收。MathType 实际探测未安装，材料所有者正式人工评审也未完成，不得宣称第一部分整体已正式验收。

M1 没有新增表迁移，未对真实用户库执行升级或恢复。本次一致性备份位于 `.agents/part2/pre-change.sqlite3`，完整性检查 ok。自动化和浏览器测试使用临时数据库，测试模块收集阶段也已隔离。完整来源内容、归属和关系随原有整库备份恢复。资料获取任务运行时同样阻止恢复。

## -1. 第一部分改造（2026-10-24，文体/细分类/知识库/提示词版本/交付格式）

依据 `docs/research/第一部分改造-执行Agent提示词-v1.0.md` 与 v0.4 候选完成。规则以 v0.4 为准。

**已实现**：

- 三文体九细分类 + 用户自建类别：官方目录落库（`official_catalog` 表，Alembic
  0005，种子来自 v0.4 应用内副本 `app/services/seed_data/official_prompts_v0_4.json`）；
  自建类别存 workspace_records（回收站/恢复/二次确认永久删除同款机制）。
  旧政策报告文体与旧任务原样保留可读；旧语料 domain 不能可靠映射时标待分配。
- 独立知识库：`knowledge_base.py`（kb_library/kb_item/kb_snapshot 三个
  workspace 集合），按细分类隔离；模板/词语/资料/规则/学习记录五类条目，
  自动提取与手工新增一律先待确认，确认入库递增库版本；回收站、快照、复制副本
  保留来源；备份恢复走整库 SQLite backup，天然覆盖。
- 提示词版本：`prompt_versions.py`——官方版本（genre/category/common_expression）
  + 用户个人副本（历史保留）+ 恢复默认/采用官方新版（独立操作、差异预览）+
  个人备份恢复。锁定层（事实策略、知识库表达约束、标题、结构、排版、公式、
  逐句来源、摘要）一律官方版本，用户副本不可绕过。
- 受控填槽：`kb_expression.py`——模板【槽位】回配核验；同义改写/换序/拆字/
  未填槽一律不进正文；逐句来源映射（模板原文、库与版本、来源文档与位置、
  槽值、词条来源）随稿交付（前端「来源映射」页签 + DOCX 审阅稿附表）。
  空库/缺模板/缺词 → 400 kb_gap（缺口清单），不转自由写作。
- 标点：所有文体禁破折号与分号（linter/修订器/重写器/导出一致）；政策报告与
  数字治理旧放行取消；数学减号与标识符上下文分号不机械替换。
- 摘要五项：abstract 成为 academic_paper 正式章节；缺项列缺口不补造、
  不自动追加防御性结尾。
- 标题/过渡段：标题与过渡段模板化（title/viral_title/institution_title/
  transition 五类 kind），`/api/v1/kb/title-candidates`、`/api/v1/kb/transition`
  逐条附来源；四级编号（1）（2）（3），导出侧识别 1.1 / 1.1.1 /（1）层级。
- Word 导出：七类强制样式（黑体二号一级居中、仿宋二三级、宋体小四正文
  Times New Roman、固定行距、首行缩进两字符、五号图表题）；图{章}-{序} 与
  表{章}-{序} 独立编号 +（见图x-y）交叉引用检查；`export_docx(mode="review"/"final")`。
  **实机验收通过**：`backend/tools/verify_docx_word.py` 用本机 Word COM 逐段
  读取字体/字号/加粗/行距/间距/对齐/缩进，与样式表逐项一致。
- 前端：顶栏三文体选择、写作页细分类与共用表达库选择、知识库页（库/条目/
  待确认/回收站/快照）、提示词页（副本/恢复默认/采用新版/差异/备份）、
  来源映射页签、审阅稿与合规终稿两种导出。

**三项遗留的收口（同日第二轮）**：

1. **MathType 公式嵌入已实现**：`services/mtef.py` 按 MathType 官方 MTEF v5
   规范把公式编码为原生格式，`services/mathtype_ole.py` 构造 OLE 复合文件
   （Equation Native + Ole + CompObj）与 WMF 预览，`docx_export` 把公式节点
   嵌入为真正的 Equation.DSMT4 OLE 对象（写入前逐条 MTEF 回读比对；不支持的
   结构保持待处理、final 拒绝）。核验：`tools/verify_mathtype_docx.py` 三层——
   olefile（OLE 结构 + MTEF 回读）、LibreOffice（DOCX→ODT 无损往返后逐对象
   重读）、Word COM（打开 + InlineShape 计数 + ProgID 标记核对）全部通过。
   **唯一未执行项**：双击在 MathType 应用中打开编辑——本机无 MathType，
   须在装有 MathType 的机器上人工复核（合规报告如实标注）。
2. **自动提取待确认已实现**：`services/kb_extraction.py` 从资料提取句式候选
   （数字/年份/引号名称/匿名指称掩码为槽位、骨架去重、被禁标点句不提取）与
   高频词候选（n-gram 频次 + 虚词过滤 + 子串冗余剔除），全部 pending、
   created_via=extraction、来源随条目；API `POST /api/v1/kb/extract`；
   知识库页「从资料自动提取候选」面板。
3. **人工评审工作流已建立**：槽值核查守卫（每个槽值标注 fact/word/unverified
   依据，unverified 句 status=needs_review 并入缺口清单、complete=False）；
   `tools/build_review_package.py` 生成评审包（审阅稿 DOCX + source_mapping +
   gaps + 十项核对单 + 签署表）；`docs/acceptance/第一部分-人工评审指引.md`。
   沙箱试点包见 `docs/acceptance/review-packages/2026-10-24-sandbox-pilot/`
   （材料与模板全部 TEST 标注；试点中模型因模板方向与事实不符主动拒填并报缺口）。
   **正式研究材料上的评审结论仍需材料所有者按指引执行并签署**。

---

## 0. 多人内测迭代（2026-10-24，三个阶段全部完成并验证）

2026-10-18 的本地工作空间迭代（工作台/资料库/任务/偏好/隐私/备份，见
`docs/PRODUCTION_READINESS.md`）已先作为基线提交（7c9ccdd）。本次在其上
实现多人内测能力，三个阶段各自独立提交：

### 阶段 1：鉴权与隔离（b06b1f1）

- **账号**：users/sessions 表；pbkdf2 口令散列、会话令牌只存 sha256 指纹；
  Cookie HttpOnly。首次启动引导管理员（密码来自 `LW_BOOTSTRAP_ADMIN_PASSWORD`
  或随机写入 `backend/data/bootstrap_admin.txt`——登录后应改密并删除）。
  管理员可建号/停用/重置密码/设每用户额度（`/api/v1/auth/*`）。
- **数据隔离**：workspace_records、corpus_sources/segments、feedback_events、
  correction_memory、llm_usage 增加 user_id 列（增量 ALTER，Alembic 0004）；
  仓储层强制按归属过滤（显式 all_users 才能跨用户）；用户上下文用
  contextvars 传播（`app/core/request_context.py`），任务线程显式建立归属。
  用户语料指纹改为按 (user_id, 文本) 作用域，跨用户同文不互斥。
- **存量迁移**：`auth_service.ensure_bootstrap()` 幂等——首次启动或恢复旧
  备份后把 user_id='' 的行认领给第一个管理员；语料指纹同步重算。**必须在
  recover_interruptions 之前调用**（main.py 启动顺序，曾踩坑）。
- **接口权限**：备份下载/恢复/诊断仅管理员；数据接口按归属（跨用户 404）；
  统一错误码补 401/403/429。
- **限额**：三桶滑动窗口限流（`app/core/rate_limit.py`，进程内存态）——
  api 600/分、write 30/分、auth 10/分（默认值按前端真实请求节奏标定过，
  曾因 240 太紧压垮浏览器测试）。每用户每日 token 额度（默认 5 万，
  用户级可覆盖）+ 全局兜底；`app/services/quota.py` 统一入口，用量按用户
  落库，`/system/usage` 带费用估算（单价未配置则只记 token）。
- **前端**：登录门（auth.js）、退出、管理员用户管理面板；401 统一处理
  （先复核再锁界面）。浏览器测试改为先登录；测试服务器播种 tester 账号。
- **测试**：test_auth_multiuser.py 20 项。llm_client 的限额检查移入 quota
  （DAILY_TOKEN_USAGE 变为全局合计口径）；/llm/status 增加 global_* 字段。

### 阶段 2：写作规则建议制 2.0（e1d66e3，规则清单见 `docs/WRITING_RULES.md`）

- **注册表**（`app/services/rule_registry.py`）：全部规则的 id/类别/范围/
  说明/优先级/建议属性/版本；`GET /rules` + `PUT /rules/{id}/enabled` 按用户
  启停；**事实、用户禁用词、skill 证据边界锁定不可停用**（API 拒绝 +
  suppressor 兜底，pack 的 ignore_rule_ids 同样压不住）。
- **建议制**：REPLACEMENTS 移除全部纯删除条目（仅词换词）；reviser 不再删
  禁用词/防御性限定/整句；rewriter 新增 proposed_changes（只建议不改动）。
  **红线：不删除词语或整句，不破坏语法、专业术语与研究边界。**
- **终稿重检查**：lint 永远对应对 final_text 重新执行的结果；初稿诊断保留
  在 draft_lint。响应契约（GenerateResponse/WriteResponse）与 SSE 契约同步
  扩展；`_FINAL_KEYS` 与 response_model 测试已更新。
- **基线变化（有意）**：golden 快照已重生成；`compare_with_original.py`
  自 2.0 起把 v0.1 lint 对齐到 draft_lint 比较（6 组 7 字段一致）。该工具
  现强制模板路径（曾有真实 .env 泄漏调用模型的事故，已加 Settings 覆盖）。
- 前端：规则面板（rules.js）、重写建议清单；220 条离线评测与人工评审表
  对应改版前行为，**需重新人工抽检**（见 BETA_MULTIUSER §5）。

### 阶段 3：部署运维（f3732f0，手册见 `deploy/README.md`）

- nginx TLS 样例（SSE 需 proxy_buffering off）、systemd 单元（单进程约束）、
  monitor.py 监测探针（退出码 0/1/2 已实测）、offsite_backup 脚本、
  recovery_drill.py 恢复演练（真实 backup/restore 代码路径，已通过）、
  rollback 脚本、load_test.py 并发压测。
- **任务队列决策：不引入**。8 并发用户零错误、16 用户下 8 槽闸门正确背压、
  无锁冲突；执行器 2→4 线程、闸门 4→8（MAX_ACTIVE_TASKS）。重审条件写在
  部署手册 §8。
- **真实库已实际升级**（本机 8010 验证后停止）：引导管理员已创建（凭据在
  bootstrap_admin.txt）、存量数据已认领、旧任务标记中断。⚠️ 教训：调试
  脚本曾因漏切临时库把测试账号写进真实库并错误认领数据——已手工纠正
  （归还归属、删测试账号、重启走正式引导）。任何触库脚本必须先 use_temp_db。

### 当前验证基线（替代 §3.3 的数字）

- pytest 415 项全绿；ruff 干净；前端渲染回归全绿；三套浏览器验收（登录态）
  按 CI 顺序全绿；迁移/恢复演练与并发压测记录见 docs/BETA_MULTIUSER.md §5。
- golden 快照与 compare_with_original 口径如上；evals/ 离线评测仍可跑
  （`run_eval.py --limit 30`，工具身份 __tools__）。

### 遗留问题（按优先级，2026-10-24 二次修复后更新）

1. ~~建议制改版后的成稿质量未做人工抽检~~ **已修复**：13 组样本用真实模型
   在新代码路径重跑并完成实现者评审（docs/acceptance/REAL_MODEL_REVIEW.md，
   v1 归档为 REAL_MODEL_REVIEW-v1-2026-10-18.md）。真实研究材料上的独立
   人工评审仍待用户安排。
2. ~~HTTPS/守护命令未实测~~ **本地实测完成**：TLS 直连（Secure Cookie/SSE/
   页面）与反代头场景通过（自签证书 deploy/certs/，gitignore）；看门狗
   冷启动与崩溃重拉循环通过；单实例锁强制单进程（`app/core/single_instance.py`，
   锁跟随数据库目录）。**仍待**：真实域名 Let's Encrypt、天级长测、Linux
   systemd 实测。
3. llm_writer 提示词的 skill 段与注册表 prompt 规则的对应关系靠人工同步；
4. 限流/会话为进程内存态（重启清零）——单进程约束已由单实例锁强制；
5. 中文实体事实核对、PII 检测能力不变（已知局限延续）。

### 事故记录与防线（2026-10-24）

- 事故一：compare_with_original.py 曾因读取真实 .env 意外调用付费 API。
  修复：比对/快照工具强制模板路径；验收工具显式 `--run` 授权且用量记在
  `acceptance` 工具身份下。
- 事故二：调试脚本漏切临时库，把测试账号写进真实库并错误认领数据。
  修复：`auth_service.ensure_test_user` 对真实库直接拒绝（有回归测试
  test_startup_guards.py）；真实库已核验（仅 admin 一个账号、无孤儿行，
  调试期 __tools__ 用量已归入管理员账下）。
- 脚本教训：触库脚本必须先 `db.use_temp_db()`；Windows PowerShell 5.1
  的 .ps1 含中文必须带 UTF-8 BOM（watchdog/rollback/offsite/launcher
  均已加 BOM 并通过解析检查）。

---

## 1. 项目是什么

LogicWriter 是本地运行的中文写作 agent。定位:**LLM 是写作者,规则引擎是编辑和质检**——LLM 负责起草/改写(按 pack 的章节任务与用户 facts 生成,违规自动反馈重写),规则引擎负责约束与验收(标点/句式/造词/防御性/章节逻辑/事实核对),模板稿仅作 LLM 不可用时的离线降级。

- 后端:FastAPI + SQLite,在 `backend/`;契约 `/api/v1/*`,统一错误格式 `{"error":{code,message,details?}}`。
- 前端:原生 HTML/JS/CSS,无构建,在 `frontend/`(ES modules 单入口;五张功能卡 + 右侧结果区;成稿编辑器为双模式,见决策 43)。**框架迁移明确暂不做**,重开条件与选型(Preact+Vite)已写死在决策 43。
- 启动:`run.bat`(或 backend 下 `uvicorn app.main:app --port 8000`);本地单用户,仅 127.0.0.1,无鉴权。
- LLM:厂商无关的调用壳已实施,**默认关闭**;OpenAI 兼容,`LW_LLM_*` 环境变量/.env 配置(模型 ID 必须显式配置)。**尚未用真实厂商 key 跑通过——这是下一步**(见 §3.4 与 §5)。

## 2. 已确定的决策

| # | 问题 | 决定 |
|---|---|---|
| 1 | 部署形态 | 本地单用户,仅监听 127.0.0.1,无鉴权,不暴露公网 |
| 2 | LLM | 必须接入,LLM 写作、规则引擎验收;模板稿为离线降级并显式标注 |
| 2a | LLM 形态 | 外部模型 API,接受文本外发;界面首次使用有外发确认 |
| 2b | 候选模型 | DeepSeek 或 GLM;壳已做好,用评测 harness 同批样例对比后定(**等用户提供 API key**) |
| 3 | 前端技术栈 | 迭代 3 编辑器已按原生方案落地(决策 43);迁移重开条件:富文本/选区保持需求,或第二个同等复杂度交互视图;届时选 Preact+Vite |
| 4 | 语料来源 | 多类型语料,每条必须带来源与授权(v2 schema 已落地 license 字段) |
| 5 | 导出 | Markdown/SVG/PNG/CSV/DOCX 全部已做(决策 33/41) |
| 6 | 近期 v0.1 一致性 | 纯中文与 6 组比对用例保持一致(已兑现,compare 工具持续守护) |
| 7 | 工程红线 | 不编造数据:输出数值/拉丁实体必须来自 facts,否则记疑似编造并进修复循环(已实施) |

**尚未决定**:最终选 DeepSeek 还是 GLM(等 API key,`tools/run_eval.py --use-llm` 对比);是否 Docker/Linux 常态化(CI 已有);评测的人工标注归属;government_doc 文体开放节奏。

## 3. 当前状态

### 3.1 版本控制

- master 分支,54 个提交(含本文同步),基线 `37fe934`,无远程仓库。git 身份按基线配置为仓库级 `LogicWriter CI <ci@localhost>`。
- 提交纪律:按缺陷/功能分项提交,不用 `git add .`;每项功能带测试。
- `.agents/` 与 `.zcode/` 被忽略或未跟踪,不在 git;`docs/HANDOFF.md` 本身已入库。

### 3.2 各迭代完成情况

- **迭代 0(止血)✅**:原调查缺陷全部修复带回归测试;CI(ruff+pytest+前端渲染测试);run.bat/文档对齐。
- **迭代 1 ✅**:LLM 壳(客户端/写作者/降级/状态端点/外发确认);v2 语料 schema + 迁移(golden 快照基线、`/api/v1` 契约、issue 七键位置信息、pack 章节写作要求、结构化日志)。
- **迭代 2 ✅**:修复循环+事实校验(决策 31);Provenance 真实归因(32);导出 Markdown(33);评测集 220 条+四维评分(34);response_model 契约化(35);前端重构一轮(36);FTS5 用户语料检索(37);单章流式输出(38)。
- **迭代 3 ✅(五块全部完成,2026-10-11/12,决策 39-43)**:
  - **反馈闭环第一块(39)**:词级 diff(`text_diff.word_diff` + `POST /api/v1/diff`,拉丁按词/中文按字,段带双方偏移);issue 采纳/驳回事件(`POST /api/v1/feedback`、`GET /api/v1/feedback/recent`——feedback_events 表的首个生产方,payload 含 issue 七键与摘录 excerpt);前端决策 UI(D 卡逐条采纳/驳回、F 卡 diff 视图与最近反馈)。
  - **用户纠错进提示词(40)**:`writer_profile.prompt_guidance()` 进 write/repair 提示词;空纠错历史时提示词逐字节不变(测试锁定);feedback_events 的提示词消费(驳回=误报信号)明确延后——数据稀疏且"驳回多就少管"会静默放行真问题。
  - **DOCX 导出(41)**:`docx_export.export_docx` 手拼最小 OOXML(zipfile+XML 三件套,零第三方依赖),`POST /api/v1/export/docx` 返回 base64 JSON;figure 降级为说明段并明说改用 Markdown。
  - **逐章流式(42)**:`POST /api/v1/write/stream` 事件契约(chapter_skipped/chapter_start/chapter_final/final),final 与同步 /write 响应全等(测试锁定);**「异步化路由」就此结案**——长链路全流式,async 客户端明确不做(重开条件见决策 42)。
  - **成稿编辑器(43)**:`editor.js` 双模式(批注高亮/纯文本编辑,避开 contenteditable);批注对当前文本调 `POST /api/v1/review` 锚定(生成时 lint 基于 draft,复用必然错位);机械类建议(删除类/标点替换)一键应用并自动重诊断刷新,采纳/驳回变灰绿;三者都记反馈事件。
- **迭代 4(远期)**:新文体 pack 化、微调(不建议)、性能与打包。

### 3.3 验证基线(新会话先跑一遍确认)

- `pytest`:**328 项全绿**。
- 前端渲染回归:`node frontend/tests/render.test.mjs`(**23 项全过**,真实 ES module import + main.js 冒烟导入 + SSE 帧解析/事件分发 + 诊断采纳/驳回 + diff 视图 + 逐章流式 + 编辑器批注与建议应用)。
- golden 快照(`backend/tests/golden/pipeline_snapshot.json`,pytest 内自动比对)+ `python tools/compare_with_original.py`(v0.1 保真,依赖本机 `[本机路径省略]`):**6 组用例、7 个字段完全一致**。
- 模板稿评测基线(60 条,LLM 关闭):规则合规 99.2 / 事实忠实 100 / 可读性 88.7 / 任务覆盖 3.8(覆盖低是真实信号——模板只串事实不做任务;LLM 稿经 pack 任务提示后应显著更高,这是选型对比的第一指标)。
- 快照或比对不一致时:确认为预期行为 → `python tools/update_golden.py` 再生成 → 提交说明写明原因。

### 3.4 LLM 接入状态(重要)

- 壳完整:配置(`LW_LLM_*`)、客户端(超时/指数退避/并发信号量/每日 token 限额/SSE)、写作者(提示词含 pack 目的与写作要求/逻辑任务/facts/语料示例/禁用表达/**用户纠错偏好**——决策 40)、失败显式降级(`draft_source`/`llm_error`)、`GET /api/v1/llm/status`、前端首次外发确认。
- **但尚未接真实厂商 key 跑通过**。启用:`backend/.env` 设 `LW_LLM_ENABLED=true`、`LW_LLM_MODEL=deepseek-chat`(或 `glm-4.6`)、`LW_LLM_PROVIDER=deepseek|glm`、`LW_LLM_API_KEY=...`。第一步:`run_eval.py --use-llm --limit 60` 小批量验证链路与用量,再全量 220 条对比完成选型(决策 2b 收尾)。
- 密钥只来自环境变量/.env(不入库、不写日志、不回显);.env 已 gitignore。

### 3.5 已知局限(写进代码与文档的)

中文实体无 NER 不做事实核对;评测的任务覆盖是词面代理;每日 token 限额是进程内计数,重启清零;**PII 检测/脱敏未做(启用 LLM 前建议补,§4 最后欠项)**;extract_terms 仍是标点/虚词切分而非真分词(检索质量上限,决策 37);编辑器批注不含事实核对类、无定位的 logic 类不进批注(决策 43);feedback_events 的提示词消费延后(决策 40);无鉴权/CORS。

## 4. 原调查缺陷清单(已全部解决,存档备查)

原第 4 节的 FE-01/TD-05/TD-06/FE-03/BE-01/BE-03/BE-04 已在迭代 0 修复,每项带回归测试;设计取舍见决策 20-23。能力缺口中:LLM(壳已接入)、policy_report 可用性、语料去重、文档数字均已解决;**仍未做**:PII 检测/脱敏(启用 LLM 前建议补)、无 CI 之外的日志采集。

## 5. 新会话第一步

1. **核对基线**(§3.3 四条命令全绿再动手)。
2. **下一步 = 真实 LLM 选型**(用户明确「LLM 最后做」,等提供 API key):
   - 先补 PII 提示/脱敏(§3.5/§4 欠项,外发文本前的最后一道防线);
   - 按 §3.4 配置 → `run_eval.py --use-llm --limit 60` 小批量 → 看修复循环真实表现与任务覆盖变化 → 全量 220 条对比 DeepSeek/GLM(决策 2b 收尾);
   - 选型时一并核对厂商数据留存/训练条款。
3. 或按用户节奏进迭代 4 / 编辑器增强(编辑器后续方向见决策 43 的迁移重开条件)。
4. 提交纪律同前:分项提交、不用 `git add .`、每项带测试、四项基线全绿才算完成。

## 6. 常用命令

```bash
# 测试(cwd=backend;注意:本机 Git Bash 下 pytest 摘要行可能不显示,以退出码为准)
./.venv/Scripts/python.exe -m pytest -q -p no:warnings
./.venv/Scripts/python.exe -m ruff check app tests tools evals
node ../frontend/tests/render.test.mjs          # 前端渲染回归

# 双基线
./.venv/Scripts/python.exe tools/compare_with_original.py   # 需本机 v0.1 zip
./.venv/Scripts/python.exe tools/update_golden.py           # 预期变化后再生成

# 评测(220 条;--use-llm 为选型对比口径)
./.venv/Scripts/python.exe tools/run_eval.py --limit 30
./.venv/Scripts/python.exe tools/run_eval.py --use-llm

# 迁移(已有旧库才需要;新库由启动时 init_db 自动建表)
./.venv/Scripts/python.exe -m alembic upgrade head

# 起服务(8765 在本机被占用;别用 8897 以免撞残留进程)
uvicorn app.main:app --port 8000
```

## 7. 风险(截至本文)

- **文本外发**:界面确认已做;**PII 提示/脱敏未做**(启用 LLM 前补);日志不记正文与密钥(有测试锁定);厂商数据留存/训练条款未核对(选型时一并做)。
- **LLM 编造**:数值/拉丁实体有白名单核对与修复循环兜底;中文实体之外的事实性错误无法自动发现(已知局限)。
- **规则误报率未验证**:评测 harness 已就位;`不是…而是` 等误伤合法论证的情况需在 LLM 稿上观察;feedback_events 积累真实采纳/驳回数据后再决定是否做规则权重(决策 40)。
- SQLite 当前规模无性能问题;FTS5 已就位(决策 37),**10 万段仍未实测**。
- 无障碍基线已落地;**读屏器实测与人工 WCAG 全量验证仍待**。
- 语料版权:每条语料必须带来源与授权字段,不满足不入库;法务要求未验证。
- 前端:框架迁移重开条件已写死(决策 43);前端复杂度继续上升时先对照该条件再决定。

## 8. 环境注意事项(含踩坑)

- Windows + Git Bash;Python venv 在 `backend/.venv`(3.13);依赖:运行时 `requirements.txt`(零第三方新增——DOCX 手拼 OOXML),开发 `requirements-dev.txt`。
- **Git Bash 的 MSYS 路径转换**:以 `/` 开头的命令参数会被当成 Windows 路径静默转换——用不含前导斜杠的模式或换写法;curl 传中文 JSON 会编码出错,用 httpx/python 测。
- pytest 摘要行在本机管道下可能不显示,**以退出码为准**。
- 测试经 `db.use_temp_db` 用临时库(conftest autouse);`import app.main` 会在导入时 `init_db()` 碰真实库(真实库已是 v2 schema + WAL)。
- `logging`:caplog 对 `propagate=False` 的 `logicwriter` 命名空间收不到记录,测试需直接挂 handler。
- `.env` 支持已启用(pydantic-settings,LW_ 前缀);不要提交 `.env`;alembic.ini 保持 ASCII。
- 修复循环/降级测试用 FakeClient(monkeypatch `llm_writer.get_client` 与 `pipeline.get_settings`),不要在测试里访问真实厂商服务。
- **浏览器验证的缓存坑**:uvicorn StaticFiles 不发 Cache-Control——**每轮前端改动验证都用新端口起 uvicorn**(新 origin 天然避开缓存),改完在旧端口刷新会误判「改了没生效」;基线截图约定存 `.agents/tasks/visual-baseline/`(不入 git)。
- 真实库(`data/logicwriter.db`)含走查产生的 7 条演示反馈事件(采纳/驳回),保留无妨(无清理端点);测试库隔离,互不影响。
- 编辑器/反馈的前端状态契约:事件载荷用 `accept`/`reject`,决策态样式类用 `accepted`/`rejected`(本会话曾因两者混用抓过一个真 bug,决策 43 有记录)。
