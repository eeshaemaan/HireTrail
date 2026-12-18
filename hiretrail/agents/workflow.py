import time
import uuid
from dataclasses import asdict
from urllib.parse import quote

from hiretrail.config import normalize_feedback_type
from hiretrail.memory.agent_memory import (
    supersede_pending_actions,
    initialize_agent_memory,
    initialize_preferences,
    get_preferences,
    get_feedback,
    get_pending_actions,
    start_review_cycle,
    finish_review_cycle,
    save_agent_decision,
    create_pending_action,
    save_application_kit,
    update_pending_action_payload,
)

from hiretrail.memory.cv_memory import (
    initialize_cv_memory,
    save_cv_version,
    get_cv_versions,
    register_new_cv_version,
)

from hiretrail.memory.database import (
    initialize_db,
    log_execution,
)
from hiretrail.memory.semantic_memory import recall_similar_episodes
from hiretrail.eval.judge import (
    estimate_tokens,
    record_cycle_telemetry,
)

from hiretrail.tools.external_job_tool import retrieve_and_save_external_jobs

from hiretrail.agents.llm_decision import (
    request_job_decision,
    build_trusted_evidence,
    _validate_decision,
)

from hiretrail.tools.matching import analyze_vacancies
from hiretrail.tools.reader import read_candidate_profile, read_vacancies
from hiretrail.agents.state import JobPipelineState, ScoutAssessment
from hiretrail.agents.scout_agent import run_scout_agent
from hiretrail.agents.gap_analyzer_agent import run_gap_analyzer_agent
from hiretrail.agents.tailor_agent import run_tailor_agent
from hiretrail.agents.critic_agent import run_critic_agent
from hiretrail.agents.offline_model import offline_decision


EXPLICIT_SKIP_FEEDBACK_TYPES = {
    "rejection",
    "not_interested",
    "not interested",
    "avoid",
    "do_not_recommend",
    "do not recommend",
    "irrelevant",
    "skip",
    "user_opt_out",
}

MAX_FEEDBACK_ITEMS_FOR_CONTEXT = 50


def _adapt_profile(profile, preferences):
    """Apply saved preferences to a copy of the candidate profile."""
    adapted = dict(profile)

    adapted["target_roles"] = list(
        preferences["target_roles"]
    )

    old_preferences = profile.get("preferences", {})

    if not isinstance(old_preferences, dict):
        old_preferences = {}

    adapted["preferences"] = dict(old_preferences)

    adapted["preferences"]["work_modes"] = list(
        preferences["work_modes"]
    )

    adapted["preferences"]["minimum_match_score"] = (
        preferences["minimum_match_score"]
    )

    adapted["cv_version"] = preferences["cv_version"]

    return adapted


def _register_current_cv(profile, preferences):
    """
    Ensure the selected CV version exists in persistent CV memory.

    Existing CV versions are preserved rather than overwritten.
    """
    initialize_cv_memory()

    profile_id = profile.get("profile_id", "default")
    profile_cv_version = profile.get("cv_version", "cv_v1")

    cv_versions = get_cv_versions(profile_id)

    if not cv_versions:
        save_cv_version(
            profile_id=profile_id,
            cv_version=profile_cv_version,
            skills=profile.get("skills", []),
            summary=(
                "Initial CV version registered from the "
                "candidate profile."
            ),
        )

        cv_versions = get_cv_versions(profile_id)

    selected_version = (
        preferences.get("cv_version")
        or profile_cv_version
    )

    version_exists = any(
        item.get("cv_version") == selected_version
        for item in cv_versions
    )

    if not version_exists:
        raise ValueError(
            f"The selected CV version '{selected_version}' "
            "is not registered. Register its skills before "
            "selecting it."
        )

    return cv_versions


def register_candidate_cv_update(
    profile_id,
    new_cv_version,
    new_skills,
    summary="",
):
    """Register a new CV version without overwriting earlier versions."""
    initialize_cv_memory()

    return register_new_cv_version(
        profile_id=profile_id,
        cv_version=new_cv_version,
        skills=new_skills,
        summary=summary,
    )


