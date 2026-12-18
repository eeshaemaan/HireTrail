import test_env  # noqa: F401

import atexit
import os
import shutil
import tempfile
import uuid
from urllib.error import URLError
from unittest.mock import patch

from fastapi.testclient import TestClient

import hiretrail.agents.workflow as workflow
import hiretrail.web.app as web_app
import hiretrail.tools.external_jobs as external_jobs


_output_dir = tempfile.mkdtemp(prefix="hiretrail_web_output_")
os.environ["HIRETRAIL_OUTPUT_DIR"] = _output_dir
atexit.register(shutil.rmtree, _output_dir, ignore_errors=True)

profile_id = f"web_test_{uuid.uuid4().hex[:8]}"
vacancy = {
    "job_id": "WEB-001",
    "company": "Example Security",
    "role": "Cyber Intern",
    "required_skills": ["Python", "SQL"],
    "work_mode": "Remote",
    "remote": True,
    "description": "Review security data and prepare reports.",
    "source": "web_api_test",
    "source_url": "https://example.test/cyber-intern",
}

app = web_app.create_app()
client = TestClient(app)
profile_query = {"profile_id": profile_id}


def test_dashboard_state_and_cycle():
    response = client.get("/")
    assert response.status_code == 200
    assert "Upload your resume" in response.text
    assert "Launch My 4 AI Agents" in response.text
    assert "Behind the Scenes" in response.text
    assert client.get("/static/styles.css").status_code == 200

    state_response = client.get("/api/state", params=profile_query)
    assert state_response.status_code == 200, state_response.text
    state = state_response.json()
    assert state["profile_id"] == profile_id
    assert state["active_profile"]["profile_id"] == profile_id
    assert state["agent_preferences"]["cv_version"] == "cv_v1"
    assert "telemetry" in state

    with patch.object(workflow, "read_vacancies", return_value=[vacancy]), \
            patch.object(web_app, "read_vacancies", return_value=[vacancy]):
        cycle_response = client.post(
            "/api/cycle/run",
            params=profile_query,
            json={
                "model_mode": "offline",
                "include_external": False,
                "max_jobs": 1,
            },
        )
        assert cycle_response.status_code == 200, cycle_response.text
        cycle = cycle_response.json()
        assert cycle["new_decisions"][0]["decision"] == "save_for_review"
        assert cycle["generated_kits"]

        kits_response = client.get("/api/kits", params=profile_query)
        assert kits_response.status_code == 200, kits_response.text
        kits = kits_response.json()["kits"]
        assert kits and kits[0]["job_id"] == vacancy["job_id"]
        assert "faithfulness" in kits[0]
        gap = kits[0]["gap_analysis"]
        assert 0 <= gap["ats_score"] <= 100
        assert isinstance(gap["matched_keywords"], list)
        assert isinstance(gap["missing_keywords"], list)
        assert kits[0]["recruiter_dm"]
        assert len(kits[0]["recruiter_dm"]) < 300
        assert kits[0]["cold_email"]
        status_response = client.post(
            f"/api/kits/{vacancy['job_id']}/status",
            params=profile_query,
            json={"status": "interview"},
        )
        assert status_response.status_code == 200, status_response.text
        assert status_response.json()["status"] == "interview"
        refreshed_kits = client.get(
            "/api/kits", params=profile_query
        ).json()["kits"]
        assert refreshed_kits[0]["application_status"] == "interview"

        traces_response = client.get(
            "/api/traces",
            params={**profile_query, "job_id": vacancy["job_id"]},
        )
        assert traces_response.status_code == 200, traces_response.text
        assert {
            "scout", "gap_analyzer", "tailor", "critic",
        }.issubset({trace["agent_name"] for trace in traces_response.json()["traces"]})

        actions_response = client.get(
            "/api/actions",
            params={**profile_query, "status": "all"},
        )
        assert actions_response.status_code == 200, actions_response.text
        pending = next(
            action for action in actions_response.json()["actions"]
            if action["status"] == "pending"
        )

        resolve_response = client.post(
            f"/api/actions/{pending['id']}/resolve",
            params=profile_query,
            json={
                "decision": "approved",
                "note": "The kit is grounded.",
                "auto_execute": True,
            },
        )
        assert resolve_response.status_code == 200, resolve_response.text
        execution = resolve_response.json()["execution"]
        assert execution and execution[0]["success"], execution

        download_response = client.get(
            f"/api/kits/{vacancy['job_id']}/download",
            params=profile_query,
        )
        assert download_response.status_code == 200, download_response.text
        assert "attachment;" in download_response.headers["content-disposition"]
        assert "## Critic Audit Score" in download_response.text
        assert "## Tailored Resume Bullets" in download_response.text

        rejected_vacancy = {
            **vacancy,
            "job_id": "WEB-REJECT",
            "role": "Unpaid Cyber Intern",
            "description": "Unpaid internship supporting security analysis.",
        }
        with patch.object(
            workflow, "read_vacancies", return_value=[rejected_vacancy]
        ), patch.object(
            web_app, "read_vacancies", return_value=[rejected_vacancy]
        ):
            second_cycle = client.post(
                "/api/cycle/run",
                params=profile_query,
                json={
                    "model_mode": "offline",
                    "include_external": False,
                    "max_jobs": 1,
                },
            )
        assert second_cycle.status_code == 200, second_cycle.text
        reject_pending = next(
            action for action in client.get(
                "/api/actions",
                params={**profile_query, "status": "pending"},
            ).json()["actions"]
            if action["job_id"] == rejected_vacancy["job_id"]
        )
        rejected_response = client.post(
            f"/api/actions/{reject_pending['id']}/resolve",
            params=profile_query,
            json={
                "decision": "rejected",
                "note": "No unpaid roles, please.",
            },
        )
        assert rejected_response.status_code == 200, rejected_response.text
        assert rejected_response.json()["feedback_id"]

        recall_response = client.post(
            "/api/memory/recall",
            params=profile_query,
            json={"query": "unpaid Cyber Intern", "top_k": 3},
        )
        assert recall_response.status_code == 200, recall_response.text
        episodes = recall_response.json()["episodes"]
        assert any(
            episode["metadata"].get("feedback_type") == "rejection"
            for episode in episodes
        ), episodes

        logs_response = client.get("/api/logs", params=profile_query)
        assert logs_response.status_code == 200, logs_response.text
        assert logs_response.json()["logs"]

    upload_response = client.post(
        "/api/cv/upload",
        params=profile_query,
        files={
            "file": (
                "resume.md",
                b"# Skills\nPython, Rust\n\n# Projects\n"
                b"- Secure Portal\n  Built access controls.\n",
                "text/markdown",
            )
        },
    )
    assert upload_response.status_code == 200, upload_response.text
    uploaded = upload_response.json()
    assert "Python" in uploaded["skills"]
    assert uploaded["projects"][0]["title"] == "Secure Portal"

    preferences_response = client.post(
        "/api/preferences",
        params=profile_query,
        json={
            "target_roles": ["Cyber Intern", "Security Analyst"],
            "work_modes": ["remote"],
            "minimum_match_score": 25,
            "cv_version": uploaded["cv_version"],
            "change_reason": "Updated web dashboard preferences.",
        },
    )
    assert preferences_response.status_code == 200, preferences_response.text
    updated_state = client.get("/api/state", params=profile_query).json()
    assert updated_state["active_cv_version"] == uploaded["cv_version"]
    assert updated_state["preference_history"]


