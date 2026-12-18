
import uuid
import re
import os
from datetime import datetime, timezone
from pathlib import Path

from hiretrail.config import OUTPUT_DIR, ROOT_DIR
from hiretrail.memory.agent_memory import (
    get_application_kits,
    get_pending_actions,
    initialize_agent_memory,
    mark_action_executed,
    update_kit_export_path,
)
from hiretrail.memory.database import (
    atomic_transaction,
    initialize_db,
    log_execution,
    save_evidence,
)


ALLOWED_ACTIONS = {
    "review_vacancy",
    "investigate_skill_gaps",
}

MAX_FIELD_LENGTH = 2000


def _safe_path_component(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip(".-")
    return cleaned or "unknown"


def format_application_kit_markdown(kit, job_id, company, role):
    """Render a persisted kit as Markdown without writing it to disk."""
    job_id = _clean_text(job_id, "Unknown job", 200).replace("\n", " ")
    company = _clean_text(company, "Unknown company", 200).replace("\n", " ")
    role = _clean_text(role, "Unknown role", 200).replace("\n", " ")
    gaps = kit["gap_analysis"]
    matched_skills = gaps.get("matched_skills", [])
    skill_gaps = gaps.get("skill_gaps", [])
    matched_keywords = gaps.get("matched_keywords", matched_skills)
    missing_keywords = gaps.get("missing_keywords", skill_gaps)
    projects = gaps.get("matched_projects", [])
    project_lines = []
    for project in projects:
        if isinstance(project, dict):
            title = _clean_text(project.get("title"), "Untitled project", 200)
            details = _clean_text(project.get("description"), "", 800)
            mapped = project.get("matched_skills", [])
            project_lines.append(
                f"- **{title}**: {details}"
                + (f" (skills: {', '.join(mapped)})" if mapped else "")
            )
    if not project_lines:
        project_lines = ["- No directly matched CV projects were recorded."]

    bullets = "\n".join(
        f"- {_clean_text(item, '', 1200)}"
        for item in kit["tailored_bullets"]
    ) or "- No tailored bullets were recorded."
    questions = "\n".join(
        f"{index}. {_clean_text(item, '', 500)}"
        for index, item in enumerate(kit["interview_prep"], start=1)
    ) or "No interview questions were recorded."
    notes = "\n".join(
        f"- {_clean_text(note, '', 1000)}"
        for note in kit["critic_notes"]
    ) or "- No critic flags."
    content = "\n".join([
        f"# Application Kit: {company} - {role}",
        "",
        "## Job Summary",
        f"- Job ID: {job_id}",
        f"- Company: {company}",
        f"- Role: {role}",
        "",
        "## Skill & Project Gap Analysis",
        f"- ATS keyword match: {gaps.get('ats_score', 0)}%",
        f"- Matched skills: {', '.join(matched_skills) or 'None'}",
        f"- Skill gaps: {', '.join(skill_gaps) or 'None'}",
        f"- Matched keywords: {', '.join(matched_keywords) or 'None'}",
        f"- Missing keywords: {', '.join(missing_keywords) or 'None'}",
        "- Matched projects:",
        *project_lines,
        f"- Framing strategy: {gaps.get('framing_strategy', 'Not provided')}",
        "",
        "## Tailored Resume Bullets",
        bullets,
        "",
        "## Cover Letter",
        kit["cover_letter"],
        "",
        "## LinkedIn Recruiter Note",
        _clean_text(kit.get("recruiter_dm"), "", 299),
        "",
        "## Cold Email",
        _clean_text(kit.get("cold_email"), "", 3000),
        "",
        "## Interview Prep Questions",
        questions,
        "",
        "## Critic Audit Score",
        f"- Score: {kit['critic_score']:.1f}/10",
        f"- Verdict: {kit['critic_verdict']}",
        f"- Revisions: {kit['revision_count']}",
        "- Notes:",
        notes,
        "",
    ])
    return content


def _export_application_kit(kit, profile_id, job_id, company, role):
    output_root = Path(
        os.environ.get("HIRETRAIL_OUTPUT_DIR") or OUTPUT_DIR
    ).expanduser().resolve()
    output_dir = output_root / "kits" / _safe_path_component(profile_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{_safe_path_component(job_id)}_application_kit.md"
    path = output_dir / filename
    content = format_application_kit_markdown(
        kit, job_id, company, role
    )
    path.write_text(content, encoding="utf-8")
    try:
        recorded_path = str(path.relative_to(ROOT_DIR))
    except ValueError:
        recorded_path = str(path)
    if not update_kit_export_path(
        kit["id"], recorded_path, profile_id
    ):
        raise RuntimeError("Could not record the exported application-kit path.")
    return recorded_path


def _clean_text(value, default, max_length=MAX_FIELD_LENGTH):
    """Convert a payload field to a bounded, printable string."""
    if value is None:
        value = default

    text = str(value)

    text = "".join(
        char for char in text
        if char.isprintable() or char in "\n\t"
    )

    text = text.strip()

    if not text:
        text = default

    return text[:max_length]


def _log_execution_safely(
    run_id,
    profile_id,
    action_id,
    job_id,
    status,
    output_summary="",
    error_message=None,
):
    """
    Record an execution attempt.

    Failed attempts receive unique keys; completed execution uses one
    stable key so duplicate success records are prevented.
    """
    try:
        log_execution(
            run_id=run_id,
            profile_id=profile_id,
            tool_name="action_executor",
            action="execute_approved_action",
            status=status,
            input_summary=(
                f"action_id={action_id}; job_id={job_id}"
            ),
            output_summary=output_summary,
            error_message=error_message,
            idempotency_key=(
                f"action-executor:{action_id}:executed"
                if status == "success"
                else (
                    f"action-executor:{action_id}:attempt:"
                    f"{run_id}:{datetime.now(timezone.utc).isoformat()}"
                )
            ),
        )
    except Exception as logging_error:
        # Logging failures should be visible without hiding the
        # original action result.
        print(
            "WARNING: Could not write execution log for action "
            f"{action_id}: {type(logging_error).__name__}: "
            f"{logging_error}"
        )


def execute_approved_actions(profile_id, action_ids=None):
    """
    Execute only approved, supported actions for one candidate.

    Execution records persistent review evidence. It does not submit
    applications, send messages, or contact employers.

    Args:
        profile_id: Candidate profile identifier.
        action_ids: Optional list, tuple, or set of action IDs to execute.
                    When omitted, all currently approved supported actions
                    returned by persistent memory are considered.

    Returns:
        A list of dictionaries describing each attempted action.
    """
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("profile_id must be a non-empty string.")

    profile_id = profile_id.strip()

    if action_ids is not None:
        if not isinstance(action_ids, (list, tuple, set)):
            raise ValueError("action_ids must be a list, tuple, or set.")

        normalized_ids = set()

        for action_id in action_ids:
            if isinstance(action_id, bool):
                raise ValueError("Action IDs must be positive integers.")

            try:
                normalized_id = int(action_id)
            except (TypeError, ValueError) as error:
                raise ValueError(
                    "Action IDs must be positive integers."
                ) from error

            if normalized_id <= 0:
                raise ValueError("Action IDs must be positive integers.")

            normalized_ids.add(normalized_id)

        action_ids = normalized_ids

    initialize_db()
    initialize_agent_memory()

    # Only retrieve actions whose current saved status is approved.
    approved_actions = get_pending_actions(
        profile_id,
        status="approved",
    )

    if not isinstance(approved_actions, list):
        raise ValueError(
            "Persistent memory returned an invalid approved-actions list."
        )

    if action_ids is not None:
        approved_actions = [
            action
            for action in approved_actions
            if action.get("id") in action_ids
        ]

    results = []

    for action in approved_actions:
        action_id = action.get("id")
        run_id = str(uuid.uuid4())
        job_id = action.get("job_id", "Unknown")

        try:
            if not isinstance(action_id, int) or isinstance(action_id, bool):
                raise ValueError("Saved action has an invalid ID.")

            action_type = action.get("action_type")
            payload = action.get("payload")

            if action_type not in ALLOWED_ACTIONS:
                raise ValueError("Unsupported action type.")

            if not isinstance(payload, dict):
                raise ValueError("Action payload must be a dictionary.")

            if not isinstance(job_id, str) or not job_id.strip():
                raise ValueError("Action has no valid job ID.")

            company = _clean_text(
                payload.get("company"),
                "Unknown company",
            )
            role = _clean_text(
                payload.get("role"),
                "Unknown role",
            )
            reason = _clean_text(
                payload.get("reason"),
                "No reason supplied",
            )
            next_step = _clean_text(
                payload.get("next_step"),
                "Review manually",
            )

            if action_type == "review_vacancy":
                evidence_type = "approved_vacancy_review"
                claim_prefix = "Approved vacancy review"
            else:
                evidence_type = "approved_skill_gap_investigation"
                claim_prefix = "Approved skill-gap investigation"

            claim = (
                f"{claim_prefix}; "
                f"action_id={action_id}; "
                f"job_id={job_id}; "
                f"company={company}; "
                f"role={role}; "
                f"reason={reason}; "
                f"next_step={next_step}"
            )

            application_kit = None
            kit_id = payload.get("kit_id")
            for candidate in get_application_kits(profile_id, job_id):
                if kit_id is None or candidate["id"] == kit_id:
                    application_kit = candidate
                    break
            if application_kit is not None:
                exported_path = _export_application_kit(
                    application_kit,
                    profile_id,
                    job_id,
                    company,
                    role,
                )
                claim += (
                    f"; application_kit_id={application_kit['id']}; "
                    f"critic_score={application_kit['critic_score']:.1f}/10; "
                    f"critic_verdict={application_kit['critic_verdict']}; "
                    f"revision_count={application_kit['revision_count']}; "
                    f"exported_path={exported_path}; "
                    "verified_summary="
                    f"{len(application_kit['tailored_bullets'])} tailored "
                    "bullets, "
                    f"{len(application_kit['interview_prep'])} interview "
                    "questions."
                )

            # Record the work performed by this controlled action.
            # save_evidence is expected to handle duplicate evidence
            # according to its database implementation.
            with atomic_transaction() as connection:
                evidence_saved = save_evidence(
                    profile_id=profile_id,
                    evidence_type=evidence_type,
                    source_name=f"{company} - {role}",
                    claim=claim,
                    connection=connection,
                )
                marked_executed = mark_action_executed(
                    action_id,
                    "Persistent review evidence recorded.",
                    connection=connection,
                )
                if not marked_executed:
                    raise RuntimeError(
                        "Could not mark the action as executed; "
                        "the evidence write was rolled back."
                    )

            message = (
                "Approved review action executed; "
                "persistent evidence was recorded."
            )

            _log_execution_safely(
                run_id=run_id,
                profile_id=profile_id,
                action_id=action_id,
                job_id=job_id,
                status="success",
                output_summary=(
                    f"evidence_saved={evidence_saved}; status=executed"
                ),
            )

            results.append({
                "action_id": action_id,
                "success": True,
                "status": "executed",
                "evidence_saved": evidence_saved,
                "message": message,
            })

        except Exception as error:
            error_message = (
                f"{type(error).__name__}: {error}"
            )

            _log_execution_safely(
                run_id=run_id,
                profile_id=profile_id,
                action_id=action_id,
                job_id=job_id,
                status="failed",
                error_message=error_message,
            )

            results.append({
                "action_id": action_id,
                "success": False,
                "status": "failed",
                "message": error_message,
            })

    return results
