# LogicWriter 整体规划与实施说明

> 更新于 2026-10-10，对应 **APP_VERSION 1.0.0**。本文是面向「整体回顾」的说明文档：项目定位、版本路线、架构、功能、红线、验收口径与后续方向。细节设计决策见 `docs/ARCHITECTURE.md`，快速上手见 `README.md`，最新决策与路线图见 `docs/HANDOFF.md`。

---

## 一、项目定位

LogicWriter 是一个「**逻辑先行 + 真实语料约束 + 规则校验**」的学术写作 Demo。

核心理念：**不是把 AI 文本再"人化"，而是——**

1. 先固定写作逻辑（每章该完成什么任务）；
2. 再从真实语料中找可用表达（用户语料 > 领域论文 > 同体裁 > 通用语料 > 自由生成）;
3. 最后用规则检查标点、格式、造词、防御性语言和负面条件。

技术栈：FastAPI + SQLite 后端、原生 HTML/JS 前端，四层架构（api → services → repositories → core）。当前状态：**260 项测试全绿，golden 快照与 v0.1 比对双基线不回归；迭代 1 全部完成；迭代 2 进行中（修复循环、事实校验、Provenance 真实归因、Markdown/CSV/SVG/PNG 导出已落地）**。部署形态：本地单用户，仅监听 127.0.0.1，无鉴权。

---

## 二、版本路线图（全部完成 ✅）

| 版本 | 内容 | 状态 |
|---|---|---|
| v0.1 | 规则 Demo（原 zip 重构分层） | ✅ |
| v0.2 | Review 六类诊断 + User Corpus + 纠错持久化 | ✅ |
| v0.3 | Rewrite 最小必要修改 | ✅ |
| v0.4 | Academic Genre Pack（文体配置包） | ✅ |
| v0.5 | Document AST（段落/引用解析 + 三类一致性报告） | ✅ |
| v0.6 | Academic Write（多章节逐章链路 → 组装 AST） | ✅ |
| v0.7 | Artifact Engine（表格 / 柱状图 SVG / 公式校验） | ✅ |
| **v1.0** | **稳定版 Document Agent（产物挂载 / 政策报告包 / Writer Profile）** | ✅ |

### 各版本要点

**v0.1 规则 Demo**：把原始单文件重构为分层架构。路径集中 `core/config.py`、按模块拆分服务、负面条件独立成服务、链路编排集中 `pipeline.py`、前端拆三个 JS 文件。与原版输出逐字段比对（`tools/compare_with_original.py`）作为持续基线。

**v0.2 Review + User Corpus**：对已有文本做六类检查（Punctuation / Format / Vocabulary / Sentence Pattern / Defensiveness / Logic）；上传 3-10 篇个人文章切分入库，检索时优先级最高；每次人工纠错写入 SQLite 跨会话保存。

**v0.3 Rewrite**：先诊断、后修改，**最小必要修改**。机械安全档（替换表、标点纪律、Markdown 清理、负面词、防御性限定）自动执行并逐条记录；语义档（章节逻辑、AI 对照句式）只报告不硬改；goals 可限制修改范围。

**v0.4 Genre Pack**：文体差异显式化为 JSON 配置包（structure / sections / language / artifacts / citation），planner、linter、logic_checker 优先读 pack，缺失时回落内置常量。**新增文体 = 新增配置文件，不复制系统**。

**v0.5 Document AST**：把成稿解析为「章节 → 节点 → 引用标记」的统一结构，输出 unknown_section / undefined_citation / unused_citation 三类一致性报告。结构问题是「报告」而非「中断」。

**v0.6 Academic Write**：多章节材料逐章独立走完整链路（不做一次性生成长论文），各章成稿组装为 AST；不在文体结构中的章节跳过并说明。

**v0.7 Artifact Engine**：表格渲染（无数据拒绝生成伪表、列数逐行校验）、基础柱状图 SVG（服务端自产、零绘图依赖、完全由真实数据渲染）、公式校验（变量定义完整、符号一致）。不做装饰性插图。

**v1.0 稳定版收尾**（本次完成）：
1. **AST × Artifact 深度整合**——渲染产物按显式指定的章节与段落位置挂载为 table / figure / formula 节点（不自动插入），一致性检查从三类延伸到八类（新增产物引用双向检查、标签重复、位置越界、未知章节挂载）。
2. **政策报告 Genre Pack**——新增 `policy_report.json`，仅改 status=open 即开放，验证「扩展 = 加文件、不改系统」；Linter 的 `allow_em_dash` / `allow_semicolon` 由此起真正由 pack 驱动。
3. **Writer Profile**——把纠错记录显式化为偏好摘要（`GET /api/profile`），用户反复删除的词在个人语料检索排序中按「删除次数 × 权重」降权；无纠错记录时行为与 v0.7 完全一致。

---

## 三、处理链路（全景）

