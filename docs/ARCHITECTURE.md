# 架构说明

> v0.2 按《LogicWriter 补充规划 v1.1》实施 Review + User Corpus；v0.3-v0.7 依同一规划实施 Rewrite / Genre Pack / Document AST / Academic Write / Artifact Engine；v1.0 完成 Artifact 挂载、policy_report 文体包与 Writer Profile。本文按版本补充对应的设计决策。

## 分层原则

LogicWriter 采用四层结构，依赖严格自上而下：

```
┌─────────────────────────────────────────────┐
│  api/          HTTP 路由：收发与封装          │
├─────────────────────────────────────────────┤
│  services/     业务逻辑：核心模块 + 编排      │
├─────────────────────────────────────────────┤
│  repositories/ 数据访问：data/ 与 SQLite 的   │
│                唯一入口                       │
├─────────────────────────────────────────────┤
│  core/         配置与规则常量：零依赖         │
└─────────────────────────────────────────────┘
        schemas/  横切：请求数据契约
```

## 各层职责

| 层 | 允许做 | 禁止做 |
|---|---|---|
| `api` | 解析请求、调用 service、返回响应 | 写任何业务逻辑、直接读文件 |
| `services` | 业务规则编排、调用 repository | 碰 `Path` / `open()` / `sqlite3` / 读 `data/` |
| `repositories` | 读写数据文件与数据库 | 包含业务判断 |
| `core` | 定义常量与路径 | import 任何上层模块 |
| `schemas` | 定义 Pydantic 模型与校验 | 写业务逻辑 |

## 关键设计决策

### 1. 为什么路径集中在 `core/config.py`

原版用 `StaticFiles(directory="app/static")` 这类相对路径，一旦从别的目录启动就找不到文件。现在所有路径从 `config.py` 按 `__file__` 推导，无论从哪个工作目录启动都能正确定位。

### 2. 为什么 `engine.py` 要拆开

原版 `engine.py` 把 5 个模块、7 个公开函数、8 个常量表塞在 113 行里。带来的问题：

- 改 Linter 规则会误伤语料检索
- 无法单独测试某个模块
- 常量与逻辑混在一起，改一个词要通读全文

拆分后每个文件单一职责，测试可按模块组织（`test_linter.py` 只测 Linter）。

### 3. 为什么 `negative_constraints` 要独立成文件

它逻辑上依赖 Linter 的检测函数，但业务上是独立的第四优先级规则。直接放在 Linter 里会让人误以为它只是拼写检查的一部分。独立成服务后，"用户禁止词优先级最高"这个产品决策在目录结构上就是可见的。

### 4. 为什么 `pipeline.py` 存在

原版的链路顺序写在路由函数的一行里：

```python
logic=plan(...); hits=retrieve(...); draft=draft_text(...)
```

改成七行嵌套调用后，任何一个步骤要调整签名都要改路由。抽到 `pipeline.py` 后，路由回到一行调用，链路顺序可以单独阅读、单独测试。

### 5. 前端为什么拆三个 JS 文件

原版把 CSS 和 JS 全部内联在单个 HTML 里，JS 又是一行超长压缩代码。拆分后：

- `api.js` 是唯一 `fetch` 出口，错误处理集中一处
- `render.js` 纯函数，不发请求，可独立调试
- `main.js` 只做事件绑定与流程编排

同时给渲染内容补了 HTML 转义，原版把语料内容直接拼进 `innerHTML`，存在注入风险。

## v0.2 设计决策（按补充规划）

### 6. 用户语料为什么并入 `retrieve` 而不是单独一条链路

补充规划第七章的优先级链（用户语料 > 领域论文 > … > 自由生成）作用在同一个「表达候选」集合上，分成两条链会让 provenance 无法统一计算。实现上：`retrieve(domain, section, query_terms)` 先给内置语料打分，再把用户片段按「关键词命中数」加分后并入同一个排序。基础分 `USER_BASE_SCORE=12` 保证相关用户表达压过普通内置语料，但零命中的用户片段不会霸榜。

### 7. 无用户语料时为什么保持 v0.1 的 provenance 公式

`provenance()` 在用户命中为 0 时沿用 55/35 旧权重，保证 `tools/compare_with_original.py` 的 v0.1 基线验证持续有效；有用户命中时切换为 User 40 / Domain 35 / General 25。两条路径都有测试覆盖。

### 8. Logic Checker 的规则从哪来

直接来自补充规划第四章 Section Pack 表格的「限制行为」列，落到可正则检测的规则（如：结果章节禁止扩展到局限、方法章节禁止提前报告结果、文献综述禁止「国内外」分类）。语义级检查（如「泛泛而谈」）无法正则化，留待 v0.4 Genre Pack。

### 9. Artifact Request 为什么只记录不生成

补充规划第十章第 5 条与第十二章明确：v0.2 不自动生成，且无真实数据时禁止编造数值。所以 `artifact_request.py` 只输出 `{type, intent, data_required, status: request_only}`，不携带任何数据。

### 10. SQLite 为什么放在 repositories 层

与 `data/` 文件同等对待：只有 repository 允许 `import sqlite3`，服务层通过 `user_corpus_repository` / `correction_memory_repository` 读写。连接为短连接上下文（`db.py`），测试通过 `db.use_temp_db()` 切换到临时库，不污染 `backend/data/`。

