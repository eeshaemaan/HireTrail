
import json
import math
from datetime import datetime, timezone

from hiretrail.config import (
    ALLOWED_DECISIONS,
    FEEDBACK_TYPES,
    normalize_feedback_type,
)
from hiretrail.memory.database import (
    atomic_transaction,
    connect_db,
    initialize_db,
)


ALLOWED_CYCLE_STATUSES = {
    "running",
    "completed",
    "partial",
    "failed",
}

ALLOWED_ACTION_STATUSES = {
    "pending",
    "approved",
    "rejected",
    "executed",
}


def _now():
    """Return the current time in UTC."""
    return datetime.now(timezone.utc).isoformat()


def _required_text(value, field_name):
    """Validate a required text value."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} cannot be empty.")
    return value.strip()


def _string_list(values, field_name):
    """Validate a list containing non-empty strings."""
    if not isinstance(values, list):
        raise ValueError(f"{field_name} must be a list.")

    cleaned = []

    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"Every item in {field_name} must be non-empty text."
            )
        cleaned.append(value.strip())

    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")

    return cleaned


def initialize_agent_memory():
    """Create memory tables without deleting existing data."""
    with connect_db() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_preferences (
                profile_id TEXT PRIMARY KEY,
                target_roles_json TEXT NOT NULL,
                work_modes_json TEXT NOT NULL,
                minimum_match_score INTEGER NOT NULL,
                cv_version TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS preference_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                old_values_json TEXT,
                new_values_json TEXT NOT NULL,
                change_reason TEXT NOT NULL,
                changed_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                feedback_type TEXT NOT NULL,
                feedback_text TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS review_cycles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                cycle_number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                summary TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                UNIQUE (profile_id, cycle_number)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                reason TEXT NOT NULL,
                evidence_used_json TEXT NOT NULL,
                concerns_json TEXT NOT NULL,
                next_step TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (profile_id, run_id, job_id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS pending_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                resolution_note TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS application_kits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                gap_analysis_json TEXT NOT NULL,
                tailored_bullets_json TEXT NOT NULL,
                cover_letter TEXT NOT NULL,
                interview_prep_json TEXT NOT NULL,
                critic_score REAL NOT NULL,
                critic_verdict TEXT NOT NULL
                    CHECK (critic_verdict IN ('passed', 'flagged')),
                revision_count INTEGER NOT NULL DEFAULT 0,
                critic_notes_json TEXT NOT NULL,
                exported_path TEXT,
                recruiter_dm TEXT NOT NULL DEFAULT '',
                cold_email TEXT NOT NULL DEFAULT '',
                application_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                UNIQUE(profile_id, run_id, job_id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS agent_traces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                agent_name TEXT NOT NULL
                    CHECK (agent_name IN
                        ('scout', 'gap_analyzer', 'tailor', 'critic')),
                iteration INTEGER NOT NULL DEFAULT 1,
                input_summary TEXT NOT NULL,
                output_summary TEXT NOT NULL,
                score REAL,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_application_kits_profile_job
            ON application_kits(profile_id, job_id, created_at)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_agent_traces_profile_run_job
            ON agent_traces(profile_id, run_id, job_id, id)
        """)
        kit_columns = {
            row[1] for row in connection.execute(
                "PRAGMA table_info(application_kits)"
            ).fetchall()
        }
        for column, declaration in (
            ("recruiter_dm", "TEXT NOT NULL DEFAULT ''"),
            ("cold_email", "TEXT NOT NULL DEFAULT ''"),
            ("application_status", "TEXT NOT NULL DEFAULT 'pending'"),
        ):
            if column not in kit_columns:
                connection.execute(
                    f"ALTER TABLE application_kits ADD COLUMN "
                    f"{column} {declaration}"
                )

        # Database-level duplicate guard: at most one open (pending or
        # approved) action per candidate, vacancy and action type.
        # Older databases that already contain duplicates are left alone.
        try:
            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS ux_open_action
                ON pending_actions (profile_id, job_id, action_type)
                WHERE status IN ('pending', 'approved')
            """)
        except Exception:
            pass


def _read_preferences_row(row):
    """Convert a database row into a Python dictionary."""
    if row is None:
        return None

    return {
        "profile_id": row[0],
        "target_roles": json.loads(row[1]),
        "work_modes": json.loads(row[2]),
        "minimum_match_score": row[3],
        "cv_version": row[4],
        "updated_at": row[5],
    }


def get_preferences(profile_id):
    """Load saved preferences for one candidate."""
    profile_id = _required_text(profile_id, "Profile ID")

    with connect_db() as connection:
        row = connection.execute("""
            SELECT profile_id, target_roles_json, work_modes_json,
                   minimum_match_score, cv_version, updated_at
            FROM agent_preferences
            WHERE profile_id = ?
        """, (profile_id,)).fetchone()

    return _read_preferences_row(row)


def initialize_preferences(profile):
    """Save initial profile preferences only when none exist yet."""
    if not isinstance(profile, dict):
        raise ValueError("Profile must be a dictionary.")

    profile_id = _required_text(
        profile.get("profile_id"), "Profile ID"
    )
    target_roles = _string_list(
        profile.get("target_roles"), "Target roles"
    )

    preferences = profile.get("preferences")

    if not isinstance(preferences, dict):
        raise ValueError("Profile preferences must be a dictionary.")

    work_modes = _string_list(
        preferences.get("work_modes"), "Work modes"
    )
    minimum_score = preferences.get("minimum_match_score")
    cv_version = _required_text(
        profile.get("cv_version"), "CV version"
    )

    if (
        not isinstance(minimum_score, int)
        or isinstance(minimum_score, bool)
        or not 0 <= minimum_score <= 100
    ):
        raise ValueError(
            "Minimum match score must be between 0 and 100."
        )

    now = _now()

    with connect_db() as connection:
        connection.execute("""
            INSERT OR IGNORE INTO agent_preferences (
                profile_id, target_roles_json, work_modes_json,
                minimum_match_score, cv_version, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            profile_id,
            json.dumps(target_roles, ensure_ascii=False),
            json.dumps(work_modes, ensure_ascii=False),
            minimum_score,
            cv_version,
            now,
        ))

        row = connection.execute("""
            SELECT profile_id, target_roles_json, work_modes_json,
                   minimum_match_score, cv_version, updated_at
            FROM agent_preferences
            WHERE profile_id = ?
        """, (profile_id,)).fetchone()

    return _read_preferences_row(row)


