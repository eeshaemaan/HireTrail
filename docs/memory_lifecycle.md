# Memory design and lifecycle

SQLite (`hiretrail.db`) is the single authoritative store. The
CLI `state` command is the review view (no spreadsheet export exists, so nothing can overwrite saved feedback).

| Component | Tables | Saved | Why | Retrieved | Correction / deletion |
|---|---|---|---|---|---|
| Working state | in-memory per cycle; `review_cycles` (status checkpoint) | Cycle number, status, summary | Show progress; a failed/partial cycle is visible and can be re-run | During the cycle | Re-running a cycle is safe (idempotent) |
| Long-term preferences | `agent_preferences`, `preference_history` | Target roles, work modes, min score, active CV; every change with old/new values and reason | Later decisions must use the *current* approved value while history stays auditable | Start of every cycle | `update_preferences` supersedes the current row and appends history |
| CV versions | `cv_versions` | Skills per version, never overwritten | Source document updates; decisions cite the version used | Start of every cycle | New version registered; activate via preferences |
| Feedback | `agent_feedback` | User feedback per vacancy | Changes later recommendations | Per vacancy (general + that vacancy's feedback) | Append-only |
| Decisions and actions | `agent_decisions`, `pending_actions` | LLM decision, reason, evidence; queued actions with status | Continuity and audit; one open action per vacancy and type | `state` and next cycle | Stale pending actions are closed as `rejected` with a note, not deleted |
| Source knowledge | `external_jobs`, `evidence`, `data/*.json` | Retrieved postings and claims with hash, source and timestamp | Retrieval support | Matching and evidence checks | Duplicates detected by key/hash |
| Logs | `execution_logs` | Tool, action, status, summaries, error, timestamps, idempotency key | Debugging and evaluation | `logs` command | Append-only |

**Access.** Every query is filtered by `profile_id`. Approving/rejecting an
action requires the matching `profile_id` (`resolve_pending_action`).
Only the local user process can read the database file.

**Untrusted content.** Vacancy text, URLs and feedback are passed to the model
as data lines. Python decides permissions, action types, recipients (none)
and preference rules; model output that cites unknown evidence is rejected.

**Authority and restarts.** After a restart the saved database wins over the
static profile file (scenario S2 proves this).

**Deletion.** The application deletes nothing. To remove a candidate, delete
that `profile_id`'s rows (or the database file) manually.
