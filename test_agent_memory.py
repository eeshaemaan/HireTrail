import test_env  # noqa: F401  (use a temporary database)

import uuid

from hiretrail.memory.agent_memory import (
    initialize_agent_memory,
    initialize_preferences,
    get_preferences,
    update_preferences,
    record_feedback,
    get_feedback,
    start_review_cycle,
    finish_review_cycle,
    get_review_cycles,
    save_agent_decision,
    create_pending_action,
    get_pending_actions,
    resolve_pending_action,
)

# Use a new test profile each time so existing candidate data is untouched.
profile_id = f"memory_test_{uuid.uuid4().hex[:10]}"

profile = {
    "profile_id": profile_id,
    "target_roles": ["Data Analyst", "Junior AI Engineer"],
    "skills": ["Python", "SQL"],
    "cv_version": "cv_test_1",
    "preferences": {
        "work_modes": ["Remote", "Hybrid"],
        "minimum_match_score": 40,
    },
}

initialize_agent_memory()

# 1. Initialize and retrieve preferences.
saved_preferences = initialize_preferences(profile)
assert saved_preferences["target_roles"] == [
    "Data Analyst", "Junior AI Engineer"
]
assert get_preferences(profile_id)["minimum_match_score"] == 40

# 2. Change the target role and verify the change persists.
updated_preferences = update_preferences(
    profile_id,
    target_roles=["Junior AI Engineer"],
    reason="Test revised target role preference",
)
assert updated_preferences["target_roles"] == ["Junior AI Engineer"]
assert get_preferences(profile_id)["target_roles"] == [
    "Junior AI Engineer"
]

# 3. Save rejection feedback and read it back.
record_feedback(
    profile_id,
    "DEMO-TEST-001",
    "rejection",
    "The role requires more cloud experience.",
)
feedback = get_feedback(profile_id, "DEMO-TEST-001")
assert len(feedback) == 1
assert feedback[0]["feedback_type"] == "rejection"
for alias in ("rejected", "not_interested", "avoid"):
    record_feedback(profile_id, "DEMO-TEST-002", alias, "No thanks.")
assert {
    item["feedback_type"]
    for item in get_feedback(profile_id, "DEMO-TEST-002")
} == {"rejection"}

# 4. Start and complete a review cycle.
cycle = start_review_cycle(profile_id)
assert cycle["cycle_number"] == 1
assert finish_review_cycle(
    cycle["id"],
    "Test review completed successfully.",
)
assert get_review_cycles(profile_id)[0]["status"] == "completed"

# 5. Save a decision without calling the LLM.
decision = {
    "decision": "investigate_gaps",
    "reason": "The candidate should review the missing skills.",
    "evidence_used": ["skill_match_score: 50"],
    "concerns": ["Cloud experience is not confirmed."],
    "next_step": "Review the required skills.",
}
assert save_agent_decision(
    profile_id, "test-run-1", "DEMO-TEST-001", decision
)

# The same decision for the same run and job should not be duplicated.
assert not save_agent_decision(
    profile_id, "test-run-1", "DEMO-TEST-001", decision
)

# 6. Queue an action; creating it again with the same key must reuse it.
action = create_pending_action(
    profile_id,
    "test-run-1",
    "DEMO-TEST-001",
    "prepare_application",
    {"reason": "Test only; do not submit an application."},
    f"{profile_id}:test-run-1:DEMO-TEST-001",
)
duplicate_action = create_pending_action(
    profile_id,
    "test-run-1",
    "DEMO-TEST-001",
    "prepare_application",
    {"reason": "Test only; do not submit an application."},
    f"{profile_id}:test-run-1:DEMO-TEST-001",
)
assert action["id"] == duplicate_action["id"]
assert action["status"] == "pending"
assert len(get_pending_actions(profile_id)) == 1

# Approval is recorded only once; it does not submit anything.
assert resolve_pending_action(
    action["id"], True, "Approved in the isolated test."
)
assert not resolve_pending_action(
    action["id"], True, "Duplicate approval attempt."
)
assert get_pending_actions(profile_id, status="approved")[0]["status"] == "approved"

print("PASS: preferences persist and can be revised.")
print("PASS: rejection feedback persists.")
print("PASS: review cycles are recorded.")
print("PASS: repeated decisions are deduplicated.")
print("PASS: pending actions are deduplicated.")
print("PASS: approval is recorded once without executing an action.")
print("All agent-memory checks passed.")
