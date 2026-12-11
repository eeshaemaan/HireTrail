import test_env  # noqa: F401

from hiretrail.memory.database import get_evidence, initialize_db, save_evidence

initialize_db()
pid = "evidence_test_profile"

assert save_evidence(pid, "vacancy", "local_demo", "DEMO-001 is a Junior Data Analyst vacancy.") is True
assert save_evidence(pid, "vacancy", "local_demo", "DEMO-001 is a Junior Data Analyst vacancy.") is False, "duplicate must be rejected"
assert save_evidence(pid, "vacancy", "local_demo", "DEMO-002 is a Junior AI Engineer vacancy.") is True

rows = get_evidence(pid)
assert len(rows) == 2, rows
assert get_evidence("another_profile") == [], "evidence must be isolated per profile"

print("PASS: evidence is saved, duplicates are rejected, profiles are isolated.")
