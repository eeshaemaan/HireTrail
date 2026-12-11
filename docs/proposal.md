# HireTrail: one-page proposal

**Problem and user.** A job seeker repeatedly checks new vacancies, compares
them with an evolving CV and changing goals, and loses track of what was
already decided. Recurring task: *weekly job review*.

**Sample inputs.** Candidate profile (roles, skills, CV version, minimum
match score); vacancies (local JSON and the public Arbeitnow API); user
feedback ("rejected: needs cloud experience"); preference changes; new CV
version.

**Expected actions and outputs.** For each vacancy: match score, matching and
missing skills, an LLM decision with cited evidence, and at most one pending
action (`review_vacancy` or `investigate_skill_gaps`) for the user to
approve. Output is a CLI state view plus an execution log.

**Architecture.** Single agent with tools. Python orchestrates; Gemini only
chooses the next step per vacancy. Deterministic code does scoring,
validation, permissions and record updates.

**Tools.** (1) Skill matcher (local evidence); (2) Arbeitnow job retrieval
(external evidence); (3) persistent store/action queue and approved-action
executor (persistent write).

**Memory schema.** SQLite: `agent_preferences`, `preference_history`,
`cv_versions`, `agent_feedback`, `review_cycles`, `agent_decisions`,
`pending_actions`, `evidence`, `external_jobs`, `execution_logs`,
`applications`, `application_history`. SQLite is authoritative; every row has
`profile_id` and timestamps. No vector database (not needed for structured
state).

**Approval boundaries.** The agent recommends only. Approval, rejection and
execution are separate user commands. No emails or applications are sent.
Job text and feedback are untrusted data and cannot change tools,
permissions or preferences.

**Minimum demonstration.** Cycle 1 (initial review) -> process restart ->
cycle 2 with feedback -> cycle 3 with a changed target role and a new CV
version; show saved records, action log, one failure and one conflicting
evidence case.

**What differs in runs 2 and 3 because of memory.** Run 2: saved rejection
feedback turns a "review" recommendation into "investigate the stated
concern" and the old action is closed. Run 3: the changed target role skips
vacancies that no longer fit and the new CV version raises the match score,
changing the decision; old values remain in history.

**Implementation plan.** (1) Memory layer and logging; (2) matching and
external tool; (3) LLM decision with validation; (4) approval queue and
executor; (5) CLI; (6) tests, 12 scenarios, memory on/off comparison; (7)
report and demo.