def update_preferences(
    profile_id,
    target_roles=None,
    work_modes=None,
    minimum_match_score=None,
    cv_version=None,
    reason="Candidate preference update",
):
    """Update selected preferences and record the change history."""
    profile_id = _required_text(profile_id, "Profile ID")
    reason = _required_text(reason, "Change reason")

    current = get_preferences(profile_id)

    if current is None:
        raise ValueError(
            "Preferences do not exist. Initialize them from the profile first."
        )

    updated = {
        "target_roles": current["target_roles"],
        "work_modes": current["work_modes"],
        "minimum_match_score": current["minimum_match_score"],
        "cv_version": current["cv_version"],
    }

    if target_roles is not None:
        updated["target_roles"] = _string_list(
            target_roles, "Target roles"
        )

    if work_modes is not None:
        updated["work_modes"] = _string_list(
            work_modes, "Work modes"
        )

    if minimum_match_score is not None:
        if (
            not isinstance(minimum_match_score, int)
            or isinstance(minimum_match_score, bool)
            or not 0 <= minimum_match_score <= 100
        ):
            raise ValueError(
                "Minimum match score must be between 0 and 100."
            )

        updated["minimum_match_score"] = minimum_match_score

    if cv_version is not None:
        updated["cv_version"] = _required_text(
            cv_version, "CV version"
        )

    old_values = {key: current[key] for key in updated}

    if old_values == updated:
        return current

    now = _now()

    with connect_db() as connection:
        connection.execute("""
            UPDATE agent_preferences
            SET target_roles_json = ?,
                work_modes_json = ?,
                minimum_match_score = ?,
                cv_version = ?,
                updated_at = ?
            WHERE profile_id = ?
        """, (
            json.dumps(updated["target_roles"], ensure_ascii=False),
            json.dumps(updated["work_modes"], ensure_ascii=False),
            updated["minimum_match_score"],
            updated["cv_version"],
            now,
            profile_id,
        ))

        connection.execute("""
            INSERT INTO preference_history (
                profile_id, old_values_json, new_values_json,
                change_reason, changed_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            profile_id,
            json.dumps(old_values, ensure_ascii=False),
            json.dumps(updated, ensure_ascii=False),
            reason,
            now,
        ))

    return get_preferences(profile_id)


def get_preference_history(profile_id, limit=50):
    """Return recent preference changes for one profile."""
    profile_id = _required_text(profile_id, "Profile ID")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("Limit must be a positive integer.")
    with connect_db() as connection:
        rows = connection.execute("""
            SELECT id, old_values_json, new_values_json,
                   change_reason, changed_at
            FROM preference_history
            WHERE profile_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (profile_id, limit)).fetchall()
    return [
        {
            "id": row[0],
            "old_values": json.loads(row[1]) if row[1] else None,
            "new_values": json.loads(row[2]),
            "change_reason": row[3],
            "changed_at": row[4],
        }
        for row in rows
    ]