## 扩展指引

### 新增一个章节类型

改 `core/constants.py` 四处：`SECTION_LOGIC`、`SECTION_FUNCTION`、需要时加 `SECTION_LOGIC_RULES`，再到 `services/drafter.py` 加分支。前端 `index.html` 的 `<select>` 加 `<option>`。不需要动其他文件。

### 开放一个新文体（v0.4 Genre Pack 方向）

在 `core/constants.py` 的 `DOCUMENT_TYPES` 中把 `status` 改为 `open`，再实现该文体的结构配置。v0.2 的 schema 校验会自动放行。

### 接入 LLM（迭代 1，壳已实施）

定位（2026-10-10 修订）：**LLM 是写作者，规则引擎是编辑和质检**。`services/llm_client.py`（OpenAI 兼容、厂商无关、`LW_LLM_*` 配置）与 `services/llm_writer.py` 已接入 `pipeline.py` 的 `drafter.draft_text` 原调用点；LLM 生成结果继续走 linter → logic_checker → reviser，不得绕过；LLM 不可用或超时回退模板稿并在返回中标注来源（`draft_source` / `llm_error`）。保持 Planner 在前、Linter 在后的约束顺序。设计与验收见决策 24 与 `docs/HANDOFF.md` 第 6.1 节；多轮修复循环、事实校验、流式到前端属迭代 2。

### 接入真实语料

只需扩展 `data/corpus.json` 并保留 `source` 字段以支持溯源。检索逻辑在 `services/language_engine.py`。

### Artifact Engine（v0.7 方向）

新增 `services/table_renderer.py` 等引擎，在 `pipeline.py` 中把 `artifact_requests` 从 request_only 切换为渲染产物；数据必须来自用户上传或真实实验结果。

## v0.3-v0.7 设计决策（按补充规划）

### 11. Rewriter 为什么「只做机械修改」

补充规划第九章要求 Rewrite 遵循「最小必要修改」。实现上把修改分成两档：机械安全档（替换表、标点纪律、Markdown 清理、负面词、防御性限定）自动执行并逐条记录；语义档（章节逻辑、AI 对照句式如「不是A而是B」）只进 `remaining` 报告、绝不硬改。goals 参数可把执行范围限制在六类之内，logic 类在任何 goals 组合下都不会被自动修改。

### 12. 替换表与防御性限定重叠怎么办

「在当前口径下」等两个条目同时出现在 `REPLACEMENTS` 与 `DEFENSIVE_PATTERNS`。为避免一次修改被记录两次，`_apply_replacements` 跳过属于 `DEFENSIVE_PATTERNS` 的键（类别标注见 `REPLACEMENT_CATEGORY`），统一交给 `_apply_defensive` 处理。删除产生的标点残留（行首悬空逗号、「。，」）由 `_cleanup` 统一清理，不单独记为修改。

### 13. Genre Pack 为什么是 JSON 配置而不是代码分支

补充规划第三章：文体差异 = 一组显式约束与默认结构。`data/genre_packs/academic_paper.json` 承载 structure / sections（discourse_function、logic_tasks、forbidden_patterns）/ language / artifacts / citation 六个字段；planner、linter、logic_checker 优先读 pack，pack 缺失该字段时回落内置常量。`test_pack_matches_builtin_constants` 锁定「academic pack 内容 == 内置常量」，这是 v0.1 基线不回归的前提。新增文体 = 新增 JSON 文件 + 在 `DOCUMENT_TYPES` 把状态改为 open。

### 14. Document AST 为什么只解析不生成

AST 的输入是「已经写好的成稿」（各章节文本 + 参考文献列表），服务只做两件事：结构化（章节按 pack 结构排序、段落切分、引用标记提取）与一致性校验（unknown_section / undefined_citation / unused_citation）。结构问题是「报告」而非「中断」——返回 `(doc, problems)` 由调用方决定呈现方式，与 Rewriter 对 logic 类的处理一致。table / figure / formula 节点类型在 v0.5 预留，v0.7 由 Artifact Engine 按请求单独渲染。

### 15. Academic Write 为什么逐章生成而不一次成文

补充规划第六章明确不做一次性生成整篇长论文。`academic_writer.run_write` 把 `{章节: 材料}` 逐章送入 `pipeline.run_section_chain`（从 `run_pipeline` 抽取的单章链路，`/api/generate` 行为不变），各章成稿再组装为 AST。不在文体结构中的章节直接跳过并写入 `skipped_sections`，不做猜测性扩写；AST 只表示实际写出的文档，因此 problems 不重复报告被跳过的章节。

### 16. Artifact Engine 的三条红线如何落地

补充规划第十二章：不让模型无真实数据编造。落地方式：表格在 rows 为空时直接抛错（拒绝生成伪表），列数不匹配逐行报告 `column_mismatch` 且整表 `valid=false`；柱状图的类别与数值必须一一对应且全部可解析为数字，否则抛错，SVG 由服务端直接拼接产出（零第三方绘图依赖），用户文本经 XML 转义；公式校验提取拉丁符号、排除常见函数名，报告 undefined_symbol / unused_definition / inconsistent_definition / invalid_symbol。装饰性插图不做。

