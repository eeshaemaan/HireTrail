
"""HireTrail SQLite database utilities.

Stores applications, application history, evidence, execution logs,
and normalized external job listings.

This module never deletes or resets existing database records.
"""

import hashlib
import json
import sqlite3

from contextlib import contextmanager
from datetime import date, datetime, timezone

from hiretrail.config import DATABASE_PATH


class _ClosingConnection(sqlite3.Connection):
    """Preserve SQLite transaction semantics and close managed connections."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


# Keep the database in the project directory, independent of the
# PowerShell working directory from which Python is launched.
# The HIRETRAIL_DB environment variable lets tests and scenario runs use
# a separate database file so they never touch the real candidate data.
def connect_db():
    """Open a SQLite connection with safe transaction support."""
    connection = sqlite3.connect(
        str(DATABASE_PATH),
        timeout=30,
        factory=_ClosingConnection,
    )
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def atomic_transaction():
    """Run database writes atomically and always close the connection."""
    connection = connect_db()
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _utc_now():
    """Return the current UTC timestamp in ISO format."""
    return datetime.now(timezone.utc).isoformat()


def _required_text(value, field_name):
    """Validate a required text value and remove surrounding spaces."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} cannot be empty.")

    return value.strip()


def initialize_db():
    """Create core tables and indexes without deleting saved records."""
    with connect_db() as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL DEFAULT 'default',
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Applied',
                applied_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS application_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                application_id INTEGER NOT NULL,
                field_name TEXT NOT NULL,
                old_value TEXT,
                new_value TEXT,
                change_reason TEXT,
                source_ref TEXT,
                changed_at TEXT NOT NULL,
                FOREIGN KEY (application_id)
                    REFERENCES applications(id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                evidence_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_url TEXT,
                claim TEXT NOT NULL,
                retrieved_at TEXT NOT NULL,
                content_hash TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS execution_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                input_summary TEXT,
                output_summary TEXT,
                error_message TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                idempotency_key TEXT UNIQUE
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS external_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                external_job_id TEXT NOT NULL,
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                location TEXT,
                remote INTEGER,
                work_mode TEXT,
                required_skills_json TEXT NOT NULL,
                description TEXT,
                deadline TEXT,
                retrieved_at TEXT NOT NULL,
                UNIQUE (profile_id, external_job_id)
            )
        """)
        external_job_columns = {
            row[1] for row in connection.execute(
                "PRAGMA table_info(external_jobs)"
            ).fetchall()
        }
        if "work_mode" not in external_job_columns:
            connection.execute(
                "ALTER TABLE external_jobs ADD COLUMN work_mode TEXT"
            )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS episodic_embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                source_type TEXT NOT NULL
                    CHECK (source_type IN
                        ('feedback', 'decision', 'job_outcome')),
                source_id TEXT NOT NULL,
                job_id TEXT,
                memory_text TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                embedding_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (profile_id, source_type, source_id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS cycle_telemetry (
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                total_vacancies INTEGER NOT NULL,
                kits_generated INTEGER NOT NULL,
                avg_critic_score REAL NOT NULL,
                reflection_revisions INTEGER NOT NULL,
                semantic_recalls_triggered INTEGER NOT NULL,
                estimated_tokens INTEGER NOT NULL,
                latency_ms REAL NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (profile_id, run_id)
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_history_application
            ON application_history(application_id, changed_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_evidence_profile
            ON evidence(profile_id, retrieved_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_logs_run
            ON execution_logs(run_id, started_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_external_jobs_profile
            ON external_jobs(profile_id, retrieved_at)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_episodic_embeddings_profile_source
            ON episodic_embeddings(profile_id, source_type)
        """)