def record_feedback(profile_id, job_id, feedback_type, feedback_text):
    """Persist candidate feedback about a particular job."""
    initialize_db()
    profile_id = _required_text(profile_id, "Profile ID")
    job_id = _required_text(job_id, "Job ID")
    feedback_type = normalize_feedback_type(
        _required_text(feedback_type, "Feedback type")
    )
    if feedback_type not in FEEDBACK_TYPES:
        raise ValueError("Unsupported feedback type.")
    feedback_text = _required_text(feedback_text, "Feedback text")

    with connect_db() as connection:
        cursor = connection.execute("""
            INSERT INTO agent_feedback (
                profile_id, job_id, feedback_type,
                feedback_text, created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            profile_id,
            job_id,
            feedback_type,
            feedback_text,
            _now(),
        ))

        feedback_id = cursor.lastrowid

    with connect_db() as connection:
        decision_row = connection.execute("""
            SELECT decision, reason, evidence_used_json
            FROM agent_decisions
            WHERE profile_id = ? AND job_id = ?
            ORDER BY id DESC
            LIMIT 1
        """, (profile_id, job_id)).fetchone()
        external_row = connection.execute("""
            SELECT company, role, description
            FROM external_jobs
            WHERE profile_id = ? AND external_job_id = ?
            LIMIT 1
        """, (profile_id, job_id)).fetchone()

    job_context = [job_id]
    if decision_row:
        job_context.extend([
            decision_row[0],
            decision_row[1],
            *json.loads(decision_row[2]),
        ])
    if external_row:
        job_context.extend(value or "" for value in external_row)

    from hiretrail.memory.semantic_memory import store_episodic_memory

    store_episodic_memory(
        profile_id=profile_id,
        source_type="feedback",
        source_id=str(feedback_id),
        job_id=job_id,
        memory_text=(
            f"{feedback_type} feedback for "
            f"{' '.join(str(item) for item in job_context)}: "
            f"{feedback_text}"
        ),
        metadata={
            "feedback_type": feedback_type,
            "feedback_text": feedback_text,
            "job_context": job_context,
        },
    )
    return feedback_id


def get_feedback(profile_id, job_id=None, limit=50):
    """Retrieve recent feedback, optionally for one job."""
    profile_id = _required_text(profile_id, "Profile ID")

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        raise ValueError("Limit must be a positive integer.")

    with connect_db() as connection:
        if job_id is None:
            rows = connection.execute("""
                SELECT id, job_id, feedback_type, feedback_text, created_at
                FROM agent_feedback
                WHERE profile_id = ?
                ORDER BY id DESC
                LIMIT ?
            """, (profile_id, limit)).fetchall()
        else:
            job_id = _required_text(job_id, "Job ID")

            rows = connection.execute("""
                SELECT id, job_id, feedback_type, feedback_text, created_at
                FROM agent_feedback
                WHERE profile_id = ? AND job_id = ?
                ORDER BY id DESC
                LIMIT ?
            """, (profile_id, job_id, limit)).fetchall()

    return [
        {
            "id": row[0],
            "job_id": row[1],
            "feedback_type": row[2],
            "feedback_text": row[3],
            "created_at": row[4],
        }
        for row in rows
    ]


def start_review_cycle(profile_id):
    """Create the next numbered review cycle for a candidate."""
    profile_id = _required_text(profile_id, "Profile ID")

    with connect_db() as connection:
        row = connection.execute("""
            SELECT COALESCE(MAX(cycle_number), 0) + 1
            FROM review_cycles
            WHERE profile_id = ?
        """, (profile_id,)).fetchone()

        cycle_number = row[0]

        cursor = connection.execute("""
            INSERT INTO review_cycles (
                profile_id, cycle_number, status, summary, started_at
            )
            VALUES (?, ?, 'running', ?, ?)
        """, (
            profile_id,
            cycle_number,
            "Review cycle started",
            _now(),
        ))

        return {
            "id": cursor.lastrowid,
            "profile_id": profile_id,
            "cycle_number": cycle_number,
            "status": "running",
        }


def finish_review_cycle(cycle_id, summary, status="completed"):
    """Finish a cycle as completed, partial, or failed."""
    if (
        not isinstance(cycle_id, int)
        or isinstance(cycle_id, bool)
    ):
        raise ValueError("Cycle ID must be an integer.")

    summary = _required_text(summary, "Cycle summary")

    if status not in {"completed", "partial", "failed"}:
        raise ValueError(
            "Status must be 'completed', 'partial', or 'failed'."
        )

    with connect_db() as connection:
        cursor = connection.execute("""
            UPDATE review_cycles
            SET status = ?, summary = ?, finished_at = ?
            WHERE id = ? AND status = 'running'
        """, (status, summary, _now(), cycle_id))

        return cursor.rowcount == 1


def get_review_cycles(profile_id):
    """Retrieve persistent review-cycle history."""
    profile_id = _required_text(profile_id, "Profile ID")

    with connect_db() as connection:
        rows = connection.execute("""
            SELECT id, cycle_number, status, summary,
                   started_at, finished_at
            FROM review_cycles
            WHERE profile_id = ?
            ORDER BY cycle_number
        """, (profile_id,)).fetchall()

    return [
        {
            "id": row[0],
            "cycle_number": row[1],
            "status": row[2],
            "summary": row[3],
            "started_at": row[4],
            "finished_at": row[5],
        }
        for row in rows
    ]


def save_agent_decision(profile_id, run_id, job_id, decision_data):
    """Persist one validated decision without duplicating its run/job pair."""
    profile_id = _required_text(profile_id, "Profile ID")
    run_id = _required_text(run_id, "Run ID")
    job_id = _required_text(job_id, "Job ID")

    if not isinstance(decision_data, dict):
        raise ValueError("Decision must be a dictionary.")

    decision = _required_text(
        decision_data.get("decision"), "Decision"
    )

    if decision not in ALLOWED_DECISIONS:
        raise ValueError("Unsupported decision value.")

    reason = _required_text(decision_data.get("reason"), "Reason")
    next_step = _required_text(
        decision_data.get("next_step"), "Next step"
    )
    evidence = decision_data.get("evidence_used")
    concerns = decision_data.get("concerns")

    if (
        not isinstance(evidence, list)
        or not all(
            isinstance(item, str) and item.strip()
            for item in evidence
        )
    ):
        raise ValueError(
            "Evidence used must be a list of non-empty strings."
        )

    if (
        not isinstance(concerns, list)
        or not all(
            isinstance(item, str) and item.strip()
            for item in concerns
        )
    ):
        raise ValueError(
            "Concerns must be a list of non-empty strings."
        )

    with connect_db() as connection:
        cursor = connection.execute("""
            INSERT OR IGNORE INTO agent_decisions (
                profile_id, run_id, job_id, decision, reason,
                evidence_used_json, concerns_json, next_step, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            profile_id,
            run_id,
            job_id,
            decision,
            reason,
            json.dumps(evidence, ensure_ascii=False),
            json.dumps(concerns, ensure_ascii=False),
            next_step,
            _now(),
        ))

        saved = cursor.rowcount == 1

    if saved:
        from hiretrail.memory.semantic_memory import store_episodic_memory

        store_episodic_memory(
            profile_id=profile_id,
            source_type="decision",
            source_id=f"{run_id}:{job_id}",
            job_id=job_id,
            memory_text=(
                f"{decision} decision for job {job_id}: {reason}. "
                f"Evidence: {'; '.join(evidence[:10])}"
            ),
            metadata={
                "decision": decision,
                "reason": reason,
            },
        )
    return saved