## v1.0 设计决策（稳定版 Document Agent）

### 17. Artifact 挂载为什么是「显式指定位置」而不是自动插入

补充规划第十二章红线「不自动插无必要 Artifact」。`build_ast` 新增可选 `artifacts` 参数，每条 `{kind, label, section, after_paragraph, artifact}` 由调用方（先经 `/api/artifacts/*` 用真实数据渲染）指定挂载章节与段落位置；服务只做校验与插入，不做任何「看起来该有图」的猜测。一致性检查只延伸「报告」：正文提到 表N/图N/式N 却没有挂载 → missing_artifact_reference，挂载后正文从未引用 → unreferenced_artifact（与 undefined/unused_citation 同构），另有 duplicate_artifact_label / artifact_position_invalid / artifact_unknown_section；位置越界兜底放到章节末尾并报告，不中断。不传 artifacts 时行为与 v0.5 完全一致——正文里出现「表1」也不会触发检查，既有测试全部保留。

### 18. policy_report pack 为什么敢改 Linter

v0.4 的 Linter 只在 neologism 上消费 pack，`allow_semicolon` 配置实际未被读取（学术 pack 恰好也禁分号，掩盖了这一点）。policy_report 的公文并行项惯例需要分号，因此 v1.0 让 `allow_em_dash` / `allow_semicolon` 真正驱动 `_check_punctuation` 与风险分计算：language_rules 为 None 时默认全禁（v0.1 基线不变），academic pack 与内置行为一致，policy pack 放行分号且分号不计风险。`language_rules` 缺字段时按禁处理，两个 pack 与基线路径均有测试锁定。可疑词表也按文体分化：口径、冻结属于政策话语，不在 policy pack 词表内。

### 19. Writer Profile 为什么只对个人语料降权

Correction Memory 已持久化每次人工修改，v1.0 把「用户删除过的词」聚合为 disliked_patterns（按次数倒序），在 `language_engine.retrieve` 中对用户语料片段按 删除次数 × WRITER_PROFILE_PENALTY_PER_HIT 降权——用户反复删掉的词不应再从自己的历史表达里被检索出来。只作用于用户片段是刻意的：内置语料的风险词已由 Linter 按规则处理，若对内置语料同样降权，v0.1 基线比对会随纠错记录的累计而漂移。无纠错记录时 Profile 为空、惩罚为 0，检索行为与 v0.7 完全一致；`GET /api/profile` 返回显式摘要供前端展示与后续扩展（如参与 Rewriter 排序）。

## 迭代 0 设计决策（2026-10-10 止血）

### 20. 请求校验的分层：schema 管规模，服务红线管语义，路由统一转 400

schema 层（422）负责结构与规模上限（文本长度、篇数、行数、条数），服务层的红线违反（无数据不渲染、列数不一致、负值、公式为空、引用条目非法等 `ValueError`）由路由统一转 400 并透出可读 detail。**例外**：NaN/无穷大不在 schema 层拒绝——FastAPI 序列化校验错误的 `input_value` 遇到非有限浮点会自身 500，因此由 Artifact Engine 的 `isfinite` 检查兜成 400。

### 21. 未知章节：写作类接口显式 422，AST 类接口保持「报告不中断」

`/api/generate`、`/api/review`、`/api/rewrite` 校验章节属于当前文体的 pack 结构，未知章节返回 422 并列出可用章节（原先静默回落到默认章节/空规则）。`/api/ast/build` 与 `/api/write` 仍按设计把 unknown_section 作为「报告」返回——它们的输入是任意成稿，报告而非中断是 Document AST 的既有约定。

### 22. 空白处理：中文两侧删，拉丁之间折叠

`reviser` 不再把所有空白直接删除。中文（含全角标点）两侧的空白照删（与 v0.1 一致），拉丁字母/数字之间的空白折叠为单个空格，修复「GDPgrew5.2percent」类粘连。代价：英文数字混排文本的输出与 v0.1 不同（已接受的决策），纯中文输出与 6 组基线比对用例不变。

### 23. 标点纪律由 Genre Pack 驱动，三处口径对齐

`allow_semicolon` / `allow_em_dash` 此前只有 Linter 消费，reviser 与 rewriter 无条件改写分号，导致政策报告「Review 报 0 问题、Rewrite 仍把；改成。」。现在 reviser.revise 与 rewriter 的 `_apply_punctuation` 都接受 pack 的 language 规则，pipeline 重算 risk_score 时也传 language_rules（原先漏传），三处与 Review 口径一致。language_rules 为 None 时全部按禁止处理，v0.1 基线不变。

## 迭代 1 设计决策（2026-10-10，LLM 壳）

### 24. LLM 壳：协议化客户端、显式降级、模型名不写死

`llm_client.py` 定义 `LLMClient` 协议（`complete(messages, *, max_tokens, temperature, stream) -> LLMResult`），`HttpxLLMClient` 为默认实现，测试可用假客户端或 `httpx.MockTransport` 整体替换（`llm_writer.get_client` 是唯一的注入点）。关键取舍：