def add_application(
    company,
    role,
    applied_date=None,
    profile_id="default",
):
    """Save a new job application and return its database ID."""
    company = _required_text(company, "Company name")
    role = _required_text(role, "Job title")
    profile_id = _required_text(profile_id, "Profile ID")

    if applied_date is None:
        applied_date = date.today().isoformat()
    elif not isinstance(applied_date, str):
        raise ValueError("Date must use YYYY-MM-DD format.")

    try:
        parsed_date = date.fromisoformat(applied_date)
        if parsed_date.isoformat() != applied_date:
            raise ValueError
    except ValueError:
        raise ValueError("Date must use YYYY-MM-DD format.")

    created_at = _utc_now()

    with connect_db() as connection:
        cursor = connection.execute(
            """
            INSERT INTO applications (
                profile_id,
                company,
                role,
                applied_date,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                company,
                role,
                applied_date,
                created_at,
            ),
        )

        return cursor.lastrowid


def get_applications(profile_id="default"):
    """Return applications for a specific candidate profile."""
    profile_id = _required_text(profile_id, "Profile ID")

    with connect_db() as connection:
        cursor = connection.execute(
            """
            SELECT
                id,
                company,
                role,
                status,
                applied_date,
                created_at
            FROM applications
            WHERE profile_id = ?
            ORDER BY id DESC
            """,
            (profile_id,),
        )

        return cursor.fetchall()


def log_execution(
    run_id,
    profile_id,
    tool_name,
    action,
    status,
    input_summary=None,
    output_summary=None,
    error_message=None,
    idempotency_key=None,
):
    """Record a tool operation and prevent duplicate log entries."""
    run_id = _required_text(run_id, "Run ID")
    profile_id = _required_text(profile_id, "Profile ID")
    tool_name = _required_text(tool_name, "Tool name")
    action = _required_text(action, "Action")
    status = _required_text(status, "Status")

    started_at = _utc_now()

    # If the caller does not provide a stable key, create a unique one.
    # Callers that need retry protection should supply the same key
    # when retrying the same logical operation.
    if idempotency_key is None:
        idempotency_key = (
            f"{run_id}:{tool_name}:{action}:{started_at}"
        )

    with connect_db() as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO execution_logs (
                run_id,
                profile_id,
                tool_name,
                action,
                status,
                input_summary,
                output_summary,
                error_message,
                started_at,
                finished_at,
                idempotency_key
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                profile_id,
                tool_name,
                action,
                status,
                input_summary,
                output_summary,
                error_message,
                started_at,
                _utc_now(),
                idempotency_key,
            ),
        )

        return cursor.rowcount == 1


def record_application_change(
    profile_id,
    application_id,
    field_name,
    old_value,
    new_value,
    change_reason=None,
    source_ref=None,
):
    """Record an application change in its history without updating it."""
    profile_id = _required_text(profile_id, "Profile ID")

    allowed_fields = {
        "company",
        "role",
        "status",
        "applied_date",
    }

    if field_name not in allowed_fields:
        raise ValueError("Unsupported application field.")

    if old_value == new_value:
        return False

    if field_name == "applied_date":
        try:
            parsed_date = date.fromisoformat(str(new_value))
            if parsed_date.isoformat() != new_value:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("Date must use YYYY-MM-DD format.")

    changed_at = _utc_now()

    with connect_db() as connection:
        application = connection.execute(
            """
            SELECT id
            FROM applications
            WHERE id = ? AND profile_id = ?
            """,
            (application_id, profile_id),
        ).fetchone()

        if application is None:
            raise ValueError(
                "Application not found for this profile."
            )

        connection.execute(
            """
            INSERT INTO application_history (
                profile_id,
                application_id,
                field_name,
                old_value,
                new_value,
                change_reason,
                source_ref,
                changed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                application_id,
                field_name,
                old_value,
                new_value,
                change_reason,
                source_ref,
                changed_at,
            ),
        )

        return True


