# HireTrail

An agentic job-search assistant with persistent memory. It reviews job
vacancies against the candidate's **current** CV and preferences, asks an
LLM (Google Gemini) to decide the next step for each vacancy, validates the
answer in Python, and queues the result as an action that **only the user can
approve**. It never applies to jobs or contacts employers.

## What it does in one recurring cycle

1. Load saved preferences, active CV version and feedback from SQLite.
2. Read and rank vacancies from The Muse, Himalayas, Arbeitnow, Jobicy, and
   Remotive public JSON APIs; use bundled vacancies only when every API is
   unavailable.
3. Score skill match in Python (deterministic).
4. For each eligible vacancy, the LLM picks `save_for_review`,
   `investigate_gaps` or `skip_vacancy` and cites evidence.
5. Python rejects invented evidence, then enforces saved feedback, target
   roles, and work-mode preferences.
6. A decision creates at most one open action, which waits for approval.
7. Everything (memory reads/writes, decisions, errors) is logged with
   timestamps.

## Setup

```
python -m venv .venv
.venv\Scripts\activate          (Windows)   # or: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # then put your own GEMINI_API_KEY in .env
```

Tested with Python 3.14.8, `google-genai==2.33.0`, `python-dotenv==1.2.4`,
`fastapi`, `uvicorn`, `python-multipart`, `httpx`, and `pypdf`. The model
name is configured by `HIRETRAIL_MODEL` (default
`gemini-3.5-flash-lite`) in `hiretrail/config.py`. The database
(`hiretrail.db`) and tables are created automatically on first run; the
schema is in `docs/schema.sql`.

## Quick start (no API key needed)

```
python run_all_tests.py        # 10 offline test files
python run_scenarios.py        # 12 scenarios + memory on/off comparison
```

Both use temporary databases and never touch your real `hiretrail.db`.
Outputs go to `evaluation_results/` and `sample_outputs/`.

## Web dashboard

```
python hiretrail_ctl.py serve --host 127.0.0.1 --port 8000
```

Then open http://127.0.0.1:8000 in your browser. The guided dashboard is
served by FastAPI and uses the same SQLite memory as the CLI. It includes
resume upload, role/work-style/location preferences, a four-agent progress
stage, ATS keyword advice, tailored application materials, job-status tracking,
and discreet trace/memory inspectors. A missing Gemini key or failed live
model request falls back to the deterministic offline stand-in. Search links
for LinkedIn and Rozee open in your browser; HireTrail does not scrape those
sites or submit applications/contact employers. Set optional `ADZUNA_APP_ID`
and `ADZUNA_APP_KEY` environment values to include Adzuna's official API.
Use `set HIRETRAIL_DB=demo.db` (Windows) first for a separate database.

## Using the assistant from the command line

One command per process, so every command after the first is a real restart:

```
python hiretrail_ctl.py init
python hiretrail_ctl.py run-cycle --model gemini       # live Gemini
python hiretrail_ctl.py run-cycle --model offline      # scripted stand-in
python hiretrail_ctl.py state                          # state, next action, evidence, approval needed
python hiretrail_ctl.py feedback DEMO-002 rejection "Needs cloud experience"
python hiretrail_ctl.py set-roles "Junior AI Engineer" --reason "New focus"
python hiretrail_ctl.py add-cv cv_v2 --skills Python SQL "Power BI" --activate
python hiretrail_ctl.py upload-cv --file "C:\Users\me\resume.pdf"
python hiretrail_ctl.py approve 3 --note "Looks good"
python hiretrail_ctl.py execute                        # runs approved actions only
python hiretrail_ctl.py logs
python hiretrail_ctl.py kits
python hiretrail_ctl.py traces
python hiretrail_ctl.py recall --query "unpaid WordPress roles"
python hiretrail_ctl.py eval
python hiretrail_ctl.py mcp-serve                     # MCP JSON-RPC over stdio
python hiretrail_ctl.py serve --host 127.0.0.1 --port 8000
python hiretrail_ctl.py run-cycle --external           # also fetch real jobs
python hiretrail_ctl.py run-cycle --no-memory          # diagnostic only
```

## Files

| File | Purpose |
|---|---|
| `hiretrail/agents/workflow.py` | The decision loop (one review cycle) |
| `hiretrail/agents/llm_decision.py` | Gemini call, prompt, strict output validation |
| `hiretrail/agents/offline_model.py` | Deterministic stand-in for tests (**not** an LLM) |
| `hiretrail/agents/{scout_agent,gap_analyzer_agent,tailor_agent,critic_agent}.py` | Typed multi-agent handoffs and reflection |
| `hiretrail/tools/matching.py`, `reader.py` | Skill scoring; load profile and vacancies |
| `hiretrail/tools/cv_parser.py` | Extract and register PDF, Markdown, and text resumes |
| `hiretrail/tools/external_jobs.py`, `external_job_tool.py` | Real job API tool |
| `hiretrail/memory/` | SQLite schema, preferences, feedback, and versioned CV memory |
| `hiretrail/memory/semantic_memory.py` | Profile-scoped episodic embeddings and semantic recall |
| `hiretrail/mcp_server.py` | Standard-library MCP tools/resources over JSON-RPC stdio |
| `hiretrail/eval/judge.py` | Cycle telemetry and application-kit faithfulness checks |
| `hiretrail/web/` | FastAPI API and guided plum-and-champagne dashboard |
| `hiretrail/tools/action_executor.py` | Executes approved actions once |
| `output/kits/` | Markdown application kits exported after approval (git-ignored) |
| `hiretrail/config.py` | Paths, environment values, and canonical constants |
| `hiretrail_ctl.py` | Non-interactive CLI |
| `run_scenarios.py`, `run_all_tests.py`, `test_*.py` | Evaluation |
| `docs/` | Proposal, memory lifecycle, schema |
| `report.md`, `evaluation.md`, `demo_script.md` | Report, results, demo plan |
| `sample_outputs/` | Saved databases and logs from real runs |