def create_pending_action(
    profile_id,
    run_id,
    job_id,
    action_type,
    payload,
    idempotency_key,
):
    """Queue an action for approval; this function never executes it."""
    profile_id = _required_text(profile_id, "Profile ID")
    run_id = _required_text(run_id, "Run ID")
    job_id = _required_text(job_id, "Job ID")
    action_type = _required_text(action_type, "Action type")
    idempotency_key = _required_text(
        idempotency_key, "Idempotency key"
    )

    if not isinstance(payload, dict):
        raise ValueError("Action payload must be a dictionary.")

    with connect_db() as connection:
        connection.execute("""
            INSERT OR IGNORE INTO pending_actions (
                profile_id, run_id, job_id, action_type,
                payload_json, status, idempotency_key, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
        """, (
            profile_id,
            run_id,
            job_id,
            action_type,
            json.dumps(payload, ensure_ascii=False),
            idempotency_key,
            _now(),
        ))

        row = connection.execute("""
            SELECT id, status, job_id, action_type, payload_json,
                   idempotency_key, run_id
            FROM pending_actions
            WHERE idempotency_key = ?
        """, (idempotency_key,)).fetchone()

    if row is None:
        # The insert was ignored by the open-action unique index, so an
        # equivalent open action already exists. Return that one.
        with connect_db() as connection:
            row = connection.execute("""
                SELECT id, status, job_id, action_type, payload_json,
                       idempotency_key, run_id
                FROM pending_actions
                WHERE profile_id = ? AND job_id = ? AND action_type = ?
                  AND status IN ('pending', 'approved')
                ORDER BY id LIMIT 1
            """, (profile_id, job_id, action_type)).fetchone()

    if row is None:
        raise RuntimeError("Could not retrieve the pending action record.")

    return {
        "id": row[0],
        "status": row[1],
        "job_id": row[2],
        "action_type": row[3],
        "payload": json.loads(row[4]),
        "idempotency_key": row[5],
        "run_id": row[6],
    }


