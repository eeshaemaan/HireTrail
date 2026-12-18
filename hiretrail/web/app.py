"""FastAPI REST API and static dashboard for HireTrail."""

import re
import tempfile
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pypdf.errors import PdfReadError

from hiretrail.config import GEMINI_API_KEY
from hiretrail.agents.llm_decision import request_job_decision
from hiretrail.agents.offline_model import offline_decision
from hiretrail.agents.workflow import run_review_cycle
from hiretrail.eval.judge import (
    evaluate_kit_faithfulness,
    generate_eval_summary,
)
from hiretrail.memory.agent_memory import (
    get_agent_traces,
    get_application_kits,
    get_pending_actions,
    get_preference_history,
    get_preferences,
    get_review_cycles,
    initialize_agent_memory,
    initialize_preferences,
    record_feedback,
    resolve_pending_action,
    update_preferences,
    update_application_kit_status,
)
from hiretrail.memory.cv_memory import (
    get_cv_versions,
    initialize_cv_memory,
    save_cv_version,
)
from hiretrail.memory.database import (
    get_execution_logs,
    get_external_jobs,
    initialize_db,
)
from hiretrail.memory.semantic_memory import recall_similar_episodes
from hiretrail.tools.action_executor import (
    execute_approved_actions,
    format_application_kit_markdown,
)
from hiretrail.tools.cv_parser import register_cv_from_file
from hiretrail.tools.matching import analyze_vacancies
from hiretrail.tools.reader import read_candidate_profile, read_vacancies


_STATIC_DIR = Path(__file__).resolve().parent / "static"
_ALLOWED_ACTION_STATUSES = {
    "pending", "approved", "rejected", "executed",
}
_MAX_CV_BYTES = 10 * 1024 * 1024


class CycleRequest(BaseModel):
    model_mode: Literal["offline", "live"] = "live"
    include_external: bool = True
    max_jobs: int = Field(default=5, ge=1, le=50)
    location: Optional[str] = Field(default=None, max_length=200)


class PreferencesRequest(BaseModel):
    target_roles: Optional[list[str]] = Field(default=None, min_length=1)
    work_modes: Optional[list[str]] = Field(default=None, min_length=1)
    minimum_match_score: Optional[int] = Field(
        default=None, ge=0, le=100
    )
    cv_version: Optional[str] = None
    change_reason: str = Field(min_length=1, max_length=500)


class ResolveActionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = ""
    auto_execute: bool = False


class RecallRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=3, ge=1, le=20)


class KitStatusRequest(BaseModel):
    status: Literal["approved", "applied", "interview"]


class KitFeedbackRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


def _setup_profile(profile_id=None):
    initialize_db()
    initialize_agent_memory()
    initialize_cv_memory()
    profile = dict(read_candidate_profile())
    active_profile_id = profile_id or profile["profile_id"]
    if not isinstance(active_profile_id, str) or not active_profile_id.strip():
        raise HTTPException(status_code=400, detail="Invalid profile_id.")
    active_profile_id = active_profile_id.strip()
    profile["profile_id"] = active_profile_id

    try:
        initialize_preferences(profile)
        preferences = get_preferences(active_profile_id)
        versions = get_cv_versions(active_profile_id)
        if not versions:
            save_cv_version(
                active_profile_id,
                profile["cv_version"],
                profile["skills"],
                summary=str(profile.get("summary", "")),
                raw_text=str(profile.get("raw_text", "")),
                projects=profile.get("projects", []),
            )
            versions = get_cv_versions(active_profile_id)
        if not any(
            item["cv_version"] == preferences["cv_version"]
            for item in versions
        ):
            raise HTTPException(
                status_code=409,
                detail="The active CV version is not registered.",
            )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    profile["target_roles"] = list(preferences["target_roles"])
    profile["cv_version"] = preferences["cv_version"]
    profile["preferences"] = {
        **profile.get("preferences", {}),
        "work_modes": list(preferences["work_modes"]),
        "minimum_match_score": preferences["minimum_match_score"],
    }
    return active_profile_id, profile, preferences, versions


