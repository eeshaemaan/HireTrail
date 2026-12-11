"""Scripted offline stand-in for the Gemini decision model.

IMPORTANT: this is NOT an LLM. It is a small deterministic rule set used
only so that tests and the scenario runner can be reproduced without an
API key, network access or cost. It receives exactly the same inputs as
`llm_decision.request_job_decision` and produces output in the same
schema, using only evidence strings built by `build_trusted_evidence`.

It reads the saved feedback, target roles and CV skills from the evidence
(i.e. from memory). That is what makes the memory-on versus memory-off
comparison meaningful offline. Results that come from this module must be
reported as "offline stand-in", never as Gemini results.
"""

from hiretrail.agents.llm_decision import build_trusted_evidence


def _find(evidence, prefix):
    return next((e for e in evidence if e.startswith(prefix)), None)


def offline_decision(profile, vacancy, memory_context=None, client=None):
    evidence = build_trusted_evidence(profile, vacancy, memory_context)

    role_line = _find(evidence, "role: ")
    score_line = _find(evidence, "skill_match_score: ")
    missing_line = _find(evidence, "missing_skills: ")
    target_line = _find(evidence, "target_role_match: ")
    work_mode_line = _find(evidence, "work_mode_match: ")
    roles_line = _find(evidence, "current_target_roles: ")
    cv_line = _find(evidence, "current_cv_version: ")

    job_id = str(vacancy.get("job_id", ""))

    # Feedback strings that are about this vacancy and are rejections.
    rejection_lines = [
        e for e in evidence
        if e.startswith("saved_feedback_data:")
        and f"job_id={job_id};" in e
        and "type=rejection" in e
    ]

    try:
        score = float(score_line.split(": ", 1)[1])
    except (AttributeError, ValueError):
        score = 0.0

    has_missing = missing_line != "missing_skills: None"

    if target_line == "target_role_match: False":
        return {
            "decision": "skip_vacancy",
            "reason": (
                "The vacancy does not match the current target roles."
            ),
            "evidence_used": [role_line, target_line, roles_line],
            "concerns": [],
            "next_step": "Do not queue an action for this vacancy.",
        }

    if work_mode_line == "work_mode_match: False":
        return {
            "decision": "skip_vacancy",
            "reason": "The vacancy does not match the saved work-mode preferences.",
            "evidence_used": [role_line, work_mode_line],
            "concerns": [],
            "next_step": "Do not queue an action for this vacancy.",
        }

    if rejection_lines:
        return {
            "decision": "skip_vacancy",
            "reason": "The candidate previously rejected this vacancy.",
            "evidence_used": [role_line, rejection_lines[0]],
            "concerns": [],
            "next_step": "Do not queue an action for this vacancy.",
        }

    if score >= 90 and not has_missing:
        return {
            "decision": "save_for_review",
            "reason": (
                "Target role matches and the active CV covers all "
                "required skills."
            ),
            "evidence_used": [role_line, score_line, cv_line],
            "concerns": [],
            "next_step": "Review the vacancy and decide whether to apply.",
        }

    return {
        "decision": "investigate_gaps",
        "reason": "Target role matches but some required skills are missing.",
        "evidence_used": [role_line, score_line, missing_line, cv_line],
        "concerns": ["Some required skills are not in the active CV."],
        "next_step": "Investigate whether the missing skills can be shown.",
    }
