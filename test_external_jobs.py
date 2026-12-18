import test_env  # noqa: F401

from hiretrail.memory.database import (
    get_external_jobs,
    initialize_db,
    save_external_job,
)

initialize_db()
pid = "external_test_profile"

job = {
    "job_id": "TEST-EXTERNAL-001",
    "company": "HireTrail Test Company",
    "role": "Test Data Analyst",
    "source": "test_source",
    "source_url": "https://example.com/jobs/test-001",
    "location": "Test Location",
    "remote": True,
    "work_mode": "remote",
    "required_skills": ["Python", "SQL"],
    "description": "Synthetic test job.",
}

assert save_external_job(pid, job) is True
assert save_external_job(pid, job) is False, "same job must be detected as duplicate"

saved = get_external_jobs(pid)
assert len(saved) == 1, saved
assert saved[0]["work_mode"] == "remote", saved
assert get_external_jobs("another_profile") == []

bad = dict(job, job_id="BAD-1", source_url="ftp://example.com/x")
try:
    save_external_job(pid, bad)
    raise AssertionError("non-HTTP URL must be rejected")
except ValueError:
    pass

print("PASS: external jobs are saved once, duplicates detected, bad URLs rejected.")