- **厂商差异收敛到一张表**：`PROVIDER_DEFAULT_BASE_URL` 只存 DeepSeek / GLM 的官方默认地址（2026-10 按官方文档核对，均为 OpenAI 兼容 `/chat/completions`）；**模型 ID 一律不写死**，`LW_LLM_MODEL` 必须显式配置——硬编码型号名称必然过期，换厂商只改环境变量；
- **降级必须显式**：未启用→模板稿；启用但失败（超时/限流/鉴权/超限/未配置完整/空响应）→ 模板稿 + `llm_error.code`，pipeline 把 `draft_source` 与 `llm_error` 一并返回前端，绝不静默降级；
- **错误统一为 `LLMError(code)`**：超时/限流/网络错误按指数退避重试（仅这几类与 5xx），401/403 立即失败，异常信息只含固定文案与状态码——厂商原始响应和密钥不进异常与日志（有测试锁定）；
- **配额与并发在客户端内**：信号量限并发；每日 token 用量为进程内计数器（重启清零，壳阶段的已知局限，持久化随迭代 1 schema 一起做）；超过当日上限在发请求前拒绝（`quota_exceeded`）；
- **提示词最小版**：system 只讲「只用 facts、不得编造、输出纯文本」；user 组装主题、章节逻辑任务、facts、语料示例（前 5 条）、禁用表达（pack forbidden_patterns 说明 + 可疑词表 + 用户负面条件）。质量打磨属迭代 2。

### 25. v2 语料 schema：来源与切片分离，init_db 与迁移终态一致

迭代 1 按 HANDOFF 第 5 节重建语料存储：`corpus_sources`（title / source_type / domain / license，来源与授权在这里）与 `corpus_segments`（text + text_hash 全局唯一 + genre / section / quality_score）。要点：

- **去重落在库上**：切片指纹 = strip 后 sha256，UNIQUE 约束 + `INSERT OR IGNORE`，跨上传、跨来源重复都不入库；一条来源的切片全部重复时来源也不保留；
- **quality_score 可空**：不再写人造频次/质量值（v0.1 演示字段的教训），留待评测体系填充；
- **feedback_events 只建表与仓储**，事件的产生方在迭代 3 反馈闭环接入；
- **两套建表路径，一个终态**：新库与测试库走 `init_db()`（CREATE IF NOT EXISTS，运行时零 Alembic 依赖）；旧库走 `python -m alembic upgrade head`（0001 迁移：按 (title, domain) 归并来源、去重搬迁、下线旧表）。测试用规范化签名（PRAGMA table_info + index_list，排除 alembic_version）锁定两者终态一致；
- **连接参数**：每连接 `PRAGMA foreign_keys=ON` 与 `busy_timeout=5000`；WAL 是库文件级设置，init_db 设置一次。alembic 本身只进 requirements-dev，运行时不引入 SQLAlchemy。

### 26. golden 快照：把「行为基线」从本机 zip 里解出来

`compare_with_original.py` 依赖单台机器上的 v0.1 zip，换环境即失效。golden 快照（`tests/golden/pipeline_snapshot.json`）锁定**当前**链路的确定性输出：9 组 pipeline 用例（6 组与 v0.1 对比用例相同 + 2 组 policy_report + 边界用例）与 2 组 Rewrite 用例，逐字段相等断言。规则：快照构建强制 LLM 关闭（与本机 `LW_LLM_*` 配置无关）；行为变化确认为预期后用 `tools/update_golden.py` 再生成，diff 进 git 可审查。zip 比对脚本保留，继续守护 v0.1 保真这一层。

## 迭代 1 收尾设计决策（2026-10-11）

### 27. /api/v1 契约与统一错误格式

业务端点全部挂到 `/api/v1` 前缀（`/api/health` 与页面路由不版本化），旧路径 404——前端 `api.js` 是唯一 fetch 出口，同步成本为一次文件改写。错误统一为 `{"error": {"code", "message", "details?"}}`：HTTPException 按状态码映射 code；校验错误的 details 只保留 loc/msg/type，**不带 input_value**——既不回显用户内容，也避开非有限浮点进响应体的序列化陷阱（决策 20 的姊妹教训）。响应模型（pydantic response_model）暂缓：复杂响应（generate 全链路）先由 golden 快照锁定，等迭代 2 前端统一请求层重构时一次性建模，避免现在建了马上又改。

### 28. issue 位置信息：rule_id 跨进程稳定、start/end 相对传入文本

六类 issue 统一携带 `rule_id` / `start` / `end` / `suggestion`——迭代 3 编辑器的逐条接受/拒绝以此为键。要点：rule_id 必须跨进程稳定，一律用 hashlib 短指纹或稳定词表（AI_PATTERNS 加了显式 id），不用内置 `hash()`（每次启动加盐变化）；logic 类 id 为 `logic:{section}:{指纹}`；start/end 是字符偏移、相对传入 lint 的 text（调用方 strip 后即以 strip 后文本为基准），定位不到为 null；suggestion 只在能机械给出时给出（如「分号改为句号」「删除『在当前口径下』」），logic 类只报告恒为 null。v0.1 保真比较不受影响：compare 工具对 lint 字段归一化（risk/counts/诊断文案），位置信息属新增能力。

### 29. 章节写作要求进 pack，前端按 pack 渲染章节

