"""API 响应模型（决策 27 / 35）：把 service 层产出固化为显式契约。

策略：
- 逐键对应 service 层当前产出；前端消费的键全部声明，防止被 response_model 过滤。
- 异构结构（AST 节点、problems 明细）务实透传 dict[str, Any]；全量类型化留待编辑器迭代。
- 条件键（llm_error / config_hint）声明为 Optional，并在 /generate、/llm/status 上启用
  response_model_exclude_none=True，保住"失败时键缺席"的既有语义（而非 null）。
- 不设 extra="forbid"：service 层新增的未知键会被静默过滤而不是 500。
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class Issue(BaseModel):
    """linter / logic_checker / fact_checker 的统一诊断条目（build_issue 七键）。"""

    type: str
    level: str
    message: str
    rule_id: str
    start: Optional[int] = None
    end: Optional[int] = None
    suggestion: Optional[str] = None


class LintResult(BaseModel):
    """linter.lint_text 的三键产出。"""

    issues: List[Issue]
    counts: Dict[str, int]
    risk_score: float


class LlmErrorInfo(BaseModel):
    """LLM 失败回退时的显式原因（llm_writer 固定 code/message 两键）。"""

    code: str
    message: str


class CorpusHit(BaseModel):
    """语料命中条目：内置语料与用户语料键不齐，缺的键声明为 Optional。

    内置行：phrase/domain/section/function/frequency/quality/source；
    用户行在其上追加 id/title/text/created_at（function/frequency/quality 填默认值）。
    """

    phrase: str
    source: str
    function: Optional[str] = None
    frequency: Optional[int] = None
    quality: Optional[float] = None
    domain: Optional[str] = None
    section: Optional[str] = None
    id: Optional[int] = None
    title: Optional[str] = None
    text: Optional[str] = None
    created_at: Optional[str] = None


class ProvenanceShares(BaseModel):
    """语言来源归因：四层份额（百分比整数，largest remainder 分摊）。"""

    user_corpus: float
    domain_corpus: float
    general_corpus: float
    free_generation: float


class ArtifactRequest(BaseModel):
    """产物请求（v0.2 红线：只记录请求，不自动生成）。"""

    type: str
    intent: str
    data_required: bool
    status: str


class GenerateResponse(BaseModel):
    """POST /generate：单章完整链路产出（pipeline.run_section_chain）。"""

    logic_plan: List[str]
    discourse_function: str
    corpus_hits: List[CorpusHit]
    draft: str
    draft_source: str
    repair_rounds: int
    lint: LintResult
    draft_lint: Optional[LintResult] = None
    final_text: str
    source_mapping: List[Dict[str, Any]] = Field(default_factory=list)
    kb_gaps: List[str] = Field(default_factory=list)
    kb_unmatched: List[Dict[str, Any]] = Field(default_factory=list)
    kb_complete: bool = False
    kb_libraries: List[Dict[str, Any]] = Field(default_factory=list)
    rule_versions: Dict[str, Any] = Field(default_factory=dict)
    provenance: ProvenanceShares
    artifact_requests: List[ArtifactRequest]
    llm_error: Optional[LlmErrorInfo] = None
    writing_skill: Optional[Dict[str, Any]] = None


class Change(BaseModel):
    """Rewrite 的一条机械修改（rewriter._change 六键）。"""

    category: str
    original: str
    replaced: str
    count: int
    reason: str
    auto: bool


class Proposal(BaseModel):
    """Rewrite 的一条建议（建议制 2.0：只提出，不自动改稿）。"""

    category: str
    original: str
    count: int
    reason: str
    suggestion: str
    auto: bool


class RewriteResponse(BaseModel):
    """POST /rewrite：机械修改 + 风格建议产出。"""

    text_before: str
    text_after: str
    changes: List[Change]
    change_count: int
    proposed_changes: List[Proposal] = []
    proposed_count: int = 0
    before_risk: float
    after_risk: float
    remaining: Dict[str, List[Issue]]
    remaining_total: int


class ReviewResponse(BaseModel):
    """POST /review：六类检查产出（review.run_review）。"""

    text_length: int
    categories: Dict[str, List[Issue]]
    category_labels: Dict[str, str]
    total_issues: int
    risk_score: float
    counts: Dict[str, int]


class SkippedSection(BaseModel):
    """Academic Write 跳过的章节。"""

    section: str
    reason: str
    message: str


class WriteResponse(BaseModel):
    """POST /write：逐章写作 + AST 组装产出。

    written 的每章是一条完整 generate 级链路结果；ast 与 problems 异构，透传。
    """

    document_type: str
    topic: str
    written: Dict[str, GenerateResponse]
    skipped_sections: List[SkippedSection]
    ast: Dict[str, Any]
    problems: List[Dict[str, Any]]


class TableArtifact(BaseModel):
    artifact_type: str
    title: str
    headers: List[str]
    rows: List[List[str]]
    col_count: int
    row_count: int
    valid: bool


class FigureArtifact(BaseModel):
    artifact_type: str
    figure_kind: str
    title: str
    categories: List[str]
    values: List[float]
    unit: str
    svg: str


class SymbolDefinition(BaseModel):
    symbol: str
    meaning: str


class FormulaArtifact(BaseModel):
    artifact_type: str
    formula: str
    symbols: List[str]
    definitions: List[SymbolDefinition]
    valid: bool


class TableArtifactResponse(BaseModel):
    artifact: TableArtifact
    problems: List[Dict[str, Any]]


class FigureArtifactResponse(BaseModel):
    artifact: FigureArtifact
    problems: List[Dict[str, Any]]


class FormulaArtifactResponse(BaseModel):
    artifact: FormulaArtifact
    problems: List[Dict[str, Any]]


class AstBuildResponse(BaseModel):
    """POST /ast/build：AST 文档与一致性问题（均异构，透传）。"""

    ast: Dict[str, Any]
    problems: List[Dict[str, Any]]


class MarkdownExportResponse(BaseModel):
    markdown: str
    filename: str


class GenreItem(BaseModel):
    id: str
    label: str
    status: str


class GenreListResponse(BaseModel):
    genres: List[GenreItem]
    open: List[str]


class GenreDetailResponse(BaseModel):
    """pack 是磁盘 JSON 原样（自由结构），透传。"""

    pack: Dict[str, Any]


class CorrectionLearnResponse(BaseModel):
    """POST /corrections：纠错学习产出。"""

    removed_patterns: List[str]
    learned_preferences: List[str]
    context: str
    saved: bool
    id: int


class CorrectionRecord(BaseModel):
    """correction_memory 表行（JSON 字段已反序列化）。"""

    id: int
    original: str
    edited: str
    context: str
    removed_patterns: List[str]
    learned_preferences: List[str]
    created_at: str


class RecentCorrectionsResponse(BaseModel):
    items: List[CorrectionRecord]
    total: int


class DislikedPattern(BaseModel):
    pattern: str
    count: int


class PreferenceCount(BaseModel):
    preference: str
    count: int


class WriterProfile(BaseModel):
    total_corrections: int
    disliked_patterns: List[DislikedPattern]
    preferences: List[PreferenceCount]


class ProfileResponse(BaseModel):
    profile: WriterProfile


class LlmStatusResponse(BaseModel):
    """GET /llm/status：永不返回密钥与完整 base_url（有测试锁定）。

    daily_* 为当前登录用户的当日用量与额度；global_* 为全体用户合计
    与服务端兜底额度。
    """

    enabled: bool
    provider: str
    model: Optional[str] = None
    daily_tokens_used: int
    daily_token_limit: int
    global_tokens_used: int = 0
    global_token_limit: int = 0
    config_hint: Optional[str] = None


class CorpusUploadResponse(BaseModel):
    articles: int
    segments: int


class CorpusStatsResponse(BaseModel):
    articles: int
    segments: int


class CorpusClearResponse(BaseModel):
    deleted: int


class DiffSegment(BaseModel):
    """词级 diff 的连续段：op 为 equal/insert/delete/replace，双方文本与偏移并存。"""

    op: str
    original: str
    edited: str
    original_start: int
    original_end: int
    edited_start: int
    edited_end: int


class DiffSummary(BaseModel):
    """diff 汇总：修改处数与增删字符数（不含 equal 段）。"""

    insert_ops: int
    delete_ops: int
    replace_ops: int
    chars_added: int
    chars_removed: int


class DiffResponse(BaseModel):
    """POST /diff：生成稿与用户修改的词级对比。"""

    segments: List[DiffSegment]
    summary: DiffSummary


class DocxExportResponse(BaseModel):
    """POST /export/docx：base64 编码的 OOXML 包与建议文件名。

    第一部分改造：compliance 为排版与公式合规报告（styles / formulas /
    is_compliant_final）；problems 为图表编号与交叉引用一致性问题。
    review 模式始终 is_compliant_final=False，不得当终稿。原生 OMML 不依赖 MathType。"""

    docx: str
    filename: str
    compliance: Optional[Dict[str, Any]] = None
    problems: Optional[List[Dict[str, Any]]] = None


class FeedbackEventRecord(BaseModel):
    """feedback_events 表行（payload 已反序列化为对象）。"""

    id: int
    event_type: str
    section: str
    document_type: str
    payload: Dict[str, Any]
    created_at: str


class IssueFeedbackResponse(BaseModel):
    """POST /feedback：采纳/驳回事件落库回执。"""

    saved: bool
    id: int
    event_type: str
    total_events: int


class RecentFeedbackResponse(BaseModel):
    """GET /feedback/recent：最近反馈事件。"""

    items: List[FeedbackEventRecord] = Field(max_length=5)
    total: int


class ParsedDocumentSection(BaseModel):
    heading: str
    text: str


class ParsedDocumentResponse(BaseModel):
    filename: str
    format: str
    title: str
    text: str
    character_count: int
    page_count: Optional[int] = None
    sections: List[ParsedDocumentSection]
    warnings: List[str]
    passages: List[Dict[str, Any]] = Field(default_factory=list)
    source_id: Optional[str] = None