def update_application(
    profile_id,
    application_id,
    field_name,
    new_value,
    change_reason=None,
    source_ref=None,
):
    """Update an application and record its history in one transaction."""
    profile_id = _required_text(profile_id, "Profile ID")

    allowed_fields = {
        "company",
        "role",
        "status",
        "applied_date",
    }

    if field_name not in allowed_fields:
        raise ValueError("Unsupported application field.")

    new_value = _required_text(new_value, "New value")

    if field_name == "applied_date":
        try:
            parsed_date = date.fromisoformat(new_value)
            if parsed_date.isoformat() != new_value:
                raise ValueError
        except ValueError:
            raise ValueError("Date must use YYYY-MM-DD format.")

    changed_at = _utc_now()

    with connect_db() as connection:
        row = connection.execute(
            f"""
            SELECT {field_name}
            FROM applications
            WHERE id = ? AND profile_id = ?
            """,
            (application_id, profile_id),
        ).fetchone()

        if row is None:
            raise ValueError(
                "Application not found for this profile."
            )

        old_value = row[0]

        if old_value == new_value:
            return False

        connection.execute(
            f"""
            UPDATE applications
            SET {field_name} = ?
            WHERE id = ? AND profile_id = ?
            """,
            (new_value, application_id, profile_id),
        )

        connection.execute(
            """
            INSERT INTO application_history (
                profile_id,
                application_id,
                field_name,
                old_value,
                new_value,
                change_reason,
                source_ref,
                changed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                application_id,
                field_name,
                old_value,
                new_value,
                change_reason,
                source_ref,
                changed_at,
            ),
        )

        return True


def save_evidence(
    profile_id,
    evidence_type,
    source_name,
    claim,
    source_url=None,
    connection=None,
):
    """Save evidence once; return False if identical evidence exists."""
    profile_id = _required_text(profile_id, "Profile ID")
    evidence_type = _required_text(evidence_type, "Evidence type")
    source_name = _required_text(source_name, "Source name")
    claim = _required_text(claim, "Claim")

    if source_url is not None:
        if not isinstance(source_url, str):
            raise ValueError("Source URL must be text or None.")
        source_url = source_url.strip() or None

    evidence_text = json.dumps(
        [
            evidence_type,
            source_name,
            source_url,
            claim,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )

    content_hash = hashlib.sha256(
        evidence_text.encode("utf-8")
    ).hexdigest()

    retrieved_at = _utc_now()

    if connection is None:
        with atomic_transaction() as transaction_connection:
            return save_evidence(
                profile_id,
                evidence_type,
                source_name,
                claim,
                source_url,
                connection=transaction_connection,
            )

    existing = connection.execute(
        """
        SELECT id
        FROM evidence
        WHERE profile_id = ? AND content_hash = ?
        LIMIT 1
        """,
        (profile_id, content_hash),
    ).fetchone()

    if existing is not None:
        return False

    connection.execute(
        """
        INSERT INTO evidence (
            profile_id,
            evidence_type,
            source_name,
            source_url,
            claim,
            retrieved_at,
            content_hash
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            profile_id,
            evidence_type,
            source_name,
            source_url,
            claim,
            retrieved_at,
            content_hash,
        ),
    )
    return True


def get_evidence(profile_id, evidence_type=None):
    """Retrieve saved evidence, optionally filtered by its type."""
    profile_id = _required_text(profile_id, "Profile ID")

    with connect_db() as connection:
        if evidence_type is not None:
            evidence_type = _required_text(
                evidence_type,
                "Evidence type",
            )

            cursor = connection.execute(
                """
                SELECT
                    id,
                    evidence_type,
                    source_name,
                    source_url,
                    claim,
                    retrieved_at
                FROM evidence
                WHERE profile_id = ? AND evidence_type = ?
                ORDER BY id DESC
                """,
                (profile_id, evidence_type),
            )
        else:
            cursor = connection.execute(
                """
                SELECT
                    id,
                    evidence_type,
                    source_name,
                    source_url,
                    claim,
                    retrieved_at
                FROM evidence
                WHERE profile_id = ?
                ORDER BY id DESC
                """,
                (profile_id,),
            )

        return cursor.fetchall()


