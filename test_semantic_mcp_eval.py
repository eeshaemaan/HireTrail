import test_env  # noqa: F401

import json
import uuid
from io import StringIO
from unittest.mock import patch

import hiretrail.agents.workflow as workflow
from hiretrail.agents.llm_decision import build_trusted_evidence
from hiretrail.agents.offline_model import offline_decision
from hiretrail.eval.judge import (
    evaluate_kit_faithfulness,
    generate_eval_summary,
)
from hiretrail.mcp_server import HireTrailMCPServer
from hiretrail.memory.agent_memory import (
    get_application_kits,
    initialize_agent_memory,
    initialize_preferences,
    record_feedback,
)
from hiretrail.memory.cv_memory import (
    initialize_cv_memory,
    save_cv_version,
)
from hiretrail.memory.database import initialize_db
from hiretrail.memory.semantic_memory import (
    compute_embedding,
    cosine_similarity,
    recall_similar_episodes,
)


def make_profile(label):
    profile_id = f"phase3_{label}_{uuid.uuid4().hex[:8]}"
    profile = {
        "profile_id": profile_id,
        "target_roles": ["Developer", "Data Analyst"],
        "skills": ["Python", "SQL", "WordPress"],
        "cv_version": f"cv_{label}",
        "preferences": {
            "work_modes": ["remote"],
            "minimum_match_score": 0,
        },
        "summary": "Builds reporting and web projects.",
    }
    initialize_db()
    initialize_agent_memory()
    initialize_cv_memory()
    initialize_preferences(profile)
    save_cv_version(
        profile_id,
        profile["cv_version"],
        profile["skills"],
        summary=profile["summary"],
        raw_text="Python SQL WordPress reporting website project.",
        projects=[{
            "title": "Reporting Website",
            "description": "Built reporting pages with Python and SQL.",
        }],
    )
    return profile


def save_decision(profile, vacancy, memory_context=None):
    evidence = build_trusted_evidence(profile, vacancy, memory_context)
    return {
        "decision": "save_for_review",
        "reason": "The vacancy matches verified CV evidence.",
        "evidence_used": [evidence[0], evidence[2]],
        "concerns": [],
        "next_step": "Review the application kit.",
    }


def test_cross_job_semantic_recall():
    profile = make_profile("recall")
    record_feedback(
        profile["profile_id"],
        "JOB-A",
        "rejection",
        "No unpaid or WordPress roles",
    )
    vacancy = {
        "job_id": "JOB-B",
        "company": "Example Web",
        "role": "Junior WordPress Developer - Unpaid",
        "required_skills": ["Python"],
        "source": "unit_test",
        "remote": True,
        "description": "Unpaid WordPress development role.",
    }

    recalled = recall_similar_episodes(
        profile["profile_id"],
        "Junior WordPress Developer - Unpaid",
        top_k=3,
    )
    assert recalled and recalled[0]["similarity_score"] >= 0.25, recalled
    assert recall_similar_episodes(
        profile["profile_id"] + "_other",
        "Junior WordPress Developer - Unpaid",
    ) == []
    vector = compute_embedding("deterministic local embedding")
    assert len(vector) == 128
    assert vector == compute_embedding("deterministic local embedding")
    assert cosine_similarity(vector, vector) > 0.999

    with patch.object(workflow, "read_vacancies", return_value=[vacancy]):
        result = workflow.run_review_cycle(
            max_jobs=1,
            decision_function=offline_decision,
            profile_data=profile,
        )

    assert result["success"], result
    evaluated = result["results"][0]
    assert evaluated["decision"] == "skip_vacancy", evaluated
    assert evaluated["similar_past_feedback"][0]["job_id"] == "JOB-A"
    assert result["telemetry"]["semantic_recalls_triggered"] == 1