两个 pack 的每个章节补 `label`（中文显示名）/ `purpose`（本章目的）/ `writing_prompt`（写作要求），llm_writer 提示词按「章节显示名 → 目的 → 写作要求 → 逻辑任务 → facts → 语料示例 → 禁用表达」组装。「扩展 = 加 pack 文件」从此自洽：新文体把写作要求写进 pack 即获得同等提示词质量；pack 缺字段由测试在测试期暴露。前端三个章节下拉按 `/api/v1/genres/{type}` 的 structure 渲染（label 来自 pack、原选中保留、拉取失败回落内置学术选项），policy_report 不再被前端写死的学术六章挡住。

### 30. 结构化日志：单行 JSON、只含元数据

`logicwriter` 命名空间经 `JsonFormatter` 输出单行 JSON，extra 字段平铺顶层；`setup_logging()` 幂等、`propagate=False` 避免与 uvicorn 重复输出。LLM 日志只有事件字段（llm_complete：model/stream/latency_ms/prompt_tokens/completion_tokens；llm_error：code/status/attempt；llm_fallback：code），正文与密钥永不落日志（测试锁定，含「日志字段里也不出现」的断言）。

## 迭代 2 设计决策（2026-10-11 起）

### 31. 诊断反馈修复循环 + 事实校验：不隐瞒是底线

- **fact_checker**：输出中的数值与拉丁实体必须来自 facts/topic 白名单，否则记 fabrication issue（数值 error、实体 warning，带位置与建议）。两个关键取舍：数值**按值比对**而非子串——「0.87」是「0.872」的子串，但四舍五入过的数同样是编造；支持 3,264 分组写法归一。中文实体无 NER 暂不检查（已知局限），只查全大写/含数字的拉丁词以控制误报。
- **修复循环在 pipeline 层**（编排归编排层，服务不互相调用）：模型稿经 lint + fact check 后若仍有可修复类型（句式/防御性/造词/负面词/疑似编造/章节逻辑），把诊断 message+suggestion 作为反馈调 `repair_draft` 重写，上限 `LW_LLM_MAX_REPAIR_ROUNDS`（默认 2，0 = 只报告）。标点/格式不触发 LLM 修复——那是 reviser 的机械职责，避免双改。
- **不隐瞒是底线**：修复失败（LLMError/空响应）保留当前稿并把原因写进 `llm_error`；轮数用尽保留当前稿，剩余问题原样进入 lint 报告。响应新增 `repair_rounds`（模板稿恒 0，不进入循环）。

### 32. Provenance 真实归因：字符级覆盖，用户语料优先

v0.1-v1.x 的 Corpus Scope 是按命中条数估算的固定份额（55/35 与 40/35/25）——数字与成稿内容无关，属于演示值。迭代 2 改为真实归因：语料片段（≥4 字，防碎片误归因）在成稿中真实出现，其覆盖字符计入所属层；同一字符被多层命中时归优先级最高的层（用户 > 领域 > 通用）；未覆盖字符计自由生成；四层一起用最大余数法取整，总和恒为 100。归因对象是 reviser 之后的 final_text——用户实际看到的文本。v0.1 保真比较对 provenance 字段按设计变更跳过（与 lint 位置信息同理），由 golden 快照与专项测试守护。
### 33. 导出：AST 是唯一真相源，重活在后端、轻活在客户端


Markdown 导出以 Document AST 为唯一输入（`to_markdown` 纯函数 + `POST /api/v1/export/markdown`）：表格转 Markdown 表（竖线转义、列数不齐补空）、图内联 base64 SVG（可离线渲染）、公式带符号表、参考文献在文末、章节标题取 pack 的 label。CSV / SVG / PNG 不设后端端点——前端已持有产物数据（headers/rows/svg），CSV 序列化与 SVG 栅格化（canvas 2x）在客户端完成即可，避免为下载再走一次网络。文件名一律取产物标题并过滤非法字符。DOCX 仍留迭代 3。
### 34. 评测集与四维机械评分：报告而非门禁

评测集（`evals/cases.jsonl`，220 条）由种子内容确定性组合生成（材料种子手工撰写，主题/负面条件按固定步长轮转），生成器入库、diff 可审。四个评分维度全部机械化，CI 可复现：逻辑任务覆盖（成稿与章节 logic_tasks 的字符二元组重合率——**词面代理**，衡量词汇呼应程度，不能判定语义完成，语义裁判属后续迭代）、事实忠实（疑似编造每条扣 20）、规则合规（lint issue 每条扣 10）、可读性（句长均值/超长句/重复句）。composite 按 0.30/0.25/0.25/0.20 加权。

运行器默认 LLM 关闭（确定性基线，报告可复现），`--use-llm` 跟随配置调用模型——这就是模型选型对比（DeepSeek vs GLM）的口径。报告只落盘不设门禁：LLM 输出不稳定，质量变化由人工对照历史报告与抽样判断。模板稿基线读数（60 条）：合规 99.2 / 忠实 100 / 可读 88.7 / 任务覆盖 3.8——覆盖低是真实信号（模板只串事实不做任务），LLM 稿经 pack 任务提示后应显著更高，这正是选型要看的东西。

### 35. response_model 契约化：锁定既有响应形状，而非重新设计

