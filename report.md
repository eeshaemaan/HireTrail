# HireTrail: An Agentic Job-Search Assistant with Persistent Memory

Individual assignment: *Practical Agentic Systems with Persistent Memory*

## 1. Problem and scope

Job seeking is a recurring task. Each week there are new vacancies, the CV
changes, goals shift ("now I want AI roles, not analyst roles"), some
postings were already rejected for a reason, and it is easy to lose track of
what was decided. A keyword matcher or a chatbot forgets all of this
between sessions.

HireTrail is a single agent that supports one user's *weekly job review*.
For each vacancy it recommends a next step, explains it with evidence,
and queues it for the user's approval. It remembers preferences, CV
versions, feedback, past decisions and actions across process restarts, and
it changes its later recommendations because of them.

Acceptance criteria (all checked in section 7): at least three tools; an LLM
decision that changes the next action; three or more cycles with a real
restart; a correction that supersedes an old value and keeps history;
isolation between users; logged tool calls; safe retries; and no action
without approval.

Out of scope: applying to jobs, sending email, reading recruiter mail,
a web UI. The agent only recommends.

## 2. Architecture

```
profile + vacancies ─┐                              ┌─> pending action (needs approval)
Arbeitnow API ───────┼─> match score (Python) ─> LLM decision ─> Python validation ─┤
SQLite memory ───────┘      (deterministic)       (Gemini)      + preference rules  └─> decision + log
```

A single coordinator (`agent_workflow.run_review_cycle`) runs the loop.
Python does everything that must be exact: scoring, validation, permissions,
deduplication, record updates. The LLM only chooses the next step for one
vacancy at a time. This follows the assignment's rule to use deterministic
code for calculations, permissions and stable record updates.

## 3. Decision loop

1. Initialise tables. Load the profile; create saved preferences once
   (`INSERT OR IGNORE`); load saved preferences, which override the static
   file from then on.
2. Resolve the active CV version and its skills from `cv_versions`.
3. Start review cycle *n* (unique per profile).
4. Read local vacancies; optionally call the job API and save new postings.
5. Score each vacancy against the **active CV** and flag whether the role
   matches the **current** target roles. Drop vacancies below the saved
   minimum score.
6. For each eligible vacancy, retrieve memory (general feedback plus feedback
   about this vacancy), log the retrieval, and ask the LLM for
   `save_for_review`, `investigate_gaps` or `skip_vacancy` with a reason,
   concerns, next step and **evidence copied from the supplied evidence list**.
7. Validate: allowed decision, required fields, bounded lengths, every
   evidence string must exist in the supplied list. Failures are logged and
   only that vacancy fails; the cycle ends `partial`.
8. Apply rules after the model: explicit "do not recommend" feedback forces a
   skip; a vacancy outside the current target roles is forced to skip.
9. Save the decision. Close older pending actions for that vacancy when the
   recommendation changed (status `rejected`, with a note). Create the new
   action unless an identical open one exists.
10. Finish the cycle with a summary, model-call count and latency.

**Where the LLM changes behaviour.** The same vacancy can become
`save_for_review` (all required skills in the CV), `investigate_gaps` (skills
missing, or the user rejected it earlier for a stated reason) or
`skip_vacancy`. The decision selects which action is queued (`review_vacancy`
vs `investigate_skill_gaps`) or none, so it changes the plan and next action.

## 4. Tools

| Tool | Type | What it does |
|---|---|---|
| Skill matcher (`matching.py`) | local evidence | Match score, matching/missing skills, role fit, deadline urgency |
| Job retrieval (`external_jobs.py`, `external_job_tool.py`) | external evidence | Calls the Arbeitnow API, normalises, saves new postings, counts duplicates |
| Memory and action store (`agent_memory.py`, `database.py`, `cv_memory.py`) | persistent write | Preferences, history, CV versions, feedback, decisions, actions, logs |
| Action executor (`action_executor.py`) | controlled action | Runs only approved actions, once, and records evidence |

The LLM does not call tools. The coordinator does, which keeps permissions
in code.

## 5. Memory design and lifecycle

SQLite is the authoritative store; there is no vector database because the
state is structured (deadlines, preferences, actions) and exact lookup is
what the workflow needs. Details: `docs/memory_lifecycle.md`,
`docs/schema.sql`.

| Component | Where | Retrieved when | Updated by |
|---|---|---|---|
| Working state | the cycle's variables; `review_cycles` row (running/completed/partial/failed) | during a cycle | each cycle |
| Long-term | `agent_preferences` + `preference_history`; `cv_versions`; `agent_feedback`; `agent_decisions`; `pending_actions` | start of every cycle and per vacancy | user commands, cycle results |
| Source knowledge | `data/*.json`, `external_jobs`, `evidence` | matching, evidence checks | retrieval tool |