def _vacancy_catalog(profile_id):
    vacancies = list(read_vacancies())
    for saved in get_external_jobs(profile_id, limit=500):
        vacancies.append({
            "job_id": saved["job_id"],
            "company": saved["company"],
            "role": saved["role"],
            "required_skills": saved.get("required_skills", []),
            "source": saved.get("source", "external"),
            "source_url": saved.get("source_url"),
            "location": saved.get("location"),
            "remote": saved.get("remote"),
            "work_mode": saved.get("work_mode") or (
                "remote" if saved.get("remote") is True
                else "onsite" if saved.get("remote") is False
                else None
            ),
            "description": saved.get("description", ""),
            "deadline": saved.get("deadline"),
        })
    catalog = {}
    for item in vacancies:
        if not item.get("job_id"):
            continue
        role = str(item.get("role", ""))
        item["apply_url"] = item.get("source_url") or item.get("apply_url")
        item["linkedin_search_url"] = (
            "https://www.linkedin.com/jobs/search/?keywords="
            + quote(role, safe="")
        )
        item["rozee_search_url"] = (
            "https://www.rozee.pk/job/jsearch/q/" + quote(role, safe="")
        )
        catalog[str(item["job_id"])] = item
    return catalog


def _kit_details(profile_id, kit, vacancy):
    preferences = get_preferences(profile_id)
    versions = get_cv_versions(profile_id)
    version_id = kit.get("gap_analysis", {}).get(
        "cv_version", preferences["cv_version"]
    )
    cv_record = next(
        (
            version for version in versions
            if version["cv_version"] == version_id
        ),
        {},
    )
    profile = dict(read_candidate_profile())
    profile["profile_id"] = profile_id
    profile["target_roles"] = preferences["target_roles"]
    profile["cv_version"] = version_id
    profile["preferences"] = {
        **profile.get("preferences", {}),
        "work_modes": preferences["work_modes"],
        "minimum_match_score": preferences["minimum_match_score"],
    }
    analyzed = analyze_vacancies(
        profile,
        [vacancy],
        cv_skills=cv_record.get("skills", []),
        cv_version=version_id,
    )[0]
    return {
        "vacancy": vacancy,
        "match_score": analyzed["skill_match_score"],
        "work_mode": analyzed.get("work_mode"),
        "work_mode_match": analyzed["work_mode_match"],
        "faithfulness": evaluate_kit_faithfulness(kit, cv_record),
    }


def _safe_download_name(job_id):
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(job_id)).strip(".-")
    return (name or "application-kit") + "_application_kit.md"