test_dashboard_state_and_cycle()


def test_official_job_api_normalization_and_redirects():
    def fake_fetch(url):
        if "themuse.com" in url:
            return {
                "results": [{
                    "id": 101,
                    "name": "Data Scientist",
                    "company": {"name": "Muse Labs"},
                    "locations": [{"name": "Remote"}],
                    "categories": [{"name": "Data Science"}],
                    "refs": {"landing_page": "https://jobs.example/muse"},
                    "contents": "Build data products.",
                }]
            }
        if "arbeitnow.com" in url:
            return {
                "data": [{
                    "id": 202,
                    "slug": "ai-engineer",
                    "title": "AI Engineer",
                    "company_name": "Arbeit Labs",
                    "url": "https://jobs.example/arbeit",
                    "location": "Berlin",
                    "tags": ["Python", "AI"],
                    "description": "Build AI tools.",
                }]
            }
        if "himalayas.app" in url:
            return {"jobs": []}
        if "jobicy.com" in url or "remotive.com" in url:
            if "remotive.com" in url:
                return {"jobs": [{
                    "id": 303,
                    "title": "Data Scientist",
                    "company_name": "Muse Labs",
                    "url": "https://jobs.example/remotive-duplicate",
                    "candidate_required_location": "Remote",
                    "tags": ["Python"],
                    "description": "A duplicate listing.",
                }]}
            return {"jobs": []}
        raise AssertionError(f"Unexpected API URL: {url}")

    with patch.object(external_jobs, "_fetch_json", side_effect=fake_fetch):
        jobs = external_jobs.fetch_live_jobs(
            ["Data Scientist", "AI Engineer"], limit=5
        )
    assert len(jobs) == 2, jobs
    data_scientist = [
        job for job in jobs if job["role"] == "Data Scientist"
    ]
    assert len(data_scientist) == 1, data_scientist
    assert data_scientist[0]["source"] in {"the_muse", "remotive"}
    assert data_scientist[0]["apply_url"] in {
        "https://jobs.example/muse",
        "https://jobs.example/remotive-duplicate",
    }
    by_source = {job["source"]: job for job in jobs}
    assert by_source["arbeitnow"]["required_skills"] == ["Python", "AI"]
    for job in jobs:
        assert job["linkedin_search_url"].startswith(
            "https://www.linkedin.com/jobs/search/?keywords="
        )
        assert job["rozee_search_url"].startswith(
            "https://www.rozee.pk/job/jsearch/q/"
        )
        assert job["role"].replace(" ", "%20") in job["linkedin_search_url"]

    local_job = {
        "job_id": "LOCAL-1",
        "role": "Data Scientist",
        "company": "Local Example",
        "required_skills": ["Python"],
        "source": "local_demo",
        "work_mode": "Remote",
    }
    with patch.object(
        external_jobs, "_fetch_json", side_effect=URLError("offline")
    ), patch.object(
        external_jobs, "read_vacancies", return_value=[local_job]
    ):
        fallback = external_jobs.fetch_live_jobs(["Data Scientist"])
    assert len(fallback) == 1
    assert fallback[0]["source"] == "local_demo"
    assert fallback[0]["linkedin_search_url"].startswith(
        "https://www.linkedin.com/jobs/search/"
    )


test_official_job_api_normalization_and_redirects()
print("PASS: guided dashboard, preferences, CV upload, and status tracking.")
print("PASS: offline cycle, ATS/outreach fields, traces, exports, recall, and logs.")
print("PASS: official job source normalization and search redirect URLs.")
