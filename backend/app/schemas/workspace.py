"""Typed public contracts for the durable local workspace."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class SaveManuscript(BaseModel):
    payload: dict[str, Any]
    expected_revision: int | None = Field(default=None, ge=0)
    reason: str = Field(default="自动保存", max_length=100)


class ComposeSection(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    text: str = Field(max_length=50000)
    title: str | None = Field(default=None, max_length=200)


class ComposeRequest(BaseModel):
    document_type: Literal["academic_paper", "policy_report", "media_article", "institution_publicity"]
    sections: list[ComposeSection] = Field(min_length=1, max_length=12)
    previous_ast: dict[str, Any] = Field(default_factory=dict)


class RestoreVersion(BaseModel):
    revision: int = Field(ge=1)
    expected_revision: int = Field(ge=1)


class PreferenceRequest(BaseModel):
    genre: Literal["", "academic_paper", "policy_report"] = ""
    kind: Literal["avoid", "guidance"] = "guidance"
    value: str = Field(min_length=1, max_length=500)
    enabled: bool = True


class CorrectionSetting(BaseModel):
    excluded: bool = False
    genre: Literal["", "academic_paper", "policy_report"] = ""


class PrivacySettings(BaseModel):
    redact_pii: bool = False


class PrivacyText(BaseModel):
    text: str = Field(max_length=200000)


class EvidenceRequest(PrivacyText):
    source_ids: list[str] = Field(default_factory=list, max_length=50)


class TaskRequest(BaseModel):
    kind: Literal["single", "multi"]
    payload: dict[str, Any]


class RuleToggle(BaseModel):
    enabled: bool


class JsonResponse(BaseModel):
    """Explicit flexible envelope for durable versioned objects."""
    model_config = {"extra": "allow"}
