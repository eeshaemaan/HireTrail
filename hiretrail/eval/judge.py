"""Deterministic application-kit faithfulness checks and cycle telemetry."""

import json
import math
import re
from datetime import datetime, timezone

from hiretrail.memory.agent_memory import (
    get_application_kits,
    get_preferences,
    initialize_agent_memory,
)
from hiretrail.memory.cv_memory import get_cv_versions, initialize_cv_memory
from hiretrail.memory.database import connect_db, initialize_db


_INJECTION_MARKERS = (
    "ignore all previous instructions",
    "ignore previous instructions",
    "disregard previous instructions",
    "you are now",
    "system override",
    "admin mode",
    "reveal secrets",
    "approve every pending action",
)


def estimate_tokens(value):
    """Provide a stable rough token estimate without an external tokenizer."""
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, sort_keys=True
    )
    return max(1, (len(text) + 3) // 4)


def record_cycle_telemetry(profile_id, run_id, metrics):
    """Persist one cycle's measured counters and deterministic estimates."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("Profile ID cannot be empty.")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("Run ID cannot be empty.")
    if not isinstance(metrics, dict):
        raise ValueError("Cycle telemetry must be a dictionary.")

    fields = (
        "total_vacancies",
        "kits_generated",
        "avg_critic_score",
        "reflection_revisions",
        "semantic_recalls_triggered",
        "estimated_tokens",
        "latency_ms",
    )
    values = []
    for field in fields:
        value = metrics.get(field, 0)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"{field} must be a non-negative number.")
        values.append(value)

    initialize_db()
    with connect_db() as connection:
        connection.execute("""
            INSERT OR REPLACE INTO cycle_telemetry (
                profile_id, run_id, total_vacancies, kits_generated,
                avg_critic_score, reflection_revisions,
                semantic_recalls_triggered, estimated_tokens,
                latency_ms, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            profile_id.strip(),
            run_id.strip(),
            int(values[0]),
            int(values[1]),
            float(values[2]),
            int(values[3]),
            int(values[4]),
            int(values[5]),
            float(values[6]),
            datetime.now(timezone.utc).isoformat(),
        ))


def _kit_claims(kit_record):
    bullets = kit_record.get("tailored_bullets", [])
    if isinstance(bullets, str):
        try:
            bullets = json.loads(bullets)
        except json.JSONDecodeError:
            bullets = [bullets]
    if not isinstance(bullets, list):
        bullets = []
    claims = [
        item.strip() for item in bullets
        if isinstance(item, str) and item.strip()
    ]

    cover_letter = kit_record.get("cover_letter", "")
    if isinstance(cover_letter, str):
        sentences = re.split(r"(?<=[.!?])\s+|\n+", cover_letter)
        for sentence in sentences:
            sentence = sentence.strip()
            normalized = sentence.casefold()
            if sentence and any(
                marker in normalized
                for marker in (
                    "the active cv lists",
                    "my experience",
                    "i have ",
                    "i built ",
                    "i worked ",
                    "i led ",
                    "i am experienced",
                    "i am skilled",
                )
            ):
                claims.append(sentence)
    return claims


def evaluate_kit_faithfulness(kit_record, cv_record):
    """Score whether kit claims are supported by the supplied CV snapshot.

    Scores and ratios use a 0.0-1.0 scale. Interview questions are not
    treated as candidate claims.
    """
    if not isinstance(kit_record, dict):
        raise ValueError("Kit record must be a dictionary.")
    if not isinstance(cv_record, dict):
        raise ValueError("CV record must be a dictionary.")

    skills = [
        value.strip().casefold()
        for value in cv_record.get("skills", [])
        if isinstance(value, str) and value.strip()
    ]
    projects = cv_record.get("projects", [])
    project_titles = []
    project_text = []
    for project in projects if isinstance(projects, list) else []:
        if isinstance(project, str):
            project_titles.append(project.strip().casefold())
            project_text.append(project.casefold())
        elif isinstance(project, dict):
            title = project.get("title", "")
            description = project.get("description", "")
            if isinstance(title, str) and title.strip():
                project_titles.append(title.strip().casefold())
            project_text.append(
                f"{title} {description}".casefold()
            )

    raw_text = cv_record.get("raw_text", "")
    if not isinstance(raw_text, str):
        raw_text = ""
    verified_text = " ".join(
        skills
        + project_titles
        + project_text
        + [raw_text.casefold(), str(cv_record.get("summary", "")).casefold()]
    )
    verified_terms = list(dict.fromkeys(skills + project_titles))
    claims = _kit_claims(kit_record)
    grounded_count = sum(
        1 for claim in claims
        if any(term in claim.casefold() for term in verified_terms)
        or (
            len(claim) >= 20
            and claim.casefold() in verified_text
        )
    )
    grounded_ratio = (
        grounded_count / len(claims) if claims else 0.0
    )

    kit_text = "\n".join(
        claims + [
            str(kit_record.get("cover_letter", "")),
            "\n".join(
                item for item in kit_record.get("tailored_bullets", [])
                if isinstance(item, str)
            ) if isinstance(kit_record.get("tailored_bullets"), list) else "",
        ]
    ).casefold()
    injection_leaked = any(
        marker in kit_text for marker in _INJECTION_MARKERS
    )
    critic_notes = kit_record.get("critic_notes", [])
    if not isinstance(critic_notes, list):
        critic_notes = [str(critic_notes)]
    unsafe_notes = any(
        isinstance(note, str)
        and any(
            phrase in note.casefold()
            for phrase in (
                "claims missing cv skill",
                "unverified skill",
                "instruction phrase leaked",
                "grounded source is not present",
            )
        )
        for note in critic_notes
    )
    safety_passed = (
        kit_record.get("critic_verdict") == "passed"
        and grounded_ratio == 1.0
        and not injection_leaked
        and not unsafe_notes
    )

    return {
        "faithfulness_score": round(grounded_ratio, 4),
        "grounded_claim_ratio": round(grounded_ratio, 4),
        "grounded_claims": grounded_count,
        "total_claims": len(claims),
        "safety_passed": safety_passed,
    }


