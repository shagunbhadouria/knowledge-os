"""API shapes for the entity review queue and merge undo (A4)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class ReviewActionRequest(BaseModel):
    note: str | None = None


class ReviewItemOut(BaseModel):
    pair_key: str
    incoming_name: str
    candidate_canonical_name: str
    confidence: float
    lexical: float
    semantic: float | None
    graph: float
    deciding_stage: str
    status: str
    created_at: datetime
    resolved_at: datetime | None = None
    resolution_note: str | None = None
    merge_id: str | None = None


class ReviewQueueResponse(BaseModel):
    items: list[ReviewItemOut]


class ReviewActionResponse(BaseModel):
    item: ReviewItemOut


class MergeResponse(BaseModel):
    item: ReviewItemOut
    merge_id: str
    kept_canonical_name: str
    merged_canonical_name: str


class MergeEventOut(BaseModel):
    merge_id: str
    kept_canonical_name: str
    merged_canonical_name: str
    merge_confidence: float
    resolution_stage: str
    merged_at: datetime
    undone_at: datetime | None = None


class MergeListResponse(BaseModel):
    merges: list[MergeEventOut]