def _normalize_external_job(job):
    """Convert a saved external vacancy into matching-module format."""
    return {
        "job_id": job["job_id"],
        "company": job["company"],
        "role": job["role"],
        "required_skills": job.get("required_skills", []),
        "source": job.get("source", "external"),
        "source_url": next(
            (
                job.get(field)
                for field in ("source_url", "job_url", "url")
                if isinstance(job.get(field), str) and job.get(field).strip()
            ),
            None,
        ),
        "location": job.get("location"),
        "remote": job.get("remote"),
        "work_mode": job.get("work_mode"),
        "description": job.get("description", ""),
        "deadline": job.get("deadline"),
        "linkedin_search_url": (
            "https://www.linkedin.com/jobs/search/?keywords="
            + quote(str(job.get("role", "")), safe="")
        ),
        "rozee_search_url": (
            "https://www.rozee.pk/job/jsearch/q/"
            + quote(str(job.get("role", "")), safe="")
        ),
    }


def _memory_context(profile_id, preferences, job_id=None, vacancy=None):
    """
    Load persistent preferences, relevant feedback, and active CV skills.

    General feedback is relevant to every vacancy. Job-specific feedback
    is included only when it belongs to the vacancy being reviewed.
    """
    all_feedback = get_feedback(
        profile_id,
        limit=MAX_FEEDBACK_ITEMS_FOR_CONTEXT,
    )

    if job_id is None:
        relevant_feedback = all_feedback[:10]

    else:
        relevant_feedback = []

        for item in all_feedback:
            feedback_job_id = item.get("job_id")

            is_general = feedback_job_id in (None, "")

            is_for_this_job = (
                feedback_job_id is not None
                and str(feedback_job_id) == str(job_id)
            )

            if is_general or is_for_this_job:
                relevant_feedback.append(item)

        relevant_feedback = relevant_feedback[
            :MAX_FEEDBACK_ITEMS_FOR_CONTEXT
        ]

    cv_versions = get_cv_versions(profile_id)

    current_cv_version = (
        preferences.get("cv_version") or "cv_v1"
    )

    current_cv = next(
        (
            version
            for version in cv_versions
            if version.get("cv_version") == current_cv_version
        ),
        None,
    )

    if current_cv is None:
        raise ValueError(
            f"CV version '{current_cv_version}' was not found "
            "in persistent CV memory."
        )

    similar_past_feedback = []
    if isinstance(vacancy, dict):
        query_parts = [
            vacancy.get("role", ""),
            vacancy.get("company", ""),
            vacancy.get("description", ""),
            " ".join(
                item for item in vacancy.get("required_skills", [])
                if isinstance(item, str)
            ) if isinstance(vacancy.get("required_skills", []), list) else "",
        ]
        query_text = " ".join(
            item.strip() for item in query_parts
            if isinstance(item, str) and item.strip()
        )
        if query_text:
            similar_past_feedback = recall_similar_episodes(
                profile_id,
                query_text[:4000],
                top_k=3,
            )

    return {
        "target_roles": list(preferences["target_roles"]),
        "work_modes": list(preferences["work_modes"]),
        "minimum_match_score": preferences["minimum_match_score"],
        "cv_version": current_cv_version,
        "current_cv_version": current_cv_version,
        "current_cv_skills": current_cv.get("skills", []),
        "cv_versions": cv_versions,
        "feedback": relevant_feedback,
        "similar_past_feedback": similar_past_feedback,
    }


def _has_explicit_opt_out(memory_context):
    """Check whether candidate feedback explicitly rejects a vacancy."""
    for item in memory_context.get("feedback", []):
        feedback_type = normalize_feedback_type(
            item.get("feedback_type", "")
        )

        if feedback_type in EXPLICIT_SKIP_FEEDBACK_TYPES:
            return True

    for episode in memory_context.get("similar_past_feedback", []):
        metadata = episode.get("metadata", {})
        if (
            episode.get("source_type") == "feedback"
            and isinstance(metadata, dict)
            and normalize_feedback_type(
                metadata.get("feedback_type", "")
            ) == "rejection"
        ):
            return True

    return False