def create_app():
    app = FastAPI(title="HireTrail", version="2.0.0")
    app.mount(
        "/static",
        StaticFiles(directory=str(_STATIC_DIR)),
        name="static",
    )

    @app.get("/", include_in_schema=False)
    def dashboard():
        index_file = _STATIC_DIR / "index.html"
        if not index_file.is_file():
            raise HTTPException(
                status_code=500, detail="Dashboard frontend is missing."
            )
        return FileResponse(index_file, media_type="text/html")

    @app.get("/api/state")
    def api_state(profile_id: Optional[str] = Query(default=None)):
        pid, profile, preferences, versions = _setup_profile(profile_id)
        cycles = get_review_cycles(pid)
        return {
            "active_profile": profile,
            "profile": profile,
            "profile_id": pid,
            "agent_preferences": preferences,
            "preference_history": get_preference_history(pid, limit=50),
            "active_cv_version": preferences["cv_version"],
            "cv_versions": [
                {
                    "cv_version": item["cv_version"],
                    "skills": item["skills"],
                    "summary": item["summary"],
                    "projects": item["projects"],
                    "created_at": item["created_at"],
                }
                for item in versions
            ],
            "review_cycles": cycles[-20:],
            "telemetry": generate_eval_summary(pid),
        }

    @app.post("/api/cycle/run")
    def api_run_cycle(
        request: CycleRequest,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, profile, _, _ = _setup_profile(profile_id)
        gemini_available = bool(GEMINI_API_KEY)
        use_offline = (
            request.model_mode == "offline" or not gemini_available
        )
        decision_function = offline_decision if use_offline else None
        result = run_review_cycle(
            max_jobs=request.max_jobs,
            include_external=request.include_external,
            decision_function=decision_function,
            use_memory=True,
            profile_data=profile,
            job_location=request.location,
        )
        fallback_used = request.model_mode == "live" and not gemini_available
        if (
            result.get("errors")
            and request.model_mode == "live"
            and not use_offline
        ):
            result = run_review_cycle(
                max_jobs=request.max_jobs,
                include_external=request.include_external,
                decision_function=offline_decision,
                use_memory=True,
                profile_data=profile,
                job_location=request.location,
            )
            fallback_used = True
        if not result.get("success"):
            raise HTTPException(
                status_code=500,
                detail=result.get("error", "Review cycle failed."),
            )
        kits = [
            kit for kit in get_application_kits(pid)
            if kit["run_id"] == result["run_id"]
        ]
        return {
            "cycle_summary": result.get("summary", ""),
            "cycle": result,
            "new_decisions": result.get("results", []),
            "generated_kits": kits,
            "telemetry": generate_eval_summary(pid),
            "model_mode": "offline" if use_offline or fallback_used else "live",
            "fallback_used": fallback_used,
            "job_sources_fallback_used": result.get(
                "external_fallback_used", False
            ),
        }

    @app.post("/api/cv/upload")
    async def api_upload_cv(
        file: UploadFile = File(...),
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        suffix = Path(file.filename or "").suffix.lower()
        temp_path = None
        try:
            if suffix not in {".pdf", ".md", ".txt"}:
                raise HTTPException(
                    status_code=415,
                    detail="Resume must be a .pdf, .md, or .txt file.",
                )
            with tempfile.NamedTemporaryFile(
                prefix="hiretrail_cv_",
                suffix=suffix,
                delete=False,
            ) as temporary:
                temp_path = Path(temporary.name)
                total_bytes = 0
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > _MAX_CV_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail="Resume upload exceeds the 10 MB limit.",
                        )
                    temporary.write(chunk)
            result = register_cv_from_file(pid, temp_path)
            versions = get_cv_versions(pid)
            known_version = any(
                item["cv_version"] == result["cv_version"]
                for item in versions
            )
            if not result.get("saved") and not known_version:
                raise HTTPException(
                    status_code=409,
                    detail=result.get("reason", "CV could not be registered."),
                )
            update_preferences(
                pid,
                cv_version=result["cv_version"],
                reason=f"Activated uploaded CV {result['cv_version']}",
            )
            return {
                "saved": result.get("saved", False),
                "cv_version": result["cv_version"],
                "skills": result["skills"],
                "projects": result["projects"],
            }
        except HTTPException:
            raise
        except (
            ValueError,
            FileNotFoundError,
            UnicodeDecodeError,
            OSError,
            PdfReadError,
        ) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        finally:
            await file.close()
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass

    @app.post("/api/preferences")
    def api_update_preferences(
        request: PreferencesRequest,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, versions = _setup_profile(profile_id)
        updates = {
            key: value
            for key, value in {
                "target_roles": request.target_roles,
                "work_modes": request.work_modes,
                "minimum_match_score": request.minimum_match_score,
                "cv_version": request.cv_version,
            }.items()
            if value is not None
        }
        if not updates:
            raise HTTPException(
                status_code=422,
                detail="Provide at least one preference to update.",
            )
        if "cv_version" in updates and not any(
            item["cv_version"] == updates["cv_version"]
            for item in versions
        ):
            raise HTTPException(
                status_code=404,
                detail="Requested CV version is not registered.",
            )
        try:
            return update_preferences(
                pid,
                **updates,
                reason=request.change_reason,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @app.get("/api/kits")
    def api_kits(profile_id: Optional[str] = Query(default=None)):
        pid, _, _, _ = _setup_profile(profile_id)
        catalog = _vacancy_catalog(pid)
        actions_by_job = {}
        for status in _ALLOWED_ACTION_STATUSES:
            for action in get_pending_actions(pid, status=status):
                actions_by_job.setdefault(action["job_id"], []).append(action)

        kits = []
        for kit in get_application_kits(pid):
            vacancy = catalog.get(
                str(kit["job_id"]),
                {
                    "job_id": kit["job_id"],
                    "company": "Unknown company",
                    "role": "Unknown role",
                    "required_skills": [],
                    "description": "",
                },
            )
            kits.append({
                **kit,
                **_kit_details(pid, kit, vacancy),
                "actions": actions_by_job.get(kit["job_id"], []),
            })
        return {"kits": kits}

    @app.get("/api/kits/{job_id}/download")
    def api_download_kit(
        job_id: str,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        kits = get_application_kits(pid, job_id=job_id)
        if not kits:
            raise HTTPException(status_code=404, detail="Application kit not found.")
        kit = kits[0]
        vacancy = _vacancy_catalog(pid).get(job_id, {})
        company = vacancy.get("company", "Unknown company")
        role = vacancy.get("role", "Unknown role")
        markdown = format_application_kit_markdown(
            kit, job_id, company, role
        )
        return Response(
            content=markdown,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename="
                    f'"{_safe_download_name(job_id)}"'
                )
            },
        )

    @app.post("/api/kits/{job_id}/status")
    def api_update_kit_status(
        job_id: str,
        request: KitStatusRequest,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        if not get_application_kits(pid, job_id=job_id):
            raise HTTPException(status_code=404, detail="Application kit not found.")
        if not update_application_kit_status(pid, job_id, request.status):
            raise HTTPException(status_code=404, detail="Application kit not found.")
        return {"job_id": job_id, "status": request.status}

    @app.post("/api/kits/{job_id}/feedback")
    def api_kit_feedback(
        job_id: str,
        request: KitFeedbackRequest,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        if not get_application_kits(pid, job_id=job_id):
            raise HTTPException(status_code=404, detail="Application kit not found.")
        try:
            feedback_id = record_feedback(
                pid, job_id, "rejection", request.reason.strip()
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return {"job_id": job_id, "feedback_id": feedback_id}

    @app.get("/api/actions")
    def api_actions(
        status: str = Query(default="pending"),
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        if status == "all":
            actions = []
            for selected in ("pending", "approved", "rejected", "executed"):
                actions.extend(get_pending_actions(pid, status=selected))
            actions.sort(key=lambda action: action["id"], reverse=True)
            return {"actions": actions}
        if status not in _ALLOWED_ACTION_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="status must be pending, approved, rejected, executed, or all.",
            )
        return {"actions": get_pending_actions(pid, status=status)}

    @app.post("/api/actions/{action_id}/resolve")
    def api_resolve_action(
        action_id: int,
        request: ResolveActionRequest,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        pending = get_pending_actions(pid, status="pending")
        action = next(
            (item for item in pending if item["id"] == action_id),
            None,
        )
        if action is None:
            raise HTTPException(
                status_code=404,
                detail="Pending action not found for this profile.",
            )
        note = request.note.strip()
        resolution_note = note or (
            f"{request.decision.title()} via dashboard."
        )
        approved = request.decision == "approved"
        resolved = resolve_pending_action(
            action_id,
            approved,
            resolution_note,
            profile_id=pid,
        )
        if not resolved:
            raise HTTPException(
                status_code=409,
                detail="Action could not be resolved.",
            )

        feedback_id = None
        if not approved and note:
            feedback_id = record_feedback(
                pid,
                action["job_id"],
                "rejection",
                note,
            )

        execution = None
        if approved and request.auto_execute:
            execution = execute_approved_actions(
                pid, action_ids=[action_id]
            )
        return {
            "action_id": action_id,
            "decision": request.decision,
            "feedback_id": feedback_id,
            "execution": execution,
        }

    @app.get("/api/traces")
    def api_traces(
        run_id: Optional[str] = Query(default=None),
        job_id: Optional[str] = Query(default=None),
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        return {
            "traces": get_agent_traces(
                pid,
                run_id=run_id,
                job_id=job_id,
            )
        }

    @app.post("/api/memory/recall")
    def api_memory_recall(
        request: RecallRequest,
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        return {
            "query": request.query,
            "episodes": recall_similar_episodes(
                pid,
                request.query,
                top_k=request.top_k,
            ),
        }

    @app.get("/api/logs")
    def api_logs(
        limit: int = Query(default=50, ge=1, le=500),
        profile_id: Optional[str] = Query(default=None),
    ):
        pid, _, _, _ = _setup_profile(profile_id)
        rows = get_execution_logs(pid, limit=limit)
        return {
            "logs": [
                {
                    "id": row[0],
                    "run_id": row[1],
                    "tool_name": row[2],
                    "action": row[3],
                    "status": row[4],
                    "input_summary": row[5],
                    "output_summary": row[6],
                    "error_message": row[7],
                    "started_at": row[8],
                    "finished_at": row[9],
                }
                for row in rows
            ]
        }

    return app


app = create_app()
