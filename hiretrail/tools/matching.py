
# Import date so we can work with job deadlines.
from datetime import date


def _normalize_work_mode(vacancy):
    value = vacancy.get("work_mode")
    if isinstance(value, str) and value.strip():
        mode = value.strip().lower()
        if mode in {"remote", "hybrid", "onsite", "on-site", "office"}:
            return "onsite" if mode in {"on-site", "office"} else mode
    remote = vacancy.get("remote")
    if isinstance(remote, bool):
        return "remote" if remote else "onsite"
    if isinstance(remote, str):
        normalized = remote.strip().lower()
        if normalized in {"true", "yes", "remote"}:
            return "remote"
        if normalized in {"false", "no", "onsite", "on-site", "office"}:
            return "onsite"
        if normalized == "hybrid":
            return "hybrid"
    return None


def calculate_skill_match(candidate_skills, required_skills):
    """Compare candidate skills with the skills a job requires."""

    candidate_skills = {
        skill.strip().lower()
        for skill in candidate_skills
        if isinstance(skill, str) and skill.strip()
    }

    required_skills = {
        skill.strip().lower()
        for skill in required_skills
        if isinstance(skill, str) and skill.strip()
    }

    if not required_skills:
        return {
            "score": 0,
            "matching_skills": [],
            "missing_skills": [],
        }

    matching_skills = candidate_skills.intersection(required_skills)
    missing_skills = required_skills.difference(candidate_skills)

    score = round(
        len(matching_skills) / len(required_skills) * 100
    )

    return {
        "score": score,
        "matching_skills": sorted(matching_skills),
        "missing_skills": sorted(missing_skills),
    }


def calculate_deadline(deadline, today=None):
    """Calculate how many days remain before a job deadline."""

    if today is None:
        today = date.today()

    if not deadline:
        return {
            "days_remaining": None,
            "urgency": "Unknown",
        }

    try:
        deadline_date = date.fromisoformat(deadline)
    except (ValueError, TypeError):
        return {
            "days_remaining": None,
            "urgency": "Invalid deadline",
        }

    days_remaining = (deadline_date - today).days

    if days_remaining < 0:
        urgency = "Expired"
    elif days_remaining <= 3:
        urgency = "Urgent"
    elif days_remaining <= 7:
        urgency = "Upcoming"
    else:
        urgency = "Normal"

    return {
        "days_remaining": days_remaining,
        "urgency": urgency,
    }


def analyze_vacancies(profile, vacancies, cv_skills=None,
                      cv_version=None):
    """
    Analyze vacancies using the active CV skills when supplied.

    If cv_skills is omitted, preserve the original behavior
    by using the skills in the candidate profile.
    """

    if cv_skills is None:
        candidate_skills = profile.get("skills", [])
    else:
        candidate_skills = cv_skills

    results = []

    target_roles = [
        role.strip().lower()
        for role in profile.get("target_roles", [])
        if isinstance(role, str) and role.strip()
    ]
    preferences = profile.get("preferences", {})
    if not isinstance(preferences, dict):
        preferences = {}
    work_modes = {
        str(mode).strip().lower().replace("-", "")
        for mode in preferences.get("work_modes", [])
        if isinstance(mode, str) and mode.strip()
    }

    for vacancy in vacancies:
        skill_result = calculate_skill_match(
            candidate_skills,
            vacancy.get("required_skills", []),
        )

        deadline_result = calculate_deadline(
            vacancy.get("deadline")
        )

        job_role = vacancy.get("role", "").strip().lower()

        role_match = any(
            target_role in job_role or job_role in target_role
            for target_role in target_roles
        )
        job_work_mode = _normalize_work_mode(vacancy)
        work_mode_match = (
            not work_modes
            or job_work_mode is None
            or job_work_mode.replace("-", "") in work_modes
        )

        analyzed_vacancy = {
            **vacancy,
            "skill_match_score": skill_result["score"],
            "matching_skills": skill_result["matching_skills"],
            "missing_skills": skill_result["missing_skills"],
            "days_remaining": deadline_result["days_remaining"],
            "deadline_urgency": deadline_result["urgency"],
            "target_role_match": role_match,
            "work_mode": job_work_mode,
            "work_mode_match": work_mode_match,
            "source_url": next(
                (
                    vacancy.get(field)
                    for field in ("source_url", "job_url", "url")
                    if isinstance(vacancy.get(field), str)
                    and vacancy.get(field).strip()
                ),
                None,
            ),
        }

        # Record which CV version was used for this score.
        if cv_version is not None:
            analyzed_vacancy["cv_version"] = cv_version

        results.append(analyzed_vacancy)

    results.sort(
        key=lambda job: (
            job["skill_match_score"],
            job["target_role_match"],
        ),
        reverse=True,
    )

    return results