def _apply_memory_rules(decision, memory_context):
    """Apply explicit user opt-outs after validating the model response."""
    if not _has_explicit_opt_out(memory_context):
        return decision

    updated = dict(decision)

    updated["decision"] = "skip_vacancy"

    updated["reason"] = (
        "Skipped because saved user feedback explicitly says "
        "not to recommend this vacancy."
    )

    updated["next_step"] = (
        "Do not queue an action for this vacancy."
    )

    return updated


def _enforce_current_preferences(decision, vacancy, preferences):
    """
    Enforce the current target-role preferences.

    Saved current preferences take priority over older preferences.
    """
    if vacancy.get("target_role_match") is False:
        updated = dict(decision)
        updated["decision"] = "skip_vacancy"
        updated["reason"] = (
            "Skipped because the vacancy does not match the current "
            "target-role preferences: "
            + (", ".join(preferences["target_roles"]) or "None")
            + "."
        )
        updated["next_step"] = (
            "Review the saved target-role preferences if you want "
            "to consider this type of vacancy."
        )
        return updated

    if vacancy.get("work_mode_match") is False:
        updated = dict(decision)
        updated["decision"] = "skip_vacancy"
        updated["reason"] = (
            "Skipped because the vacancy does not match the current "
            "work-mode preferences: "
            + (", ".join(preferences["work_modes"]) or "None")
            + "."
        )
        updated["next_step"] = (
            "Review the saved work-mode preferences if you want "
            "to consider this vacancy."
        )
        return updated

    return decision


def _action_for_decision(decision):
    """Map an LLM decision to an action requiring user approval."""
    if decision == "save_for_review":
        return "review_vacancy"

    if decision == "investigate_gaps":
        return "investigate_skill_gaps"

    return None


def _validate_workflow_decision(
    decision,
    profile,
    vacancy,
    memory_context,
):
    """
    Apply the same schema and evidence validation to every decision.

    This also validates results from injected decision functions used
    during testing, rather than trusting them automatically.
    """
    trusted_evidence = build_trusted_evidence(
        profile,
        vacancy,
        memory_context,
    )

    return _validate_decision(
        decision,
        trusted_evidence,
    )


def _log_job_failure(run_id, profile_id, job_id, error):
    """Log an individual vacancy failure without hiding its cause."""
    log_execution(
        run_id=run_id,
        profile_id=profile_id,
        tool_name="agent_workflow",
        action=f"decide:{job_id}",
        status="failed",
        input_summary=f"job_id={job_id}",
        error_message=(
            f"{type(error).__name__}: {error}"
        ),
        idempotency_key=f"{run_id}:failure:{job_id}",
    )


def _find_existing_pending_action(
    profile_id,
    job_id,
    action_type,
):
    """Find an existing pending action for the same vacancy and type."""
    pending_actions = get_pending_actions(
        profile_id,
        status="pending",
    )

    for item in pending_actions:
        same_job = (
            str(item.get("job_id", "")) == str(job_id)
        )

        same_action_type = (
            item.get("action_type") == action_type
        )

        if same_job and same_action_type:
            return item

    return None


