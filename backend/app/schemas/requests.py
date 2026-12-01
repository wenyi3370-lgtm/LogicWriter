"""schemas层：请求/响应数据契约。"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator
from app.schemas.writing_skill import DigitalGovernanceContext

from app.core.constants import (
    DEFAULT_DOMAIN,
    DEFAULT_DOCUMENT_TYPE,
    DEFAULT_SECTION,
    DOCUMENT_TYPES,
)

# BE-03：请求体长度与数量上限。防止误操作（整本书粘进输入框、循环上传）拖垮本地服务。
MAX_TEXT_LENGTH = 100_000      # Review / Rewrite 单次输入文本
MAX_FACTS_LENGTH = 5_000       # 事实/材料串
MAX_STRUCTURE_LENGTH = 2_000   # 自定义写作结构
MAX_SECTION_MATERIAL = 50_000  # 多章节写作的单章材料
MAX_ARTICLES = 10              # 用户语料单次上传篇数（文档口径 3-10 篇）
MAX_NEGATIVES = 20             # 负面条件条数
MAX_NEGATIVE_LENGTH = 100      # 单条负面条件长度


def _check_negatives(v: List[str]) -> List[str]:
    for item in v:
        if len(item) > MAX_NEGATIVE_LENGTH:
            raise ValueError(f"单条负面条件过长（>{MAX_NEGATIVE_LENGTH} 字符）：{item[:20]}…")
    return v


def _validate_document_type(v: str) -> str:
    meta = DOCUMENT_TYPES.get(v)
    if meta is None:
        raise ValueError(f"未知文体：{v}")
    if meta["status"] != "open":
        raise ValueError(f"文体 {meta['label']} 尚未开放（Coming Soon）")
    return v


class GenerateRequest(BaseModel):
    """生成请求。字段默认值与前端下拉框保持一致。

    新写作必须指定 category_id 并使用已确认知识库。字段保留空默认值以便
    读取历史请求，但执行层会拒绝空类别，不提供旧自由生成分支。
    """

    topic: str = Field(min_length=2, max_length=200, description="写作主题")
    section: str = DEFAULT_SECTION
    domain: str = DEFAULT_DOMAIN
    document_type: str = Field(default=DEFAULT_DOCUMENT_TYPE, description="文体，v0.2 仅开放 academic_paper")
    facts: str = Field(default="", max_length=MAX_FACTS_LENGTH, description="已确认的事实/材料，逗号或句号分隔")
    structure: str = Field(default="", max_length=MAX_STRUCTURE_LENGTH, description="自定义写作结构，分号或换行分隔")
    writing_skill: Optional[DigitalGovernanceContext] = None
    negative_constraints: List[str] = Field(
        default_factory=list, max_length=MAX_NEGATIVES, description="用户禁止词，命中即违规"
    )
    category_id: str = Field(default="", max_length=80, description="细分类 id（官方九类或用户自建）")
    extra_library_ids: List[str] = Field(
        default_factory=list, max_length=10, description="用户显式选定共用文体表达库（可跨细分类，必须属于本人）"
    )

    @field_validator("document_type")
    @classmethod
    def check_document_type(cls, v: str) -> str:
        return _validate_document_type(v)

    @field_validator("negative_constraints")
    @classmethod
    def check_negatives(cls, v: List[str]) -> List[str]:
        return _check_negatives(v)


class CorrectionRequest(BaseModel):
    """纠错学习请求。"""

    original: str = Field(min_length=1, max_length=MAX_SECTION_MATERIAL)
    edited: str = Field(min_length=1, max_length=MAX_SECTION_MATERIAL)
    context: Optional[str] = Field(default="", max_length=100)


class DiffRequest(BaseModel):
    """词级 diff 请求：original 为生成稿，edited 为用户修改稿（允许全部删空）。"""

    original: str = Field(min_length=1, max_length=MAX_SECTION_MATERIAL)
    edited: str = Field(default="", max_length=MAX_SECTION_MATERIAL)


class IssueFeedbackItem(BaseModel):
    """前端回传的 issue 条目（build_issue 七键）：rule_id 必填，其余可选。"""

    rule_id: str = Field(min_length=1, max_length=200)
    type: str = Field(default="", max_length=40)
    level: str = Field(default="warning", max_length=20)
    message: str = Field(default="", max_length=500)
    start: Optional[int] = Field(default=None, ge=0)
    end: Optional[int] = Field(default=None, ge=0)
    suggestion: Optional[str] = Field(default=None, max_length=500)


class IssueFeedbackRequest(BaseModel):
    """issue 采纳/驳回事件请求：只记录判断不改文本（决策 39）。

    section / document_type 为发生场景的自由标注（不做文体白名单，
    事件是历史记录，未来文体开放不应被它卡住）。
    """

    decision: Literal["accept", "reject"]
    issue: IssueFeedbackItem
    section: str = Field(default="", max_length=40)
    document_type: str = Field(default="", max_length=40)
    excerpt: Optional[str] = Field(default=None, max_length=500)


class ReviewRequest(BaseModel):
    """Review 请求：对已有文本做六类检查（补充规划 v0.2）。"""

    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
    section: str = DEFAULT_SECTION
    domain: str = DEFAULT_DOMAIN
    document_type: str = Field(default=DEFAULT_DOCUMENT_TYPE)
    writing_skill: Optional[DigitalGovernanceContext] = None
    negative_constraints: List[str] = Field(default_factory=list, max_length=MAX_NEGATIVES)

    @field_validator("document_type")
    @classmethod
    def check_document_type(cls, v: str) -> str:
        return _validate_document_type(v)

    @field_validator("negative_constraints")
    @classmethod
    def check_negatives(cls, v: List[str]) -> List[str]:
        return _check_negatives(v)


class CorpusArticle(BaseModel):
    """用户语料的单篇文章。"""

    title: str = Field(default="", max_length=80)
    content: str = Field(min_length=1, max_length=MAX_SECTION_MATERIAL)


class CorpusUploadRequest(BaseModel):
    """User Corpus 上传请求：3-10 篇个人文章（补充规划 v0.2）。最少 1 篇，最多 10 篇。"""

    articles: List[CorpusArticle] = Field(min_length=1, max_length=MAX_ARTICLES)
    domain: str = DEFAULT_DOMAIN


class RewriteRequest(BaseModel):
    """Rewrite 请求：诊断 → 最小必要修改（补充规划 v0.3）。

    goals 为六类诊断类别；为空表示全部执行。
    """

    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
    category_id: str = Field(default="", max_length=80)
    facts: str = Field(default="", max_length=MAX_FACTS_LENGTH)
    section: str = DEFAULT_SECTION
    domain: str = DEFAULT_DOMAIN
    document_type: str = Field(default=DEFAULT_DOCUMENT_TYPE)
    writing_skill: Optional[DigitalGovernanceContext] = None
    negative_constraints: List[str] = Field(default_factory=list, max_length=MAX_NEGATIVES)
    goals: List[str] = Field(default_factory=list, description="punctuation/format/vocabulary/sentence_pattern/defensiveness/logic")

    @field_validator("document_type")
    @classmethod
    def check_document_type(cls, v: str) -> str:
        return _validate_document_type(v)

    @field_validator("negative_constraints")
    @classmethod
    def check_negatives(cls, v: List[str]) -> List[str]:
        return _check_negatives(v)

    @field_validator("goals")
    @classmethod
    def check_goals(cls, v: List[str]) -> List[str]:
        from app.core.constants import REVIEW_CATEGORY_LABELS

        unknown = [g for g in v if g not in REVIEW_CATEGORY_LABELS]
        if unknown:
            raise ValueError(f"未知修改目标：{unknown}，可选值 {list(REVIEW_CATEGORY_LABELS)}")
        return v


class CitationEntry(BaseModel):
    """参考文献条目：数字编号 + 任意元数据（题名、年份等）。"""

    id: int
    title: str = Field(default="", max_length=200)
    meta: Dict[str, Any] = Field(default_factory=dict, description="其余元数据，如 year/source")


class ArtifactPlacement(BaseModel):
    """AST 产物挂载条目（v1.0）：把已渲染产物插入指定章节的段落之间。

    只做显式挂载、不自动生成（红线）。artifact 为 Artifact Engine 的渲染产物，
    须携带该类别必备字段：table -> headers/rows；figure -> svg；formula -> formula。
    """

    kind: str = Field(description="产物类别：table / figure / formula")
    label: str = Field(min_length=1, max_length=20, description="文内引用标签，如 表1 / 图1 / 式1")
    section: str = Field(min_length=1, max_length=40, description="挂载到的章节名")
    after_paragraph: int = Field(default=-1, ge=-1, description="插到第 after_paragraph 段之后（0 起）；-1 表示章节末尾")
    artifact: Dict[str, Any] = Field(description="渲染产物（/api/artifacts/* 的 artifact 字段）")

    @field_validator("kind")
    @classmethod
    def check_kind(cls, v: str) -> str:
        if v not in ("table", "figure", "formula"):
            raise ValueError("产物类别必须是 table / figure / formula")
        return v

    @field_validator("label", "section")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("label / section 不能为空白")
        return v

    @field_validator("artifact")
    @classmethod
    def check_payload(cls, v: Dict[str, Any], info: Any) -> Dict[str, Any]:
        kind = info.data.get("kind")
        required = {"table": ("headers", "rows"), "figure": ("svg",), "formula": ("formula",)}
        for field in required.get(kind, ()):
            if field not in v:
                raise ValueError(f"kind={kind} 的 artifact 缺少必备字段：{field}")
        return v


def _check_sections_dict(v: Dict[str, str]) -> Dict[str, str]:
    if len(v) > 12:
        raise ValueError(f"章节数量超限：{len(v)} > 12")
    for name, material in v.items():
        if len(name) > 40:
            raise ValueError(f"章节名过长（>40 字符）：{name[:20]}…")
        if len(material) > MAX_SECTION_MATERIAL:
            raise ValueError(f"章节 {name} 的材料过长（>{MAX_SECTION_MATERIAL} 字符）")
    return v


class AcademicWriteRequest(BaseModel):
    """Academic Write 请求：多章节材料逐章写作，组装 Document AST（补充规划 v0.6）。

    sections 为 {章节名: 该章材料}；只写文体结构定义中的章节，
    其余跳过并说明。不做一次性生成整篇长论文。
    """

    topic: str = Field(min_length=2, max_length=200, description="写作主题")
    domain: str = DEFAULT_DOMAIN
    document_type: str = Field(default=DEFAULT_DOCUMENT_TYPE)
    writing_skill: Optional[DigitalGovernanceContext] = None
    sections: Dict[str, str] = Field(min_length=1, description="章节名 -> 该章材料（事实串）")
    negative_constraints: List[str] = Field(default_factory=list, max_length=MAX_NEGATIVES)
    citations: List[CitationEntry] = Field(default_factory=list, max_length=200, description="参考文献，供 AST 一致性校验")
    artifacts: List[ArtifactPlacement] = Field(default_factory=list, max_length=50, description="v1.0：显式挂载到 AST 的已渲染产物")
    category_id: str = Field(default="", max_length=80, description="细分类 id（进入知识库受控模式）")
    extra_library_ids: List[str] = Field(default_factory=list, max_length=10, description="显式选定的文体表达库")

    @field_validator("document_type")
    @classmethod
    def check_document_type(cls, v: str) -> str:
        return _validate_document_type(v)

    @field_validator("negative_constraints")
    @classmethod
    def check_negatives(cls, v: List[str]) -> List[str]:
        return _check_negatives(v)

    @field_validator("sections")
    @classmethod
    def check_sections(cls, v: Dict[str, str]) -> Dict[str, str]:
        return _check_sections_dict(v)


class AstBuildRequest(BaseModel):
    """Document AST 构建请求：各章节文本 + 参考文献列表（补充规划 v0.5）。

    v1.0 起可选传入 artifacts，把已渲染产物挂载为 AST 节点。
    """

    document_type: str = Field(default=DEFAULT_DOCUMENT_TYPE)
    sections: Dict[str, str] = Field(min_length=1, description="章节名 -> 章节文本")
    citations: List[CitationEntry] = Field(default_factory=list, max_length=200)
    artifacts: List[ArtifactPlacement] = Field(default_factory=list, max_length=50, description="v1.0：显式挂载到 AST 的已渲染产物")

    @field_validator("document_type")
    @classmethod
    def check_document_type(cls, v: str) -> str:
        return _validate_document_type(v)

    @field_validator("sections")
    @classmethod
    def check_sections(cls, v: Dict[str, str]) -> Dict[str, str]:
        return _check_sections_dict(v)


class TableRequest(BaseModel):
    """表格渲染请求：数据由用户提供，无数据不生成伪表（补充规划 v0.7 红线）。"""

    title: str = Field(default="", max_length=120)
    headers: List[str] = Field(min_length=1, max_length=50)
    rows: List[List[str]] = Field(min_length=1, max_length=2000, description="每行单元格数应与表头一致，逐行校验")

    @field_validator("rows")
    @classmethod
    def cells_capped(cls, v: List[List[str]]) -> List[List[str]]:
        for row in v:
            if len(row) > 50:
                raise ValueError("单行单元格数超过 50，请检查数据")
            for cell in row:
                if len(cell) > 500:
                    raise ValueError(f"单元格过长（>500 字符）：{cell[:20]}…")
        return v


class FigureRequest(BaseModel):
    """柱状图渲染请求：类别与数值必须一一对应，完全由真实数据渲染。

    NaN / 无穷大不在 schema 层拒绝：FastAPI 序列化校验错误的 input_value 时
    遇到非有限浮点会自身报错。由 Artifact Engine 的 isfinite 检查统一转 400。
    """

    title: str = Field(default="", max_length=120)
    categories: List[str] = Field(min_length=1, max_length=100)
    values: List[float] = Field(min_length=1, max_length=100)
    unit: str = Field(default="", max_length=20)

    @field_validator("categories")
    @classmethod
    def categories_capped(cls, v: List[str]) -> List[str]:
        for c in v:
            if len(c) > 100:
                raise ValueError(f"单个类别名过长（>100 字符）：{c[:20]}…")
        return v


class SymbolDefinition(BaseModel):
    """公式变量定义。"""

    symbol: str = Field(min_length=1, max_length=40)
    meaning: str = Field(default="", max_length=200)


class MarkdownExportRequest(BaseModel):
    """Markdown 导出请求：传入已构建的 Document AST（/ast/build 或 /write 的返回值）。"""

    ast: Dict[str, Any] = Field(description="Document AST（含 sections / citations / document_type）")


class DocxExportRequest(MarkdownExportRequest):
    """DOCX 导出请求：与 Markdown 导出同为 {ast} 形状（独立类名让 OpenAPI 可读）。

    mode="final" 请求合规终稿，须提供本用户当前稿件的服务端 validation_id。
    导出时重算来源与缺口，未完成公式、内容或来源检查时拒绝（409）。
    mode="review"（默认）返回带【待处理】标记的审阅稿。source_mapping 为
    逐句来源对照（审阅稿随稿附表）。"""

    mode: str = Field(default="review", description="review（默认，审阅稿）/ final（合规终稿）")
    formula_format: Literal["word_native", "mathtype"] = "word_native"
    validation_id: str = Field(default="", max_length=80)
    source_mapping: List[Dict[str, Any]] = Field(default_factory=list, max_length=2000, description="逐句来源对照表")
    title_text: str = Field(default="", max_length=200, description="文档总标题（空则用文体标签）")

    @field_validator("mode")
    @classmethod
    def check_mode(cls, v: str) -> str:
        if v not in ("review", "final"):
            raise ValueError("mode 必须是 review 或 final")
        return v


class FormulaRequest(BaseModel):
    """公式校验请求：变量定义完整、符号一致（v0.7 只处理拉丁符号表达式）。"""

    formula: str = Field(min_length=1, max_length=500)
    definitions: List[SymbolDefinition] = Field(default_factory=list)

    @field_validator("formula")
    @classmethod
    def formula_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("公式为空，无法校验")
        return v