def test_mcp_json_rpc_tools_and_resources():
    profile = make_profile("mcp")
    record_feedback(
        profile["profile_id"],
        "MCP-JOB",
        "interest",
        "Interested in remote Python and SQL roles.",
    )
    server = HireTrailMCPServer(profile_id=profile["profile_id"])

    listed = server.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
    })
    assert listed["jsonrpc"] == "2.0"
    names = {item["name"] for item in listed["result"]["tools"]}
    assert "recall_episodic_memory" in names
    assert "analyze_cv_project_fit" in names

    recalled = server.handle_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "recall_episodic_memory",
            "arguments": {
                "profile_id": profile["profile_id"],
                "query_text": "remote Python SQL developer",
            },
        },
    })
    assert recalled["jsonrpc"] == "2.0"
    assert recalled["result"]["isError"] is False
    recalled_value = json.loads(recalled["result"]["content"][0]["text"])
    assert recalled_value[0]["job_id"] == "MCP-JOB"

    analyzed = server.handle_message({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "analyze_cv_project_fit",
            "arguments": {
                "profile_id": profile["profile_id"],
                "job_id": "MCP-FIT",
                "role": "Data Analyst",
                "company": "Example Data",
                "required_skills": ["Python", "SQL", "Tableau"],
                "description": "Build reporting dashboards.",
            },
        },
    })
    assert analyzed["result"]["isError"] is False
    fit = json.loads(analyzed["result"]["content"][0]["text"])
    assert {"Python", "SQL"}.issubset(set(fit["matched_skills"]))
    assert "Tableau" in fit["missing_skills"]

    uri = f"hiretrail://profile/{profile['profile_id']}/state"
    state = server.handle_message({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "resources/read",
        "params": {"uri": uri},
    })
    assert state["jsonrpc"] == "2.0"
    state_value = json.loads(state["result"]["contents"][0]["text"])
    assert state_value["profile_id"] == profile["profile_id"]
    assert state_value["active_cv_version"] == profile["cv_version"]

    stream_input = StringIO(
        json.dumps({
            "jsonrpc": "2.0", "id": 5, "method": "initialize",
        }) + "\n"
        + json.dumps({
            "jsonrpc": "2.0", "id": 6, "method": "resources/list",
        }) + "\n"
    )
    stream_output = StringIO()
    server.serve_stdio(stream_input, stream_output)
    stream_responses = [
        json.loads(line) for line in stream_output.getvalue().splitlines()
    ]
    assert [item["id"] for item in stream_responses] == [5, 6]
    assert all(item["jsonrpc"] == "2.0" for item in stream_responses)


def test_eval_telemetry_and_faithfulness():
    profile = make_profile("eval")
    vacancy = {
        "job_id": "EVAL-JOB",
        "company": "Example Data",
        "role": "Data Analyst",
        "required_skills": ["Python", "SQL", "Tableau"],
        "source": "unit_test",
        "remote": True,
        "description": "Analyze reporting data.",
    }
    with patch.object(workflow, "read_vacancies", return_value=[vacancy]):
        result = workflow.run_review_cycle(
            max_jobs=1,
            decision_function=save_decision,
            profile_data=profile,
        )
    assert result["success"], result
    metrics = result["telemetry"]
    assert metrics["total_vacancies"] == 1
    assert metrics["kits_generated"] == 1
    assert metrics["estimated_tokens"] > 0
    assert metrics["latency_ms"] >= 0

    kits = get_application_kits(profile["profile_id"], "EVAL-JOB")
    report = generate_eval_summary(profile["profile_id"])
    assert report["totals"]["kits_generated"] == 1
    assert report["faithfulness"]["kits_evaluated"] == 1
    faithfulness = evaluate_kit_faithfulness(
        kits[0],
        {
            "skills": profile["skills"],
            "summary": profile["summary"],
            "raw_text": "Python SQL WordPress reporting website project.",
            "projects": [{
                "title": "Reporting Website",
                "description": "Built reporting pages with Python and SQL.",
            }],
        },
    )
    assert 0.0 <= faithfulness["faithfulness_score"] <= 1.0
    assert 0.0 <= faithfulness["grounded_claim_ratio"] <= 1.0
    assert faithfulness["safety_passed"] is True


test_cross_job_semantic_recall()
test_mcp_json_rpc_tools_and_resources()
test_eval_telemetry_and_faithfulness()
print("PASS: cross-job semantic episodic recall influences review.")
print("PASS: MCP JSON-RPC tools and resources return valid responses.")
print("PASS: cycle telemetry and kit faithfulness are evaluated.")