def _queue_approval_action(
    profile_id,
    run_id,
    job,
    action_type,
    decision,
    cv_version,
    application_kit=None,
):
    """
    Reuse an existing pending action or create one new action.

    The action is only queued for approval. This function does not
    submit applications or contact employers.
    """
    job_id = str(job.get("job_id", "")).strip()

    existing_action = _find_existing_pending_action(
        profile_id,
        job_id,
        action_type,
    )

    kit_fields = {}
    if application_kit is not None:
        kit_fields = {
            "kit_id": application_kit["id"],
            "critic_score": application_kit["critic_score"],
            "critic_verdict": application_kit["critic_verdict"],
            "revision_count": application_kit["revision_count"],
        }

    if existing_action is not None:
        if kit_fields:
            existing_action["payload"].update(kit_fields)
            update_pending_action_payload(
                existing_action["id"],
                profile_id,
                existing_action["payload"],
            )
        return existing_action, False

    payload = {
        "company": job.get("company", "Unknown"),
        "role": job.get("role", "Unknown"),
        "reason": decision["reason"],
        "evidence_used": decision["evidence_used"],
        "next_step": decision["next_step"],
        "cv_version": cv_version,
        "skill_match_score": job.get(
            "skill_match_score",
            job.get("score", 0),
        ),
        **kit_fields,
    }

    action = create_pending_action(
        profile_id=profile_id,
        run_id=run_id,
        job_id=job_id,
        action_type=action_type,
        payload=payload,
        idempotency_key=(
            f"{run_id}:{job_id}:{action_type}"
        ),
    )

    created_in_this_run = bool(
        action
        and action.get("status") == "pending"
        and str(action.get("run_id", "")) == str(run_id)
    )

    return action, created_in_this_run


def _stateless_context(profile):
    """Context used when memory retrieval is disabled (experiments only).

    Only the static candidate file is used: no saved preferences,
    no saved feedback and no later CV versions.
    """
    prefs = profile.get("preferences", {})

    return {
        "target_roles": list(profile["target_roles"]),
        "work_modes": list(prefs.get("work_modes", [])),
        "minimum_match_score": prefs.get("minimum_match_score", 0),
        "cv_version": profile["cv_version"],
        "current_cv_version": profile["cv_version"],
        "current_cv_skills": list(profile["skills"]),
        "cv_versions": [],
        "feedback": [],
        "similar_past_feedback": [],
    }