**Correction and history.** `update_preferences` replaces the current row and
appends old/new values and a reason to `preference_history`; CV versions are
never overwritten; stale pending actions are closed with a note instead of
deleted. Later decisions always read the current row.

**Isolation.** Every table has `profile_id`; reads filter by it;
`resolve_pending_action` can be scoped to a profile so one user cannot approve
another user's action (scenario S6).

**Retry safety.** Log rows and actions carry idempotency keys; a unique index
allows one open action per profile, vacancy and action type; evidence is
stored by content hash; executing an action requires status `approved` and
moves it to `executed` once.

**Untrusted content.** Vacancy text, URLs and feedback reach the model only as
labelled data lines and the prompt states they are data. More importantly,
the model cannot change tools, recipients or permissions: they are fixed in
code, and no email tool exists.

## 6. Interface

`hiretrail_ctl.py` runs one command per process, so every command after the
first is a restart. `state` prints preferences, active CV, latest cycle,
feedback, and each recommended next action with its reason, evidence and an
"approval required" flag. `approve`, `reject`, `execute` and `logs` complete
the loop. The earlier menu CLI (`main.py`) remains.

## 7. Evaluation

Full tables are in `evaluation.md`. Summary:

- 7 of 7 offline test files pass.
- 12 scenarios, 12 passed (100%): initial use, restart, later use,
  correction, isolation, missing or conflicting evidence, tool failure and
  retry, untrusted instruction (the eight compulsory ones), plus CV update,
  duplicate prevention, approval boundary and real-API duplicate detection.
- Memory comparison, 3 later cases with the same inputs: memory enabled 3/3
  matched expectations, memory disabled 0/3.
- 5 sampled factual claims checked against source files and saved records:
  5/5 supported.
- Duplicate actions in retry tests: 0.
- One representative offline cycle: 5 model calls, 17 log rows, about 0.08 s total.

**Honest reading.** Scenarios and the comparison used a scripted stand-in
model so they are reproducible without an API key. They validate memory,
validation, approval and duplicate-prevention code, not Gemini's judgment.
S12 relies on the author's earlier live log because the API was not
reachable when results were generated. Live Gemini latency and cost were not
recorded. To make the tests meaningful, four faults were injected in a
scratch copy and the scenario pass rate fell from 12/12 to 7/12.

**Problems found and fixed.** A workflow test was failing because new
actions were never counted (a missing `run_id` in a return value); the saved
database contained duplicate pending actions; the cycle-2 feedback and cycle-3
role change had not been recorded for the real profile; and tests wrote into
the real database. Each is fixed and covered by a test or scenario.

## 8. Limitations and future work

- Match scoring compares skill names only; it ignores seniority and context.
- Gemini quality, latency and cost need a live measurement run.
- The injection test simulates a compromised model; it shows code-level
  controls, not that Gemini never follows injected text.
- Single user fixture plus one isolation profile; no schedule (a manual
  trigger is used). Recruiter-email reading and sending were left out on
  purpose and would need allowlists, recipient verification and reminder limits.
- Future work: Gemini-versus-stand-in agreement study, richer CV parsing,
  scheduled runs.

## 9. Implementation decisions

- *Single agent, many tools*: simpler to audit; extra agents would not add
  capability for this workflow.
- *Decision enum instead of free-form tool choice*: lets Python validate and map
  every decision to a bounded action.
- *Evidence must be quoted exactly*: cheap, strong guard against invented facts.
- *Stand-in model for tests*: reproducibility without keys or cost; clearly
  labelled everywhere it appears.
- *Database-level duplicate guard*: correctness does not depend on every caller
  remembering to check.

## Appendix A: AI assistance and external code

An AI assistant (Claude) helped write parts of the code, tests and
documentation. The author is responsible for the work and should be able to
explain and modify every part. External services and libraries: Google Gemini
API (`google-genai` 2.33.0), `python-dotenv` 1.2.4, Arbeitnow job-board API,
SQLite from the Python standard library.

## Appendix B: Reproduction

```
pip install -r requirements.txt
python run_all_tests.py
python run_scenarios.py
```

Evidence: `evaluation_results/`, `sample_outputs/`.

## References

1. Google. Gemini API documentation. https://ai.google.dev/gemini-api/docs
2. SQLite documentation. https://www.sqlite.org/docs.html
3. Arbeitnow. Job Board API. https://www.arbeitnow.com/api/job-board-api