18 个 `/api/v1` 端点全部补上 pydantic response_model（`schemas/responses.py`），目标是**把 service 层实际产出固化为显式契约**，防止回归与意外字段漂移，而不是重新设计响应。策略：逐键对应当前产出，前端消费的键全部声明（漏声明会被静默过滤）；异构结构（AST 节点、problems 明细）务实透传 `dict[str, Any]`，全量 AST 类型化留待编辑器迭代；`corpus_hits` 内置/用户语料键不齐用 Optional 建模；不设 `extra="forbid"`——service 新增键被过滤而不是 500。两个例外语义：`/generate`、`/write`、`/llm/status` 启用 `response_model_exclude_none=True`，保住「LLM 失败原因 llm_error / config_hint 在成功或禁用时键缺席」（有测试锁定该语义，null 也算破坏）。`main.py` 补 `ResponseValidationError` 兜底 handler：响应契约被内部破坏时仍返回统一错误格式（code=response_invalid），不留裸 500 纯文本。`test_response_models.py` 锁定：全端点顶层键集合、全路由必须声明 response_model、OpenAPI 含响应模型。

### 36. 前端重构一轮：ES modules + 加载/错误态 + 无障碍基线

「四工作区」实为单页四卡片（1 个 HTML + 3 个 JS）。本轮把三者改为 ES module，入口收敛为单个 `<script type="module">`（自带 defer 语义，初始化直接调用，不再挂 DOMContentLoaded）；17 处 inline onclick 全部移除，事件集中在 main.js 注册——modules 与 inline onclick 不兼容（模块作用域不泄漏全局），必须同一提交原子完成。渲染测试加载器从 `node:vm` 换成真实 import（globalThis.document 桩），并给 main.js 加冒烟导入（校验绑定目标 id 存在——浏览器走查曾据此抓到 import 清单漏 `showResult` 的运行时错误，vm 加载抓不到）。加载态：`withBusy` 统一包异步动作（禁用 + aria-busy + 「处理中…」），长操作在结果区先给 `renderPending` 占位；三处静默 catch 改为就地弱化提示。无障碍基线：label for 关联、卡片标题语义化 h2/h3（CSS 对齐原视觉）、main/header landmark、Artifact 三 tab 完整 WAI-ARIA（roving tabindex + 方向键）、role=alert / aria-live、`:focus-visible`。**验收方法固定下来**：重构前先截基线截图集（初始页三段 + 各功能结果态），每轮改完同参数重截对比——本轮靠它抓到两个真问题（profile 信封 bug 显示「undefined 次纠错」、替换脚本引入的 U+0001 控制字符多渲染一个行盒）。框架迁移仍以编辑器需求为触发（决策 3）。已知环境坑：uvicorn StaticFiles 不发 Cache-Control，浏览器会话内可能用缓存的旧 JS/CSS——改完代码验证时换端口或硬刷，否则会误判「改了没生效」。

### 37. FTS5 用户语料检索：候选下沉索引，评分语义零变化

个人语料检索从「全量加载 + Python 子串计数」升级为 FTS5 候选生成，但**评分/排序/降权语义逐字保持**：`USER_BASE_SCORE + USER_KEYWORD_SCORE×overlap`、disliked 罚分、同分按 id 倒序全部留在服务层，FTS 只负责把候选从全表缩到命中集——这使存量排序类测试一行不改，也保留了 Writer Profile 降权在 Python 侧的简单实现。结构：`corpus_segments_fts` 为**外部内容表**（content=corpus_segments，零文本冗余），trigram tokenizer（实测 SQLite ≥3.34，本项目 3.53），三个触发器按官方模式同步（级联删除会触发 DELETE 触发器，`clear_segments` 再加 delete-all 兜底保证无幽灵条目）。查询路径的关键约束是 `extract_terms` 产出 **2-6 字**片段而 trigram MATCH 只支持 ≥3 字符——≥3 字词走一条引号转义的 OR 短语 MATCH（短语=子串命中），2 字词走参数化 LIKE（ESCAPE 转义，<3 字符 pattern 无索引优化、退化为内容表扫描，与旧实现同复杂度但只发生在候选层）；两组候选按 id 合并去重后再精确计 overlap。**实测教训**：回填禁用「INSERT..SELECT + WHERE id NOT IN (SELECT rowid FROM fts)」——在 INSERT 的 SELECT 里读目标 FTS 表自身会让词索引静默损坏（rowid 在、词不在，MATCH 恒空）；回填一律用官方 `rebuild` 命令，init_db 以计数差门控跳过健康库的重复重建。降级链与 LLM 模板稿同哲学：trigram 不可用或索引初始化失败时跳过建表/自愈删表并记结构化日志，检索层探测 FTS 表不存在即回退原全量扫描，应用不因可选索引而不可启动。已知边界：domain 仍不参与过滤（旧行为，后续可选项）；内置语料在 JSON 内存中不索引化；未做真正的中文分词（extract_terms 语义不变，这是检索质量的上限，属后续迭代）。

### 38. 流式输出：SSE 事件契约，draft 分片按修复轮数门控