def get_execution_logs(profile_id, limit=20):
    """Retrieve recent execution logs for a candidate profile."""
    profile_id = _required_text(profile_id, "Profile ID")

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        raise ValueError("Limit must be a positive integer.")

    with connect_db() as connection:
        cursor = connection.execute(
            """
            SELECT
                id,
                run_id,
                tool_name,
                action,
                status,
                input_summary,
                output_summary,
                error_message,
                started_at,
                finished_at
            FROM execution_logs
            WHERE profile_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (profile_id, limit),
        )

        return cursor.fetchall()


def save_external_job(profile_id, job):
    """Save one normalized external vacancy without overwriting duplicates.

    Accepted aliases support common normalized job formats:
    job_id/external_job_id, source/source_name, and
    source_url/url.
    """
    profile_id = _required_text(profile_id, "Profile ID")

    if not isinstance(job, dict):
        raise ValueError("Job must be a dictionary.")

    external_job_id = job.get("job_id") or job.get("external_job_id")
    source_name = job.get("source") or job.get("source_name")
    source_url = job.get("source_url") or job.get("url")

    external_job_id = _required_text(
        external_job_id,
        "External job ID",
    )
    company = _required_text(job.get("company"), "Company")
    role = _required_text(job.get("role"), "Role")
    source_name = _required_text(source_name, "Source name")
    source_url = _required_text(source_url, "Source URL")

    if not source_url.startswith(("https://", "http://")):
        raise ValueError("Job source URL must use HTTP or HTTPS.")

    skills = job.get("required_skills", [])

    if not isinstance(skills, list):
        raise ValueError("Job required_skills must be a list.")

    if not all(isinstance(skill, str) for skill in skills):
        raise ValueError("Every required skill must be a string.")

    remote_value = job.get("remote")

    if remote_value is not None and not isinstance(remote_value, bool):
        raise ValueError("Remote status must be True, False, or None.")

    if remote_value is not None:
        remote_value = int(remote_value)

    work_mode = job.get("work_mode")
    if work_mode is not None and not isinstance(work_mode, str):
        raise ValueError("Work mode must be text or None.")

    retrieved_at = job.get("retrieved_at")

    if not isinstance(retrieved_at, str) or not retrieved_at.strip():
        retrieved_at = _utc_now()

    with connect_db() as connection:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO external_jobs (
                profile_id,
                external_job_id,
                company,
                role,
                source_name,
                source_url,
                location,
                remote,
                work_mode,
                required_skills_json,
                description,
                deadline,
                retrieved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                external_job_id,
                company,
                role,
                source_name,
                source_url,
                job.get("location"),
                remote_value,
                work_mode,
                json.dumps(skills, ensure_ascii=False),
                job.get("description"),
                job.get("deadline"),
                retrieved_at,
            ),
        )

        return cursor.rowcount == 1


def get_external_jobs(profile_id, limit=50):
    """Retrieve external jobs as dictionaries for further analysis."""
    profile_id = _required_text(profile_id, "Profile ID")

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        raise ValueError("Limit must be a positive integer.")

    with connect_db() as connection:
        rows = connection.execute(
            """
            SELECT
                external_job_id,
                company,
                role,
                source_name,
                source_url,
                location,
                remote,
                work_mode,
                required_skills_json,
                description,
                deadline,
                retrieved_at
            FROM external_jobs
            WHERE profile_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (profile_id, limit),
        ).fetchall()

    jobs = []

    for row in rows:
        try:
            skills = json.loads(row[8])
        except (TypeError, json.JSONDecodeError):
            skills = []

        jobs.append({
            "job_id": row[0],
            "company": row[1],
            "role": row[2],
            "source": row[3],
            "source_url": row[4],
            "location": row[5],
            "remote": None if row[6] is None else bool(row[6]),
            "work_mode": row[7],
            "required_skills": skills,
            "description": row[9],
            "deadline": row[10],
            "retrieved_at": row[11],
        })

    return jobs