```
Writing Task
  → Writing Logic Planner      决定本章节要完成的逻辑任务（优先读 Genre Pack）
  → Discourse Function        标注该章节的话语功能
  → Attested Language Engine  检索真实表达（用户语料优先；v1.0 Profile 降权）
  → Draft Writer              用事实与语料组织初稿
  → Writing Linter            标点、格式、AI 句式、造词、防御性表达（标点禁令由 pack 配置）
  → Logic Checker             章节限制行为（优先读 pack 的 forbidden_patterns）
  → Negative Constraints      用户禁止词硬校验
  → Final Text                替换、清洗、标点规范化
  → Artifact Request          只记录需要的表格/图，不自动生成
  → Correction Memory         对比人工修改，提取偏好并持久化
  → Writer Profile (v1.0)     累计纠错 → 显式偏好 → 反哺检索排序

Academic Write（v0.6）：各章材料独立走上述链路 → 组装 Document AST → 一致性报告
Artifact Engine（v0.7）：真实数据 → 表格 / 柱状图 SVG / 公式校验
v1.0 整合：渲染产物显式挂载为 AST 节点 → 产物引用一致性报告
```

---

## 四、产品红线（2026-10-10 修订）

1. **写作由 LLM 完成，规则引擎负责约束与验收**（2026-10-10 决定，替换旧红线「不接 LLM 自由生成」）：LLM 接入后，起草/改写/续写走 LLM，生成结果必须回到 linter、logic_checker、negative_constraints 验收，不得绕过；LLM 不可用或超时回退模板稿并明确标注（`draft_source` / `llm_error`）。调用壳已实施（迭代 1，默认关闭），提示词与质量优化属迭代 2。方案见 `docs/HANDOFF.md` 第 6 节与 `docs/ARCHITECTURE.md` 决策 24；
2. **不让模型编造表格/图表数值**——数据由用户提供，无真实数据直接拒绝；接入 LLM 后，输出中的数值与实体必须来自用户 facts（迭代 2 实施校验）；
3. **不自动插无必要 Artifact**——产物只按调用方显式指定挂载；
4. **扩文体 = 新增 pack 文件，不改系统代码**。

---

## 五、目录结构

```
LogicWriter/
├── backend/
│   ├── app/
│   │   ├── core/config.py          APP_VERSION（现为 1.0.0）与路径
│   │   ├── core/constants.py       规则常量（章节逻辑、替换表、文体表、Profile 权重…）
│   │   ├── services/               核心服务（planner / language_engine / linter /
│   │   │                           logic_checker / drafter / reviser / provenance /
│   │   │                           review / rewriter / genre_pack / user_corpus /
│   │   │                           correction_memory / document_ast /
│   │   │                           academic_writer / artifact_engine /
│   │   │                           writer_profile / pipeline / artifact_request）
│   │   ├── api/routes.py           18 个端点（/api/v1 前缀，统一错误格式）
│   │   └── schemas/requests.py     Pydantic 契约（含 ArtifactPlacement 与长度/数量上限）
│   ├── data/genre_packs/           文体配置包（章节含 label/purpose/writing_prompt）
│   ├── migrations/                 Alembic 迁移（0001：v2 语料 schema）
│   ├── evals/                      评测集（220 条用例）+ 评分器/运行器
│   ├── tests/                      260 项测试，含 golden 快照回归
│   └── tools/compare_with_original.py   v0.1 基线比对（必须持续通过）
├── frontend/index.html + static/{css,js}/ + tests/render.test.mjs
└── docs/ARCHITECTURE.md            分层规则 + 34 条设计决策（31-34 为迭代 2）
```

---

## 六、环境与命令

```bash
# 1. bash 需先修 PATH（本机偶发 shim 丢 PATH，命令前重设最稳）
# Install Git and add it to PATH.

# 2. 使用隔离 venv（fastapi 0.115.2 / pydantic 2.9.2 / httpx 0.27.2）
P="[本机路径省略]"

# 3. 改任何代码后必过两关
cd "D:/LogicWriter/backend" && "$P" -m pytest -q -p no:warnings     # 期望 260 passed
"$P" tools/compare_with_original.py                                 # 期望 6 组完全一致

# 4. 起服务用 8899（8765 被占用），打开 http://127.0.0.1:8899
"$P" -m uvicorn app.main:app --port 8899
```

已知坑：bash 管道命令可能被杀（改用重定向）；pydantic `min_length=1` 不拦纯空格串（需 `field_validator` strip）；同文件多处修改需串行执行。

---

## 七、验收口径

- 每完成一个功能：全量 pytest 全绿 + golden 快照与 `compare_with_original.py` 不回归；
- 不回退已有测试；新增功能必须带测试（现为 260 项）；
- 保持四层依赖方向：api → services → repositories → core，services 编排只进 `pipeline.py` / `academic_writer.py`；
- 前端改动跑 `node frontend/tests/render.test.mjs` 渲染回归。

---

## 八、后续方向（未实施，按优先级）

1. **LLM 接入（壳已实施，迭代 1）**：`services/llm_client.py`（OpenAI 兼容、`LW_LLM_*` 配置）与 `services/llm_writer.py` 已接入 `pipeline.py` 调用点，默认关闭、失败降级模板稿并标注来源。**待做**：用同一批样例对比 DeepSeek 与 GLM 的质量/速度/价格完成选型；多轮修复循环、事实校验、流式输出属迭代 2。设计见 `docs/ARCHITECTURE.md` 决策 24；
2. **前端打磨**：AST 树节点点击展开；Artifact 卡的表格/图支持下载；Write 表单可加产物挂载 UI（当前经 API 即可用）；前端按 `/api/genres` 动态渲染章节；
3. **Profile 深化**：偏好进一步参与 Rewriter 排序、按章节/文体维度细分；
4. **更多文体**：government_doc（公文）、social_media（社交媒体）仍为 Coming Soon，开放即加 pack 文件（`policy_report` 的章节模板还需在 drafter 中补齐）。