`POST /api/v1/generate/stream`（SSE，text/event-stream）替代前端对 `/generate` 的同步调用。事件序列：`plan`（前置阶段：logic_plan/discourse_function/corpus_hits，先到先渲染 A/B 卡）→ `draft_start` → `draft_delta…`（仅流式分支）→ `final`（与 GenerateResponse 契约同键的完整结果，前端以它整体重渲染全部卡片）；`error` 事件携带统一错误格式，流开始前的校验错误（未知章节等）仍走普通 422 JSON。管线把 run_section_chain 拆为 `_plan_and_retrieve` 与 `_finalize_section`（修复循环与组装），同步路径组合二者行为不变（golden 守护），`stream_section_chain` 在此之上产出事件。**关键门控**：draft 分片仅在 `llm_enabled` 且 `llm_max_repair_rounds == 0` 时下发——修复循环可能整体替换文本，流式半截稿会误导；其余配置退化为 plan + final 两个事件，链路内部与同步路径完全一致。分片的中途失败不可重放（重放会重复已发内容），故客户端重试只覆盖首个分片之前；LLMError（前/中）按 write_draft 同款契约回退模板稿并在 final 里带 llm_error——已发出的半截分片由 final 整体覆盖，不隐瞒。llm_writer/llm_client 的同步与流式并存：/generate 与 run_section_chain（含 Academic Write 逐章）继续走同步路径。已知边界：Academic Write 逐章流式、Review/Rewrite 流式属后续；流式期间消费的 token 与同步一致（stream_options include_usage）。

## 迭代 3 设计决策（2026-10-11 起）

### 39. 反馈闭环第一块：采纳/驳回只记录不改稿，diff 放后端

- **采纳/驳回是「判断记录」而非「修改指令」**：lint 的 start/end 基于 draft，而 final_text 是 reviser 机械改写后的文本（负面词、防御性短语已被删掉），按偏移自动应用 suggestion 会错位——「把建议落到文本上」属编辑器内联批注项（届时迁前端框架、以 final_text 重新锚定）。`POST /api/v1/feedback` 是 feedback_events 表（迭代 1 建表）的首个生产方：event_type 固定 issue_accepted / issue_rejected，payload 携带 issue 七键 + 前端从 draft 按 issue 偏移截取的 excerpt（供将来偏移漂移时重新锚定），None 键不入库；section/document_type 是自由标注、不做文体白名单——事件是历史记录，未来文体开放不应被它卡住。
- **diff 放后端**（决策 33 同哲学：重活在后端、单一实现 pytest 可测）：`text_diff.word_diff` 分词为「空白串 / 拉丁词 / 单字符（含 CJK）」三类 token，拉丁按词、中文按字；difflib 的 replace 标签天然是「删除+新增」合并形态，与 Rewrite 清单的 from/to 对齐（实测 get_opcodes 不会产出相邻 delete+insert，无需再合并）。每段携带双方文本与起止字符偏移——偏移不只服务本次渲染，供编辑器项做位置锚定。对比基准是 final_text（用户实际看到的文本）而非 draft。
- **前端**：#issues 用事件委托（决策 36 模式延续），决策状态由 main.js 持有 Map（index → accepted/rejected），renderLint 据此渲染已决策态，新结果到达自动重置；决策失败就地弱化提示并恢复按钮可重试（不隐瞒）。Review 卡保持纯文本诊断——反馈只挂完整写作链路的产出。已知边界：反馈事件目前只有记录与回看（GET /feedback/recent），消费方（候选规则确认、用户纠错进提示词）属迭代 3 后续。

### 40. 用户纠错进提示词：空历史逐字节不变，feedback_events 消费延后

迭代 3 把 Writer Profile 的累计纠错接进 LLM 提示词，与决策 19 的检索降权构成同一数据源的两个消费点：**检索侧降权管「表达候选不再被检索出来」，提示词侧管「生成时显式告知模型避免」**。要点：

- **一个新函数、两个插入点**：`writer_profile.prompt_guidance()` 基于 `build_profile()`（复用 TOP_LIMIT=8 截断，不放大提示词）格式化为「请避免的表达 + 累计偏好」两行；`build_messages` 与 `build_repair_messages` 在禁用表达之后各插一段——write_draft / stream_draft / repair_draft / 流式 / Academic Write 全部自动生效，无签名改动。服务间依赖 `llm_writer → writer_profile` 沿用 `llm_writer → drafter` 的内容依赖先例。
- **核心不变量**：无纠错记录时 prompt_guidance 返回空串、整段省略，提示词与历史版本逐字节一致（有测试锁定；golden 快照本就强制 LLM 关闭，不受影响）。措辞上把该段标注为「供参考，优先级低于本章事实与逻辑任务」——纠错偏好是风格信号，不得压过事实红线。
- **feedback_events（采纳/驳回）的提示词消费明确延后**：驳回次数多的规则 ≠ 误报规则——据此让模型「少管」某类诊断会静默放过真问题，且当前库里只有走查产生的演示事件，数据远不足以支撑语义验证。待真实 LLM 稿积累采纳/驳回数据后，再决定是进提示词还是做 lint 规则权重（属后续迭代）。

### 41. DOCX 导出：手拼最小 OOXML，figure 降级并明说

迭代 3 交付决策 33 留下的 DOCX。`docx_export.export_docx(ast)` 纯函数产出 base64，`POST /api/v1/export/docx` 返回 `{docx, filename}`——与 /export/markdown 同构的 JSON 契约，照常声明 response_model（契约测试无需豁免；base64 的 33% 体积开销在本地单用户场景无意义）。

