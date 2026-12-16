"""Request bodies for the follow-up agent endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewPatient(_Strict):
    name: str = Field(..., min_length=1, max_length=80)
    summary: str = Field("", max_length=400)


class NewVisit(_Strict):
    date: str = Field(..., description="Visit date, YYYY-MM-DD")
    features: dict[str, Any] = Field(..., description="All model inputs, keyed by dataset column name")
    note: str = Field("", max_length=2000, description="Clinician's free-text note for this visit")


class NewDecision(_Strict):
    date: str
    text: str = Field(..., min_length=1, max_length=2000)


class AngiographyFindings(_Strict):
    LAD: bool
    LCX: bool
    RCA: bool


class NewOutcome(_Strict):
    date: str
    findings: AngiographyFindings
    note: str = Field("", max_length=2000)


class BriefingRequest(_Strict):
    use_memory: bool = True
    question: str | None = Field(None, max_length=500)


class ReflectRequest(_Strict):
    question: str | None = Field(None, max_length=500)


class SeedRequest(_Strict):
    reflect: bool = True
