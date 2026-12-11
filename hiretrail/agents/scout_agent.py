"""Scout agent: make a bounded, evidence-validated vacancy assessment."""

from dataclasses import asdict

from hiretrail.agents.llm_decision import (
    _validate_decision,
    build_trusted_evidence,
    request_job_decision,
)
from hiretrail.agents.offline_model import offline_decision
from hiretrail.agents.state import ScoutAssessment
from hiretrail.memory.agent_memory import log_agent_trace


def run_scout_agent(
    run_id,
    profile,
    vacancy,
    memory_context,
    decision_function=None,
    offline_mode=False,
):
    """Assess one vacancy and persist its validated scout handoff."""
    if decision_function is None:
        decision_function = offline_decision if offline_mode else request_job_decision
    raw_result = decision_function(
        profile,
        vacancy,
        memory_context=memory_context,
    )
    evidence = build_trusted_evidence(profile, vacancy, memory_context)
    validated = _validate_decision(raw_result, evidence)
    assessment = ScoutAssessment(**validated)
    log_agent_trace(
        run_id=run_id,
        profile_id=profile["profile_id"],
        job_id=str(vacancy["job_id"]),
        agent_name="scout",
        iteration=1,
        input_summary=(
            f"role={str(vacancy.get('role', 'Unknown'))[:160]}; "
            f"cv={str(memory_context.get('current_cv_version', 'Unknown'))[:80]}"
        ),
        output_summary=(
            f"decision={assessment.decision}; "
            f"reason={assessment.reason[:300]}"
        ),
        score=vacancy.get("skill_match_score"),
    )
    return assessment