- **手拼三件套而非引入 python-docx**：`[Content_Types].xml` + `_rels/.rels` + `word/document.xml`（A4 页面），zipfile + XML 模板约 200 行，延续决策 16/25 的零运行时依赖哲学；标题与章节用直接格式化（加粗 + 字号 + `w:outlineLvl`）而非命名样式——不携带 styles.xml，outlineLvl 仍让章节进 Word 导航窗格，Word / WPS / LibreOffice 均可打开。
- **节点映射镜像 to_markdown**（pack label 回退、未知章节后缀、表格列数不齐补空、公式符号表、引用表在文末）；唯一差异：**figure 降级为「图题 + 说明段」**——无第三方库时内嵌 SVG 需要 svgBlip 扩展部件加 PNG 回退关系，复杂度不值，说明文字明确告知改用 Markdown 导出（不隐瞒），SVG 内容保证不出现在包内（测试锁定）。
- 前端 base64 解码后复用既有的 downloadBlob 下载（与 CSV/SVG/PNG 导出同一条客户端下载路径），文件名取响应的 filename。

### 42. 逐章流式与「异步化路由」结案：长链路全流式，async 客户端明确不做

`POST /api/v1/write/stream`（SSE）补齐决策 38 留下的边界「Academic Write 逐章流式」：

- **事件契约**：`chapter_skipped`（结构外章节，先行告知）→ 每章 `chapter_start {section,label,index,total}` / `chapter_final {section,result}`（result 与 run_section_chain 返回同键）→ `final`（与同步 /write 响应**完全同键**，测试用模板路径确定性做全等锁定）；error 事件与 pack 前置校验的处理同决策 38。run_write 与流式共享 `_plan_chapters`（排序/跳过逻辑一处维护），同步 /write 保留（API 兼容）。
- **章级粒度是刻意取舍**：每章内部走同步 run_section_chain，完整结果才下发——不存在半截稿，决策 38 的「draft 分片按修复轮数门控」哲学在章级自然成立，无需重新论证；章内 draft 分流留待 LLM 启用后按需接入（复用 stream_section_chain 即可）。
- **「异步化路由」以此结案，不再作为独立待办**：其实质目标「长任务不阻塞」已由流式出口达成——generate 与 write 两大长链路均有 SSE 通道（同步生成器跑在 anyio threadpool 上，不阻塞事件循环），其余端点均为秒级操作；把 llm_client/pipeline 全面 async 化（httpx.AsyncClient）是深重构，单用户场景收益≈0、回归风险大，明确不做。重开条件：真实多并发长任务需求出现（如多标签页同时长生成），届时先评估 threadpool 容量与 llm 并发信号量是否够用。
- **前端**：api.js 抽出共享 `streamSSE` 读循环（generateStream 重构为薄封装，外部行为不变），writeStream 分发 chapter_* 事件；runWrite 渐进渲染（skipped 先行提示 → start 占位块 → chapter_final 就地替换，`data-write-section` 锚定）→ final 载荷整体 renderWrite 收尾（与决策 38 的「final 整体重渲染」同哲学）。

### 43. 成稿编辑器：双模式而非 contenteditable，批注对当前文本重新诊断

迭代 3 收官。「编辑器内联批注与建议自动应用」到达决策 3 预留的框架迁移触发点，实际取舍：**暂不迁框架**，新增 `editor.js` 独立模块（状态自持：文本/批注/决策/上下文），理由与重开条件——框架买到的是 DOM 同步省心，而本编辑器最难的部分（批注锚定）是算法问题；为唯一复杂组件引入构建步骤+测试重写不划算。迁移重开条件：编辑器需要富文本/选区内保持，或出现第二个同等复杂度的交互视图；届时选 Preact+Vite（更贴近现有 vanilla 代码）。

- **双模式避开 contenteditable**：批注视图把当前文本渲染为高亮 `<mark>`（只读，点击出建议卡）+ 编辑态即原 textarea。contenteditable 的选区保持、undo、输入法兼容是框架同样救不了的坑；双模式与 Correction Memory 卡的 diff/learn 链路天然衔接（应用建议同步 textarea）。高亮区间从前往后贪心取互不重叠者（先出现者优先，重叠批注跳过高亮）。
- **批注锚定：对当前文本重新诊断，而非复用生成时 lint**——lint 偏移基于 draft 而 final_text 经 reviser 改写（决策 39 已确认的约束），复用必然错位。实现零后端改动：调既有 `POST /api/v1/review`（issue 位置基于传入文本）。已知边界：review 无 facts 入参，批注不含事实核对类（fabrication 在生成链路已把守）；无定位的 issue（logic 类）不进批注。
- **建议自动应用的准入从窄**：仅删除类（defensive/negative_constraint/format）与标点类（rule_id → 目标标点映射）可一键应用；sentence 等语义改写只展示建议。应用会改变文本使其余批注偏移漂移，因此**每次应用后重新诊断刷新全部批注**——这是偏移正确性的唯一诚实做法。应用/采纳/驳回都经 /api/v1/feedback 记事件（复用决策 39 通道；事件载荷用 accept/reject，决策态样式类用 accepted/rejected）；editor→main 的「最近反馈刷新」用注入回调而非反向 import。