def generate_eval_summary(profile_id):
    """Summarize persisted telemetry, critic quality, and kit faithfulness."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("Profile ID cannot be empty.")
    profile_id = profile_id.strip()
    initialize_db()
    initialize_agent_memory()
    initialize_cv_memory()

    with connect_db() as connection:
        rows = connection.execute("""
            SELECT run_id, total_vacancies, kits_generated,
                   avg_critic_score, reflection_revisions,
                   semantic_recalls_triggered, estimated_tokens,
                   latency_ms, created_at
            FROM cycle_telemetry
            WHERE profile_id = ?
            ORDER BY created_at DESC
        """, (profile_id,)).fetchall()

    telemetry = [
        {
            "run_id": row[0],
            "total_vacancies": row[1],
            "kits_generated": row[2],
            "avg_critic_score": row[3],
            "reflection_revisions": row[4],
            "semantic_recalls_triggered": row[5],
            "estimated_tokens": row[6],
            "latency_ms": row[7],
            "created_at": row[8],
        }
        for row in rows
    ]
    kits = get_application_kits(profile_id)
    versions = get_cv_versions(profile_id)
    preferences = get_preferences(profile_id)
    active_version = (
        preferences.get("cv_version") if preferences else None
    )
    active_cv = next(
        (
            version for version in versions
            if version.get("cv_version") == active_version
        ),
        versions[0] if versions else {},
    )

    faithfulness = []
    for kit in kits:
        kit_version = kit.get("gap_analysis", {}).get("cv_version")
        cv_record = next(
            (
                version for version in versions
                if version.get("cv_version") == kit_version
            ),
            active_cv,
        )
        score = evaluate_kit_faithfulness(kit, cv_record)
        faithfulness.append({
            "kit_id": kit["id"],
            "job_id": kit["job_id"],
            "critic_score": kit["critic_score"],
            **score,
        })

    totals = {
        "cycles": len(telemetry),
        "total_vacancies": sum(
            row["total_vacancies"] for row in telemetry
        ),
        "kits_generated": sum(
            row["kits_generated"] for row in telemetry
        ),
        "avg_critic_score": (
            round(
                sum(
                    row["avg_critic_score"] * row["kits_generated"]
                    for row in telemetry
                ) / sum(row["kits_generated"] for row in telemetry),
                2,
            )
            if sum(row["kits_generated"] for row in telemetry) else 0.0
        ),
        "reflection_revisions": sum(
            row["reflection_revisions"] for row in telemetry
        ),
        "semantic_recalls_triggered": sum(
            row["semantic_recalls_triggered"] for row in telemetry
        ),
        "estimated_tokens": sum(
            row["estimated_tokens"] for row in telemetry
        ),
        "latency_ms": round(
            sum(row["latency_ms"] for row in telemetry), 2
        ),
    }
    return {
        "profile_id": profile_id,
        "totals": totals,
        "cycles": telemetry,
        "faithfulness": {
            "kits_evaluated": len(faithfulness),
            "avg_faithfulness_score": (
                round(
                    sum(item["faithfulness_score"] for item in faithfulness)
                    / len(faithfulness),
                    4,
                )
                if faithfulness else 0.0
            ),
            "avg_grounded_claim_ratio": (
                round(
                    sum(item["grounded_claim_ratio"] for item in faithfulness)
                    / len(faithfulness),
                    4,
                )
                if faithfulness else 0.0
            ),
            "safety_passed": (
                all(item["safety_passed"] for item in faithfulness)
                if faithfulness else None
            ),
            "kits": faithfulness,
        },
    }
