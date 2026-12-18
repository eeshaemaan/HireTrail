"""Typed handoff state shared by the HireTrail specialist agents."""

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ScoutAssessment:
    decision: str
    reason: str
    evidence_used: list[str]
    concerns: list[str]
    next_step: str


@dataclass
class GapReport:
    matched_skills: list[str]
    missing_skills: list[str]
    matched_projects: list[dict[str, Any]]
    gap_mitigation_plan: str
    raw_text_skills: list[str] = field(default_factory=list)
    ats_score: int = 0
    matched_keywords: list[str] = field(default_factory=list)
    missing_keywords: list[str] = field(default_factory=list)


@dataclass
class TailoredKitDraft:
    resume_bullets: list[str]
    cover_letter: str
    interview_questions: list[str]
    grounded_sources: list[str]
    recruiter_dm: str = ""
    cold_email: str = ""


@dataclass
class CriticEvaluation:
    score: float
    passed: bool
    hallucination_flags: list[str]
    injection_flags: list[str]
    revision_feedback: str


@dataclass
class JobPipelineState:
    profile: dict[str, Any]
    cv_record: dict[str, Any]
    vacancy: dict[str, Any]
    memory_context: dict[str, Any]
    scout: Optional[ScoutAssessment] = None
    gap_report: Optional[GapReport] = None
    draft: Optional[TailoredKitDraft] = None
    critic: Optional[CriticEvaluation] = None
    revision_count: int = 0
    traces: list[dict[str, Any]] = field(default_factory=list)
