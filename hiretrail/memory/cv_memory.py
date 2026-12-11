
import json
from datetime import datetime, timezone

from hiretrail.memory.database import connect_db


def initialize_cv_memory():
    """Create persistent storage for CV versions."""
    connection = connect_db()

    try:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS cv_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                cv_version TEXT NOT NULL,
                skills_json TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                raw_text TEXT NOT NULL DEFAULT '',
                projects_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                UNIQUE(profile_id, cv_version)
            )
        """)

        existing_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(cv_versions)"
            ).fetchall()
        }
        if "raw_text" not in existing_columns:
            connection.execute(
                "ALTER TABLE cv_versions ADD COLUMN "
                "raw_text TEXT NOT NULL DEFAULT ''"
            )
        if "projects_json" not in existing_columns:
            connection.execute(
                "ALTER TABLE cv_versions ADD COLUMN "
                "projects_json TEXT NOT NULL DEFAULT '[]'"
            )
        connection.commit()
    finally:
        connection.close()


def save_cv_version(
    profile_id,
    cv_version,
    skills,
    summary="",
    raw_text="",
    projects=None,
):
    """Save a CV version without overwriting an existing version."""

    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("profile_id must be a non-empty string.")

    if not isinstance(cv_version, str) or not cv_version.strip():
        raise ValueError("cv_version must be a non-empty string.")

    if not isinstance(skills, list):
        raise ValueError("skills must be a list.")

    clean_skills = []

    for skill in skills:
        if isinstance(skill, str) and skill.strip():
            clean_skills.append(skill.strip())

    if projects is None:
        projects = []
    if not isinstance(projects, list):
        raise ValueError("projects must be a list.")

    connection = connect_db()

    try:
        cursor = connection.execute("""
            INSERT OR IGNORE INTO cv_versions (
                profile_id,
                cv_version,
                skills_json,
                summary,
                raw_text,
                projects_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            profile_id.strip(),
            cv_version.strip(),
            json.dumps(clean_skills),
            str(summary)[:2000],
            str(raw_text),
            json.dumps(projects, ensure_ascii=False),
            datetime.now(timezone.utc).isoformat(),
        ))

        connection.commit()

        return {
            "saved": cursor.rowcount == 1,
            "profile_id": profile_id.strip(),
            "cv_version": cv_version.strip(),
        }

    finally:
        connection.close()


def get_cv_versions(profile_id):
    """Return saved CV versions, newest first."""

    connection = connect_db()

    try:
        rows = connection.execute("""
            SELECT
                cv_version,
                skills_json,
                summary,
                raw_text,
                projects_json,
                created_at
            FROM cv_versions
            WHERE profile_id = ?
            ORDER BY id DESC
        """, (profile_id,)).fetchall()

        versions = []

        for row in rows:
            versions.append({
                "cv_version": row[0],
                "skills": json.loads(row[1]),
                "summary": row[2],
                "raw_text": row[3],
                "projects": json.loads(row[4]),
                "created_at": row[5],
            })

        return versions

    finally:
        connection.close()


def register_new_cv_version(
    profile_id,
    cv_version,
    skills,
    summary="",
    raw_text="",
    projects=None,
):
    """
    Explicitly register a new CV version.
    Existing version records remain unchanged.
    """

    if not isinstance(skills, list):
        raise ValueError("skills must be a list.")

    existing_versions = get_cv_versions(profile_id)

    if any(
        item["cv_version"] == cv_version
        for item in existing_versions
    ):
        return {
            "saved": False,
            "reason": "This CV version already exists.",
            "cv_version": cv_version,
        }

    result = save_cv_version(
        profile_id=profile_id,
        cv_version=cv_version,
        skills=skills,
        summary=summary,
        raw_text=raw_text,
        projects=projects,
    )

    if not result["saved"]:
        return {
            "saved": False,
            "reason": "The CV version could not be registered.",
            "cv_version": cv_version,
        }

    return {
        "saved": True,
        "reason": "New CV version registered.",
        "cv_version": cv_version,
    }