def get_pending_actions(profile_id, status="pending"):
    """List actions by their current approval/execution status."""
    profile_id = _required_text(profile_id, "Profile ID")
    status = _required_text(status, "Status")

    if status not in ALLOWED_ACTION_STATUSES:
        raise ValueError(
            "Unsupported action status. Choose pending, approved, "
            "rejected, or executed."
        )

    with connect_db() as connection:
        rows = connection.execute("""
            SELECT id, run_id, job_id, action_type, payload_json,
                   status, idempotency_key, created_at, resolved_at,
                   resolution_note
            FROM pending_actions
            WHERE profile_id = ? AND status = ?
            ORDER BY id
        """, (profile_id, status)).fetchall()

    return [
        {
            "id": row[0],
            "run_id": row[1],
            "job_id": row[2],
            "action_type": row[3],
            "payload": json.loads(row[4]),
            "status": row[5],
            "idempotency_key": row[6],
            "created_at": row[7],
            "resolved_at": row[8],
            "resolution_note": row[9],
        }
        for row in rows
    ]


def update_pending_action_payload(action_id, profile_id, payload):
    """Update an unapproved action's payload for its owning profile."""
    if not isinstance(action_id, int) or isinstance(action_id, bool):
        raise ValueError("Action ID must be an integer.")
    profile_id = _required_text(profile_id, "Profile ID")
    if not isinstance(payload, dict):
        raise ValueError("Action payload must be a dictionary.")
    with connect_db() as connection:
        cursor = connection.execute("""
            UPDATE pending_actions
            SET payload_json = ?
            WHERE id = ? AND profile_id = ? AND status = 'pending'
        """, (
            json.dumps(payload, ensure_ascii=False),
            action_id,
            profile_id,
        ))
        return cursor.rowcount == 1


