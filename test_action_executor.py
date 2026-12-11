import test_env  # noqa: F401  (use a temporary database)

import uuid

from hiretrail.memory.database import (
    connect_db,
    get_evidence,
    get_execution_logs,
    initialize_db,
)
from hiretrail.memory.agent_memory import (
    initialize_agent_memory,
    create_pending_action,
    get_pending_actions,
    resolve_pending_action,
)
import hiretrail.tools.action_executor as action_executor
from hiretrail.tools.action_executor import execute_approved_actions


initialize_db()
initialize_agent_memory()

profile_id = f"executor_test_{uuid.uuid4().hex[:10]}"
action_key = f"{profile_id}:run-1:TEST-JOB-1"

action = create_pending_action(
    profile_id=profile_id,
    run_id="run-1",
    job_id="TEST-JOB-1",
    action_type="review_vacancy",
    payload={
        "company": "Example Company",
        "role": "Junior Data Analyst",
        "reason": "The candidate approved this review.",
        "next_step": "Review the vacancy details.",
    },
    idempotency_key=action_key,
)

# Pending actions must not execute.
assert execute_approved_actions(profile_id) == []
assert len(get_evidence(profile_id)) == 0

# A human must approve the action first.
assert resolve_pending_action(
    action["id"], True, "Approved for the executor test."
)

# Now the executor should write evidence and update the action status.
results = execute_approved_actions(profile_id)
assert len(results) == 1, results
assert results[0]["success"], results
assert results[0]["status"] == "executed"
assert len(get_evidence(profile_id)) == 1

# Executed actions should not be run again.
assert execute_approved_actions(profile_id) == []
assert len(get_evidence(profile_id)) == 1

executed = get_pending_actions(profile_id, status="executed")
assert len(executed) == 1
assert executed[0]["id"] == action["id"]

# A failed status transition must roll back its evidence write, and the
# subsequent successful retry must retain its own execution log.
retry_action = create_pending_action(
    profile_id=profile_id,
    run_id="run-retry",
    job_id="TEST-JOB-2",
    action_type="review_vacancy",
    payload={
        "company": "Retry Company",
        "role": "Analyst",
        "reason": "Retry atomicity test.",
        "next_step": "Review manually.",
    },
    idempotency_key=f"{profile_id}:run-retry:TEST-JOB-2",
)
assert resolve_pending_action(
    retry_action["id"], True, "Approved retry test."
)
original_mark_executed = action_executor.mark_action_executed
action_executor.mark_action_executed = lambda *args, **kwargs: False
try:
    failed = execute_approved_actions(
        profile_id, action_ids=[retry_action["id"]]
    )
finally:
    action_executor.mark_action_executed = original_mark_executed
assert not failed[0]["success"], failed
assert len(get_evidence(profile_id)) == 1
assert get_pending_actions(profile_id, status="approved")[0]["id"] == retry_action["id"]

retried = execute_approved_actions(
    profile_id, action_ids=[retry_action["id"]]
)
assert retried[0]["success"], retried
assert len(get_evidence(profile_id)) == 2
retry_logs = [
    row for row in get_execution_logs(profile_id, limit=20)
    if "action_id=" + str(retry_action["id"]) in (row[5] or "")
]
assert sorted(row[4] for row in retry_logs) == ["failed", "success"], retry_logs
with connect_db() as connection:
    retry_keys = connection.execute(
        "SELECT status, idempotency_key FROM execution_logs "
        "WHERE profile_id = ? AND input_summary LIKE ?",
        (profile_id, f"%action_id={retry_action['id']}%"),
    ).fetchall()
assert any(
    status == "failed"
    and key.startswith(f"action-executor:{retry_action['id']}:attempt:")
    for status, key in retry_keys
), retry_keys
assert any(
    status == "success"
    and key == f"action-executor:{retry_action['id']}:executed"
    for status, key in retry_keys
), retry_keys

print("PASS: pending actions cannot execute before approval.")
print("PASS: approved actions write persistent evidence.")
print("PASS: executed actions cannot execute a second time.")
print("PASS: execution status persists in the database.")
print("PASS: failed execution rolls back atomically and retries are logged.")
print("All action-executor checks passed.")
