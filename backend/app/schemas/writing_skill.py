"""Research evidence declarations stay with each manuscript, never global state."""

from typing import Literal
from datetime import date

from pydantic import BaseModel, Field, HttpUrl


class ResearchReference(BaseModel):
    id: str = Field(pattern=r'^user-[a-f0-9-]+$', max_length=80)
    title: str = Field(min_length=2, max_length=300)
    authors: str = Field(min_length=2, max_length=150)
    year: int = Field(ge=1900, le=2100)
    publication: str = Field(min_length=2, max_length=200)
    language: Literal['zh', 'en'] = 'zh'
    url: HttpUrl


class SearchRecord(BaseModel):
    language: Literal['zh', 'en']
    group: Literal['same_topic', 'adjacent', 'theory', 'english'] = 'same_topic'
    query: str = Field(min_length=2, max_length=300)
    url: HttpUrl
    searched_on: date


class Neighbor(BaseModel):
    reference_id: str = Field(max_length=60)
    library_id: str = Field(max_length=80)
    object: str = Field(min_length=2, max_length=500)
    mechanism: str = Field(min_length=2, max_length=500)
    contribution: str = Field(min_length=2, max_length=500)
    difference: str = Field(min_length=2, max_length=500)


class DigitalGovernanceContext(BaseModel):
    id: Literal['digital_governance'] = 'digital_governance'
    topic_scope: str = Field(default='', max_length=200)
    reference_ids: list[str] = Field(default_factory=list, max_length=40)
    references: list[ResearchReference] = Field(default_factory=list, max_length=30)
    evidence_design: Literal['unspecified', 'case', 'observational', 'experiment', 'theoretical'] = 'unspecified'
    approach: Literal['empirical', 'theoretical', 'review'] = 'empirical'
    format: Literal['journal', 'thesis'] = 'journal'
    search_records: list[SearchRecord] = Field(default_factory=list, max_length=20)
    neighbors: list[Neighbor] = Field(default_factory=list, max_length=5)
    comparison_result: Literal['unconfirmed', 'overlap', 'distinct'] = 'unconfirmed'
    concept_terms: list[str] = Field(default_factory=list, max_length=12)


class SkillPrepareRequest(BaseModel):
    topic: str = Field(default='', max_length=200)
    context: DigitalGovernanceContext = Field(default_factory=DigitalGovernanceContext)
