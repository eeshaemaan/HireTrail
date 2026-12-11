import test_env  # noqa: F401

from pathlib import Path

import hiretrail.tools.reader as reader
from hiretrail.tools.matching import analyze_vacancies, calculate_skill_match

# Pure-function checks.
result = calculate_skill_match(["Python", "SQL"], ["Python", "SQL", "Pandas"])
assert result["matching_skills"] == ["python", "sql"], result
assert result["missing_skills"] == ["pandas"], result
assert round(result["score"] if "score" in result else result["skill_match_score"]) == 67, result

# Full analysis of immutable test fixtures, never the live candidate data.
reader.DATA_DIR = (
    Path(__file__).resolve().parent
    / "scenarios"
    / "fixtures"
    / "main"
)
profile = reader.read_candidate_profile()
analyzed = analyze_vacancies(profile, reader.read_vacancies())
assert len(analyzed) == 6
by_id = {job["job_id"]: job for job in analyzed}
assert by_id["DEMO-002"]["target_role_match"] is True
assert by_id["DEMO-001"]["target_role_match"] is True
assert by_id["DEMO-003"]["target_role_match"] is False
assert "database design" in by_id["DEMO-003"]["missing_skills"]
assert by_id["DEMO-003"]["work_mode_match"] is True
assert by_id["DEMO-002"]["work_mode"] == "remote"
remote_only = dict(profile)
remote_only["preferences"] = {
    **profile["preferences"],
    "work_modes": ["onsite"],
}
remote_job = analyze_vacancies(
    remote_only,
    [{
        "job_id": "REMOTE-ONLY",
        "role": "Data Analyst",
        "required_skills": [],
        "source": "test",
        "remote": True,
        "job_url": "https://example.com/jobs/remote-only",
    }],
)[0]
assert remote_job["work_mode_match"] is False
assert remote_job["source_url"] == "https://example.com/jobs/remote-only"

print("PASS: skill, role, URL, and work-mode matching are correct.")