def resolve_pending_action(action_id, approved, note, profile_id=None):
    """Record a human approval or rejection of a pending action.

    When profile_id is given, the action must belong to that profile.
    This stops one candidate from resolving another candidate's action.
    """
    if (
        not isinstance(action_id, int)
        or isinstance(action_id, bool)
    ):
        raise ValueError("Action ID must be an integer.")

    if not isinstance(approved, bool):
        raise ValueError("Approved must be True or False.")

    note = _required_text(note, "Resolution note")
    new_status = "approved" if approved else "rejected"

    with connect_db() as connection:
        if profile_id is None:
            cursor = connection.execute("""
                UPDATE pending_actions
                SET status = ?, resolved_at = ?, resolution_note = ?
                WHERE id = ? AND status = 'pending'
            """, (new_status, _now(), note, action_id))
        else:
            cursor = connection.execute("""
                UPDATE pending_actions
                SET status = ?, resolved_at = ?, resolution_note = ?
                WHERE id = ? AND status = 'pending' AND profile_id = ?
            """, (new_status, _now(), note, action_id, profile_id))

        return cursor.rowcount == 1


def supersede_pending_actions(profile_id, job_id, keep_action_type, note):
    """Close stale pending actions for one vacancy.

    When a later decision changes the recommended action (for example
    because of new feedback or a changed preference), older PENDING
    actions of a different type for the same vacancy are marked
    'rejected' with a note, so the user only sees the current
    recommendation. History is kept; nothing is deleted. Approved or
    executed actions are never touched. Returns the number closed.
    """
    profile_id = _required_text(profile_id, "Profile ID")
    job_id = _required_text(job_id, "Job ID")
    note = _required_text(note, "Note")

    with connect_db() as connection:
        if keep_action_type is None:
            cursor = connection.execute("""
                UPDATE pending_actions
                SET status = 'rejected', resolved_at = ?,
                    resolution_note = ?
                WHERE profile_id = ? AND job_id = ?
                  AND status = 'pending'
            """, (_now(), note, profile_id, job_id))
        else:
            cursor = connection.execute("""
                UPDATE pending_actions
                SET status = 'rejected', resolved_at = ?,
                    resolution_note = ?
                WHERE profile_id = ? AND job_id = ?
                  AND status = 'pending' AND action_type != ?
            """, (_now(), note, profile_id, job_id, keep_action_type))

        return cursor.rowcount


def mark_action_executed(action_id, note, connection=None):
    """Mark an approved action as executed, exactly once."""
    if (
        not isinstance(action_id, int)
        or isinstance(action_id, bool)
    ):
        raise ValueError("Action ID must be an integer.")

    note = _required_text(note, "Execution note")

    if connection is None:
        with atomic_transaction() as transaction_connection:
            return mark_action_executed(
                action_id,
                note,
                connection=transaction_connection,
            )

    cursor = connection.execute("""
        UPDATE pending_actions
        SET status = 'executed',
            resolved_at = ?,
            resolution_note = ?
        WHERE id = ? AND status = 'approved'
    """, (_now(), note, action_id))
    return cursor.rowcount == 1


