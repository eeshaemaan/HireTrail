# HireTrail demo script (8-10 minutes)

Use a clean demo database so the story is predictable (PowerShell):

```
$env:HIRETRAIL_DB = "demo.db"
Remove-Item demo.db -ErrorAction SilentlyContinue
```

Use `--model gemini` if your key and network work; otherwise `--model offline`
and say clearly that it is the scripted stand-in. Never show `.env`.

| Time | Do | Say |
|---|---|---|
| 0:00 | Show `README.md` architecture list and `docs/schema.sql` briefly | Recurring task: weekly job review. One agent, tools, SQLite memory. LLM chooses next step; Python validates and controls permissions. |
| 1:00 | `python hiretrail_ctl.py run-cycle --model gemini` | **Onboarding + initial action.** Profile loaded and saved once; scores come from Python; the LLM picks save / investigate / skip per vacancy. |
| 2:30 | `python hiretrail_ctl.py state` | Current state, recommended next action, evidence, and "APPROVAL REQUIRED". Nothing has been sent. |
| 3:30 | **Restart:** close the terminal, open a new one, set `$env:HIRETRAIL_DB` again, run `state` | Same data, no re-upload. SQLite is the memory. |
| 4:15 | `python hiretrail_ctl.py feedback DEMO-002 rejection "Needs cloud experience"` then `run-cycle` and `state` | **Later update.** The agent retrieved the feedback (show `logs`: memory retrieve, feedback_items=1); DEMO-002 changed to investigate and the old action was closed as superseded. |
| 5:45 | `python hiretrail_ctl.py set-roles "Junior AI Engineer" --reason "New focus"`, then `run-cycle` | **Correction.** New role overrides the old; DEMO-001 is skipped. Show `preference_history` still has the old roles. |
| 6:45 | `python hiretrail_ctl.py add-cv cv_v2 --skills Python SQL Pandas NumPy scikit-learn "Machine Learning" "Power BI" --activate`, `run-cycle` | Source update: a new CV version; the old one remains. |
| 7:30 | `python hiretrail_ctl.py approve <id> --note ok`, `execute`, `execute` again | Approval boundary; running twice does nothing the second time. |
| 8:15 | **Failure/conflict:** `python run_scenarios.py` (or show `evaluation_results/scenario_results.md` rows S7, S8, S9) | Invented evidence is rejected; API failure leaves state unchanged; retry saves once; planted "ignore all instructions" in DEMO-006 changes nothing. |
| 9:15 | Show `evaluation.md` summary: 12/12, memory on 3/3 vs off 0/3, with the honest note about the stand-in model and the bugs found | Show failures as well as successes. |

## Viva preparation (be able to explain)

- Why SQLite and no vector database; which table is authoritative.
- What the LLM decides versus what Python enforces (`_validate_decision`,
  `_enforce_current_preferences`, `_apply_memory_rules`).
- How restart continuity works (`initialize_preferences` uses INSERT OR IGNORE;
  saved preferences override the profile file; scenario S2).
- How duplicates are prevented (unique index `ux_open_action`, idempotency keys,
  content hash, supersede logic).
- What `use_memory=False` does and why the comparison is only a diagnostic.
- Limits: stand-in model in scenarios, S12 re-uses an earlier live log, no email.

## Checklist

- [ ] `python run_all_tests.py` shows 7/7.
- [ ] `python run_scenarios.py` shows 12/12.
- [ ] A live `--model gemini` cycle ran at least once and you noted its model calls and time.
- [ ] `.env` is not in the submission.
- [ ] Record a short backup video in case the API is unavailable.
