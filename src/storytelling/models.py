"""Shared message and document types."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

WRITER_ROLES = ("plot", "character", "dialogue")
ALL_ROLES = ("plot", "character", "dialogue", "critic")


class Constraints(BaseModel):
    """User-set narrative requirements. Can change mid-story; agents re-read them each turn."""

    goals: str = ""
    style: str = ""
    tone: str = ""
    banned: str = ""
    notes: str = ""


class StoryMeta(BaseModel):
    id: str
    title: str
    premise: str
    constraints: Constraints = Field(default_factory=Constraints)
    version: int = 0
    status: str = "idle"  # idle | generating | complete | error
    created_at: str = ""
    updated_at: str = ""
    turn_count: int = 0
    last_error: str = ""
    critic_feedback: str = ""


class StoryEntry(BaseModel):
    seq: int
    role: str
    author_pod: str
    content: str
    analysis: str = ""
    proposal_id: str = ""
    votes: list[dict[str, Any]] = Field(default_factory=list)
    score: float = 0.0
    committed_by: str = ""
    committed_at: str = ""


class Proposal(BaseModel):
    proposal_id: str
    request_id: str
    story_id: str
    role: str
    author_pod: str
    node_name: str = ""
    analysis: str
    content: str
    used_llm: bool = False


class Evaluation(BaseModel):
    request_id: str
    story_id: str
    proposal_id: str
    evaluator_role: str
    evaluator_pod: str
    score: float
    rationale: str
    veto: bool = False


class GenerateCommand(BaseModel):
    request_id: str
    story_id: str
    use_llm: bool = False
    turns: int = 1
    requested_by: str = "user"


class StoryEvent(BaseModel):
    type: str
    story_id: str
    request_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class StorySnapshot(BaseModel):
    meta: StoryMeta
    entries: list[StoryEntry] = Field(default_factory=list)