def save_application_kit(
    profile_id,
    run_id,
    job_id,
    gap_analysis,
    tailored_bullets,
    cover_letter,
    interview_prep,
    critic_score,
    critic_verdict,
    revision_count=0,
    critic_notes=None,
    recruiter_dm="",
    cold_email="",
):
    """Persist one final reviewed application kit per profile/run/job."""
    profile_id = _required_text(profile_id, "Profile ID")
    run_id = _required_text(run_id, "Run ID")
    job_id = _required_text(job_id, "Job ID")
    if not isinstance(cover_letter, str):
        raise ValueError("Cover letter must be text.")
    if not isinstance(recruiter_dm, str) or len(recruiter_dm) >= 300:
        raise ValueError("Recruiter DM must be under 300 characters.")
    if not isinstance(cold_email, str):
        raise ValueError("Cold email must be text.")
    if not isinstance(gap_analysis, dict):
        raise ValueError("Gap analysis must be a dictionary.")
    if not isinstance(tailored_bullets, list) or not all(
        isinstance(item, str) for item in tailored_bullets
    ):
        raise ValueError("Tailored bullets must be strings.")
    if not isinstance(interview_prep, list) or not all(
        isinstance(item, str) for item in interview_prep
    ):
        raise ValueError("Interview prep must be strings.")
    if (
        isinstance(critic_score, bool)
        or not isinstance(critic_score, (int, float))
        or not math.isfinite(critic_score)
        or not 0 <= critic_score <= 10
    ):
        raise ValueError("Critic score must be between 0 and 10.")
    if (
        not isinstance(critic_verdict, str)
        or critic_verdict not in {"passed", "flagged"}
    ):
        raise ValueError("Critic verdict must be 'passed' or 'flagged'.")
    if (
        not isinstance(revision_count, int)
        or isinstance(revision_count, bool)
        or revision_count < 0
    ):
        raise ValueError("Revision count must be a non-negative integer.")
    if critic_notes is None:
        critic_notes = []
    if not isinstance(critic_notes, list) or not all(
        isinstance(item, str) for item in critic_notes
    ):
        raise ValueError("Critic notes must be a list of strings.")

    with connect_db() as connection:
        connection.execute("""
            INSERT OR IGNORE INTO application_kits (
                profile_id, run_id, job_id, gap_analysis_json,
                tailored_bullets_json, cover_letter, interview_prep_json,
                critic_score, critic_verdict, revision_count,
                critic_notes_json, recruiter_dm, cold_email,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            profile_id,
            run_id,
            job_id,
            json.dumps(gap_analysis, ensure_ascii=False),
            json.dumps(tailored_bullets, ensure_ascii=False),
            cover_letter,
            json.dumps(interview_prep, ensure_ascii=False),
            float(critic_score),
            critic_verdict,
            revision_count,
            json.dumps(critic_notes, ensure_ascii=False),
            recruiter_dm.strip(),
            cold_email.strip(),
            _now(),
        ))
        row = connection.execute("""
            SELECT id FROM application_kits
            WHERE profile_id = ? AND run_id = ? AND job_id = ?
        """, (profile_id, run_id, job_id)).fetchone()
    if row is None:
        raise RuntimeError("The application kit could not be persisted.")
    return get_application_kits(profile_id, job_id, kit_id=row[0])[0]


def get_application_kits(profile_id, job_id=None, kit_id=None):
    """Return stored kits for one profile, optionally narrowed to a job/ID."""
    profile_id = _required_text(profile_id, "Profile ID")
    clauses = ["profile_id = ?"]
    params = [profile_id]
    if job_id is not None:
        clauses.append("job_id = ?")
        params.append(_required_text(job_id, "Job ID"))
    if kit_id is not None:
        if not isinstance(kit_id, int) or isinstance(kit_id, bool):
            raise ValueError("Kit ID must be an integer.")
        clauses.append("id = ?")
        params.append(kit_id)
    with connect_db() as connection:
        rows = connection.execute(
            """
            SELECT id, profile_id, run_id, job_id, gap_analysis_json,
                   tailored_bullets_json, cover_letter, interview_prep_json,
                   critic_score, critic_verdict, revision_count,
                   critic_notes_json, exported_path, created_at,
                   recruiter_dm, cold_email, application_status
            FROM application_kits
            WHERE """ + " AND ".join(clauses) + """
            ORDER BY id DESC
            """,
            params,
        ).fetchall()
    return [
        {
            "id": row[0],
            "profile_id": row[1],
            "run_id": row[2],
            "job_id": row[3],
            "gap_analysis": json.loads(row[4]),
            "tailored_bullets": json.loads(row[5]),
            "cover_letter": row[6],
            "interview_prep": json.loads(row[7]),
            "critic_score": row[8],
            "critic_verdict": row[9],
            "revision_count": row[10],
            "critic_notes": json.loads(row[11]),
            "exported_path": row[12],
            "created_at": row[13],
            "recruiter_dm": row[14],
            "cold_email": row[15],
            "application_status": row[16],
        }
        for row in rows
    ]


def update_application_kit_status(profile_id, job_id, status):
    """Update the latest application kit's user-controlled tracking status."""
    profile_id = _required_text(profile_id, "Profile ID")
    job_id = _required_text(job_id, "Job ID")
    if status not in {"approved", "applied", "interview"}:
        raise ValueError("Status must be approved, applied, or interview.")
    with connect_db() as connection:
        cursor = connection.execute("""
            UPDATE application_kits
            SET application_status = ?
            WHERE id = (
                SELECT id FROM application_kits
                WHERE profile_id = ? AND job_id = ?
                ORDER BY id DESC LIMIT 1
            )
        """, (status, profile_id, job_id))
        return cursor.rowcount == 1


def update_kit_export_path(kit_id, exported_path, profile_id):
    """Record an exported kit path only for the owning profile."""
    if not isinstance(kit_id, int) or isinstance(kit_id, bool):
        raise ValueError("Kit ID must be an integer.")
    profile_id = _required_text(profile_id, "Profile ID")
    exported_path = _required_text(exported_path, "Exported path")
    with connect_db() as connection:
        cursor = connection.execute("""
            UPDATE application_kits
            SET exported_path = ?
            WHERE id = ? AND profile_id = ?
        """, (exported_path, kit_id, profile_id))
        return cursor.rowcount == 1


def log_agent_trace(
    run_id,
    profile_id,
    job_id,
    agent_name,
    input_summary,
    output_summary,
    iteration=1,
    score=None,
):
    """Persist one concise, ordered inter-agent handoff trace."""
    run_id = _required_text(run_id, "Run ID")
    profile_id = _required_text(profile_id, "Profile ID")
    job_id = _required_text(job_id, "Job ID")
    if (
        not isinstance(agent_name, str)
        or agent_name not in {"scout", "gap_analyzer", "tailor", "critic"}
    ):
        raise ValueError("Unsupported agent name.")
    input_summary = _required_text(input_summary, "Input summary")
    output_summary = _required_text(output_summary, "Output summary")
    if not isinstance(iteration, int) or isinstance(iteration, bool) or iteration < 1:
        raise ValueError("Iteration must be a positive integer.")
    if score is not None and (
        isinstance(score, bool)
        or not isinstance(score, (int, float))
        or not math.isfinite(score)
    ):
        raise ValueError("Trace score must be a finite number or None.")
    with connect_db() as connection:
        cursor = connection.execute("""
            INSERT INTO agent_traces (
                run_id, profile_id, job_id, agent_name, iteration,
                input_summary, output_summary, score, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_id, profile_id, job_id, agent_name, iteration,
            input_summary, output_summary,
            None if score is None else float(score), _now(),
        ))
        return cursor.lastrowid


def get_agent_traces(profile_id, run_id=None, job_id=None):
    """Return traces scoped to a profile and optional run/job."""
    profile_id = _required_text(profile_id, "Profile ID")
    clauses = ["profile_id = ?"]
    params = [profile_id]
    if run_id is not None:
        clauses.append("run_id = ?")
        params.append(_required_text(run_id, "Run ID"))
    if job_id is not None:
        clauses.append("job_id = ?")
        params.append(_required_text(job_id, "Job ID"))
    with connect_db() as connection:
        rows = connection.execute(
            """
            SELECT id, run_id, profile_id, job_id, agent_name, iteration,
                   input_summary, output_summary, score, created_at
            FROM agent_traces
            WHERE """ + " AND ".join(clauses) + """
            ORDER BY id
            """,
            params,
        ).fetchall()
    return [
        {
            "id": row[0],
            "run_id": row[1],
            "profile_id": row[2],
            "job_id": row[3],
            "agent_name": row[4],
            "iteration": row[5],
            "input_summary": row[6],
            "output_summary": row[7],
            "score": row[8],
            "created_at": row[9],
        }
        for row in rows
    ]