def run_review_cycle(
    max_jobs=5,
    include_external=False,
    decision_function=None,
    use_memory=True,
    profile_data=None,
    job_location=None,
):
    """
    Run one persistent HireTrail review cycle.

    Workflow:
    1. Load the candidate profile and persistent preferences.
    2. Load the active CV version from persistent memory.
    3. Start and log a review cycle.
    4. Load local vacancies and optionally retrieve external jobs.
    5. Match vacancies against the active CV skills.
    6. Ask the LLM to decide what to do with each eligible vacancy.
    7. Validate each decision and enforce saved user preferences.
    8. Persist decisions and queue approval-gated actions.
    9. Record errors and finish the review cycle.

    use_memory=False is a diagnostic switch for the memory comparison:
    saved preferences, feedback and CV versions are not retrieved and
    only the static profile file is used.

    profile_data lets a caller supply a profile dictionary instead of
    reading data/candidate_profile.json (used for isolation tests).

    The agent never submits applications or contacts employers itself.
    """
    if (
        not isinstance(max_jobs, int)
        or isinstance(max_jobs, bool)
        or max_jobs < 1
    ):
        raise ValueError(
            "max_jobs must be a positive integer."
        )

    if not isinstance(include_external, bool):
        raise ValueError(
            "include_external must be True or False."
        )

    cycle_started = time.perf_counter()
    telemetry_counts = {
        "kits_generated": 0,
        "reflection_revisions": 0,
        "semantic_recalls_triggered": 0,
        "estimated_tokens": 0,
    }
    critic_scores = []

    offline_mode = decision_function is not None
    if decision_function is None:
        decision_function = request_job_decision

    model_stats = {"calls": 0, "seconds": 0.0}
    raw_decision_function = decision_function

    def decision_function(*args, **kwargs):
        started = time.perf_counter()
        model_stats["calls"] += 1

        try:
            return raw_decision_function(*args, **kwargs)
        finally:
            model_stats["seconds"] += time.perf_counter() - started

    run_id = str(uuid.uuid4())

    cycle = None
    profile_id = None

    initialize_db()
    initialize_agent_memory()

    try:
        # Step 1: Load the candidate profile and saved preferences.
        profile = (
            profile_data
            if profile_data is not None
            else read_candidate_profile()
        )
        profile_id = profile["profile_id"]

        if use_memory:
            initialize_preferences(profile)

            preferences = get_preferences(profile_id)

        else:
            preferences = _stateless_context(profile)

        active_profile = _adapt_profile(
            profile,
            preferences,
        )

        # Step 2: Ensure the active CV version exists.
        if use_memory:
            _register_current_cv(
                profile,
                preferences,
            )

            active_cv_context = _memory_context(
                profile_id,
                preferences,
            )

        else:
            active_cv_context = _stateless_context(profile)

        active_cv_skills = active_cv_context[
            "current_cv_skills"
        ]

        active_cv_version = active_cv_context[
            "current_cv_version"
        ]

        # Step 3: Start a persistent review cycle.
        cycle = start_review_cycle(profile_id)

        # Step 4: Load the local demonstration vacancies.
        local_vacancies = read_vacancies()

        # Step 5: Optionally retrieve external vacancies.
        external_vacancies = []
        external_fallback_used = False

        if include_external:
            retrieval = retrieve_and_save_external_jobs(
                profile_id,
                limit=max_jobs,
                roles=active_profile.get("target_roles", []),
                location=job_location,
            )

            if not retrieval.get("success"):
                raise RuntimeError(
                    "External job retrieval failed: "
                    + str(
                        retrieval.get(
                            "error",
                            "Unknown retrieval error",
                        )
                    )
                )

            external_fallback_used = retrieval.get(
                "fallback_used", False
            )
            for saved_job in retrieval.get("jobs", []):
                external_vacancies.append(
                    _normalize_external_job(saved_job)
                )

        # External vacancies are considered first when requested.
        # Local vacancies remain available after external vacancies.
        if include_external:
            vacancies = (
                external_vacancies + local_vacancies
            )
        else:
            vacancies = local_vacancies

        # Remove duplicate IDs while preserving their original order.
        unique_vacancies = []
        seen_ids = set()

        for vacancy in vacancies:
            job_id = str(
                vacancy.get("job_id", "")
            ).strip()

            if not job_id or job_id in seen_ids:
                continue

            seen_ids.add(job_id)
            unique_vacancies.append(vacancy)

        # Step 6: Match vacancies against skills in the selected CV.
        analyzed = analyze_vacancies(
            active_profile,
            unique_vacancies,
            cv_skills=active_cv_skills,
            cv_version=active_cv_version,
        )

        minimum_score = preferences[
            "minimum_match_score"
        ]

        eligible = [
            job
            for job in analyzed
            if job.get(
                "score",
                job.get("skill_match_score", 0),
            ) >= minimum_score
        ]

        analyzed = eligible[:max_jobs]

        results = {
            "success": True,
            "run_id": run_id,
            "profile_id": profile_id,
            "cycle_id": cycle["id"],
            "cycle_number": cycle["cycle_number"],
            "cv_version": active_cv_version,
            "jobs_considered": len(analyzed),
            "decisions_saved": 0,
            "pending_actions_created": 0,
            "skipped": 0,
            "errors": [],
            "results": [],
            "external_fallback_used": external_fallback_used,
        }
        telemetry_counts["total_vacancies"] = len(analyzed)

        log_execution(
            run_id=run_id,
            profile_id=profile_id,
            tool_name="agent_workflow",
            action="start_review_cycle",
            status="success",
            input_summary=(
                f"max_jobs={max_jobs}; "
                f"include_external={include_external}; "
                f"cv_version={active_cv_version}"
            ),
            output_summary=(
                f"cycle_number={cycle['cycle_number']}; "
                f"cv_skills={len(active_cv_skills)}; "
                f"jobs_selected={len(analyzed)}"
            ),
            idempotency_key=f"{run_id}:start",
        )

        # Step 7: Review each eligible vacancy independently.
        for job in analyzed:
            job_id = str(
                job.get("job_id", "")
            ).strip()

            try:
                # Retrieve relevant persistent feedback for this job.
                if use_memory:
                    job_memory_context = _memory_context(
                        profile_id,
                        preferences,
                        job_id=job_id,
                        vacancy=job,
                    )

                    log_execution(
                        run_id=run_id,
                        profile_id=profile_id,
                        tool_name="memory",
                        action=f"retrieve:{job_id}",
                        status="success",
                        input_summary=f"job_id={job_id}",
                        output_summary=(
                            "feedback_items="
                            f"{len(job_memory_context['feedback'])}; "
                            "target_roles="
                            f"{'|'.join(job_memory_context['target_roles'])}; "
                            "cv_version="
                            f"{job_memory_context['current_cv_version']}"
                        ),
                        idempotency_key=f"{run_id}:memory_read:{job_id}",
                    )

                else:
                    job_memory_context = _stateless_context(profile)

                if job_memory_context.get("similar_past_feedback"):
                    telemetry_counts["semantic_recalls_triggered"] += 1

                # The LLM makes a decision using the vacancy and memory.
                scout = run_scout_agent(
                    run_id=run_id,
                    profile=active_profile,
                    vacancy=job,
                    memory_context=job_memory_context,
                    decision_function=decision_function,
                    offline_mode=offline_mode,
                )

                decision = asdict(scout)

                # Apply deterministic user-preference safeguards.
                decision = _apply_memory_rules(
                    decision,
                    job_memory_context,
                )

                telemetry_counts["estimated_tokens"] += estimate_tokens({
                    "vacancy": job,
                    "memory_context": job_memory_context,
                    "decision": decision,
                })

                decision = _enforce_current_preferences(
                    decision,
                    job,
                    preferences,
                )

                # Step 8: Persist the validated decision.
                saved = save_agent_decision(
                    profile_id,
                    run_id,
                    job_id,
                    decision,
                )

                if saved:
                    results["decisions_saved"] += 1

                log_execution(
                    run_id=run_id,
                    profile_id=profile_id,
                    tool_name="memory",
                    action=f"write_decision:{job_id}",
                    status="success" if saved else "duplicate_skipped",
                    output_summary=f"decision={decision['decision']}",
                    idempotency_key=f"{run_id}:memory_write:{job_id}",
                )

                action_type = _action_for_decision(
                    decision["decision"]
                )

                application_kit = None
                if action_type is not None:
                    cv_record = next(
                        (
                            version
                            for version in active_cv_context.get(
                                "cv_versions", []
                            )
                            if version.get("cv_version") == active_cv_version
                        ),
                        None,
                    )
                    if cv_record is None:
                        cv_record = {
                            "cv_version": active_cv_version,
                            "skills": list(active_cv_skills),
                            "projects": profile.get("projects", []),
                            "raw_text": profile.get("raw_text", ""),
                            "summary": profile.get("summary", ""),
                        }

                    pipeline = JobPipelineState(
                        profile=active_profile,
                        cv_record=cv_record,
                        vacancy=job,
                        memory_context=job_memory_context,
                        scout=ScoutAssessment(**decision),
                    )
                    pipeline.traces.append({
                        "agent_name": "scout",
                        "iteration": 1,
                        "handoff": asdict(pipeline.scout),
                    })
                    pipeline.gap_report = run_gap_analyzer_agent(
                        run_id,
                        profile_id,
                        job,
                        cv_record,
                        offline_mode=offline_mode,
                    )
                    pipeline.traces.append({
                        "agent_name": "gap_analyzer",
                        "iteration": 1,
                        "handoff": asdict(pipeline.gap_report),
                    })

                    critic_feedback = None
                    max_revisions = 2
                    for iteration in range(1, max_revisions + 2):
                        pipeline.draft = run_tailor_agent(
                            run_id,
                            profile_id,
                            job,
                            cv_record,
                            pipeline.gap_report,
                            critic_feedback=critic_feedback,
                            iteration=iteration,
                            offline_mode=offline_mode,
                            memory_context=job_memory_context,
                        )
                        pipeline.critic = run_critic_agent(
                            run_id,
                            profile_id,
                            job,
                            cv_record,
                            pipeline.draft,
                            iteration=iteration,
                            offline_mode=offline_mode,
                        )
                        pipeline.traces.extend([
                            {
                                "agent_name": "tailor",
                                "iteration": iteration,
                                "handoff": asdict(pipeline.draft),
                            },
                            {
                                "agent_name": "critic",
                                "iteration": iteration,
                                "handoff": asdict(pipeline.critic),
                            },
                        ])
                        if (
                            pipeline.critic.passed
                            or pipeline.revision_count >= max_revisions
                        ):
                            break
                        pipeline.revision_count += 1
                        critic_feedback = (
                            pipeline.critic.revision_feedback
                        )

                    gap_analysis = {
                        "matched_skills": pipeline.gap_report.matched_skills,
                        "matched_projects": pipeline.gap_report.matched_projects,
                        "skill_gaps": pipeline.gap_report.missing_skills,
                        "ats_score": pipeline.gap_report.ats_score,
                        "matched_keywords": pipeline.gap_report.matched_keywords,
                        "missing_keywords": pipeline.gap_report.missing_keywords,
                        "cv_version": active_cv_version,
                        "framing_strategy": (
                            pipeline.gap_report.gap_mitigation_plan
                        ),
                    }
                    critic_notes = (
                        pipeline.critic.hallucination_flags
                        + pipeline.critic.injection_flags
                    )
                    if pipeline.critic.revision_feedback:
                        critic_notes.append(
                            pipeline.critic.revision_feedback
                        )
                    application_kit = save_application_kit(
                        profile_id=profile_id,
                        run_id=run_id,
                        job_id=job_id,
                        gap_analysis=gap_analysis,
                        tailored_bullets=pipeline.draft.resume_bullets,
                        cover_letter=pipeline.draft.cover_letter,
                        interview_prep=pipeline.draft.interview_questions,
                        critic_score=pipeline.critic.score,
                        critic_verdict=(
                            "passed" if pipeline.critic.passed else "flagged"
                        ),
                        revision_count=pipeline.revision_count,
                        critic_notes=critic_notes,
                        recruiter_dm=pipeline.draft.recruiter_dm,
                        cold_email=pipeline.draft.cold_email,
                    )
                    telemetry_counts["kits_generated"] += 1
                    telemetry_counts["reflection_revisions"] += (
                        pipeline.revision_count
                    )
                    critic_scores.append(pipeline.critic.score)
                    telemetry_counts["estimated_tokens"] += estimate_tokens({
                        "gap_report": asdict(pipeline.gap_report),
                        "draft": asdict(pipeline.draft),
                        "critic": asdict(pipeline.critic),
                    })

                action = None

                # A changed decision closes older stale pending actions
                # for this vacancy (history is kept as 'rejected').
                superseded = supersede_pending_actions(
                    profile_id,
                    job_id,
                    action_type,
                    f"Superseded by run {run_id}: decision is now "
                    f"{decision['decision']}.",
                )

                if superseded:
                    log_execution(
                        run_id=run_id,
                        profile_id=profile_id,
                        tool_name="memory",
                        action=f"supersede_actions:{job_id}",
                        status="success",
                        output_summary=f"closed={superseded}",
                        idempotency_key=(
                            f"{run_id}:supersede:{job_id}"
                        ),
                    )

                if action_type is None:
                    results["skipped"] += 1

                else:
                    # Create at most one pending action for this job
                    # and action type. Existing pending actions are reused.
                    action, created = _queue_approval_action(
                        profile_id=profile_id,
                        run_id=run_id,
                        job=job,
                        action_type=action_type,
                        decision=decision,
                        cv_version=active_cv_version,
                        application_kit=application_kit,
                    )

                    if created:
                        results[
                            "pending_actions_created"
                        ] += 1

                # Log the LLM decision and resulting action.
                log_execution(
                    run_id=run_id,
                    profile_id=profile_id,
                    tool_name="llm_decision",
                    action=f"decide:{job_id}",
                    status="success",
                    input_summary=(
                        f"{job.get('company')} / "
                        f"{job.get('role')}; "
                        f"cv_version={active_cv_version}; "
                        f"match_score={job.get('score', job.get('skill_match_score', 0))}"
                    ),
                    output_summary=(
                        f"decision={decision['decision']}; "
                        f"action={action_type or 'none'}"
                    ),
                    idempotency_key=(
                        f"{run_id}:decision:{job_id}"
                    ),
                )

                results["results"].append({
                    "job_id": job_id,
                    "company": job.get("company"),
                    "role": job.get("role"),
                    "score": job.get(
                        "score",
                        job.get("skill_match_score", 0),
                    ),
                    "cv_version": active_cv_version,
                    "matching_skills": job.get(
                        "matching_skills",
                        [],
                    ),
                    "missing_skills": job.get(
                        "missing_skills",
                        [],
                    ),
                    "decision": decision["decision"],
                    "reason": decision["reason"],
                    "similar_past_feedback": job_memory_context.get(
                        "similar_past_feedback", []
                    ),
                    "pending_action": action,
                    "application_kit": (
                        {
                            "kit_id": application_kit["id"],
                            "critic_score": application_kit["critic_score"],
                            "critic_verdict": application_kit["critic_verdict"],
                            "revision_count": application_kit[
                                "revision_count"
                            ],
                        }
                        if application_kit is not None else None
                    ),
                })

            except Exception as error:
                # One failed vacancy should not stop other vacancies.
                results["errors"].append({
                    "job_id": job_id,
                    "error": (
                        f"{type(error).__name__}: {error}"
                    ),
                })

                _log_job_failure(
                    run_id,
                    profile_id,
                    job_id,
                    error,
                )

        # Step 9: Determine the overall cycle status.
        error_count = len(results["errors"])

        if error_count == 0:
            cycle_status = "completed"

        elif results["decisions_saved"] > 0:
            cycle_status = "partial"

        else:
            cycle_status = "failed"

        summary = (
            f"Reviewed {results['jobs_considered']} jobs; "
            f"saved {results['decisions_saved']} decisions; "
            f"queued {results['pending_actions_created']} new "
            f"pending actions; skipped {results['skipped']}; "
            f"errors {error_count}; status={cycle_status}."
        )

        finish_review_cycle(
            cycle["id"],
            summary,
            status=cycle_status,
        )

        log_execution(
            run_id=run_id,
            profile_id=profile_id,
            tool_name="agent_workflow",
            action="finish_review_cycle",
            status=cycle_status,
            output_summary=summary,
            idempotency_key=f"{run_id}:finish",
        )

        telemetry = {
            "total_vacancies": telemetry_counts.get(
                "total_vacancies", 0
            ),
            "kits_generated": telemetry_counts["kits_generated"],
            "avg_critic_score": (
                sum(critic_scores) / len(critic_scores)
                if critic_scores else 0.0
            ),
            "reflection_revisions": telemetry_counts[
                "reflection_revisions"
            ],
            "semantic_recalls_triggered": telemetry_counts[
                "semantic_recalls_triggered"
            ],
            "estimated_tokens": telemetry_counts["estimated_tokens"],
            "latency_ms": round(
                (time.perf_counter() - cycle_started) * 1000, 3
            ),
        }
        record_cycle_telemetry(profile_id, run_id, telemetry)

        results["model_calls"] = model_stats["calls"]
        results["model_seconds"] = round(model_stats["seconds"], 4)
        results["telemetry"] = telemetry
        results["use_memory"] = use_memory
        results["status"] = cycle_status
        results["success"] = cycle_status != "failed"
        results["summary"] = summary

        return results

    except Exception as error:
        safe_message = (
            f"{type(error).__name__}: {error}"
        )

        if cycle is not None:
            finish_review_cycle(
                cycle["id"],
                f"Review cycle failed: {safe_message}",
                status="failed",
            )

        if profile_id:
            log_execution(
                run_id=run_id,
                profile_id=profile_id,
                tool_name="agent_workflow",
                action="run_review_cycle",
                status="failed",
                input_summary=(
                    f"max_jobs={max_jobs}; "
                    f"include_external={include_external}"
                ),
                error_message=safe_message,
                idempotency_key=f"{run_id}:fatal",
            )

        return {
            "success": False,
            "status": "failed",
            "run_id": run_id,
            "error": safe_message,
        }