"""Fetch and normalize listings from official public job-board APIs."""

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from hiretrail.tools.reader import read_vacancies


logger = logging.getLogger(__name__)

SOURCE_URLS = {
    "the_muse": "https://www.themuse.com/api/public/jobs?page=1",
    "himalayas": "https://himalayas.app/jobs/api?limit=20",
    "arbeitnow": "https://www.arbeitnow.com/api/job-board-api",
    "jobicy": "https://jobicy.com/api/v2/remote-jobs?count=20",
    "remotive": "https://remotive.com/api/remote-jobs",
}


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _first_text(item, *keys):
    for key in keys:
        value = _text(item.get(key))
        if value:
            return value
    return ""


def _list_of_text(value):
    if not isinstance(value, list):
        return []
    output = []
    for entry in value:
        if isinstance(entry, str) and entry.strip():
            output.append(entry.strip())
        elif isinstance(entry, dict):
            name = _first_text(entry, "name", "title")
            if name:
                output.append(name)
    return list(dict.fromkeys(output))


def _location(item, source):
    value = item.get("location") or item.get("locations")
    if isinstance(value, list):
        parts = _list_of_text(value)
        if parts:
            return ", ".join(parts)
    if isinstance(value, dict):
        value = value.get("name")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return _first_text(
        item,
        "jobGeo",
        "candidate_required_location",
        "locationName",
    ) or ("Remote" if source in {"himalayas", "jobicy", "remotive"} else "")


def normalize_job_payload(source, item, retrieved_at=None):
    """Convert one API record into HireTrail's common vacancy shape."""
    if not isinstance(item, dict):
        return None

    company_value = item.get("company")
    company = (
        _first_text(company_value, "name", "display_name")
        if isinstance(company_value, dict)
        else _text(company_value)
    ) or _first_text(item, "companyName", "company_name")
    role = _first_text(item, "title", "jobTitle", "name")
    apply_url = _first_text(
        item, "applicationLink", "url", "job_url", "apply_url"
    )
    if not apply_url and isinstance(item.get("refs"), dict):
        apply_url = _text(item["refs"].get("landing_page"))
    if not role or not company or not apply_url:
        return None
    if not apply_url.startswith(("https://", "http://")):
        return None

    raw_skills = (
        item.get("required_skills")
        or item.get("tags")
        or item.get("categories")
        or item.get("jobIndustry")
        or item.get("jobType")
        or []
    )
    skills = _list_of_text(raw_skills)
    location = _location(item, source)
    remote_hint = item.get("remote")
    if isinstance(remote_hint, str):
        remote_hint = remote_hint.strip().lower() in {"yes", "true", "remote"}
    work_mode = (
        "remote"
        if remote_hint is True or source in {"himalayas", "jobicy", "remotive"}
        else "hybrid"
        if "hybrid" in location.lower()
        else "onsite"
    )
    external_id = _first_text(item, "id", "guid", "slug") or apply_url
    job_id = f"{source}:{external_id}"
    if retrieved_at is None:
        retrieved_at = datetime.now(timezone.utc).isoformat()

    linkedin_url = (
        "https://www.linkedin.com/jobs/search/?keywords="
        + quote(role, safe="")
    )
    rozee_url = "https://www.rozee.pk/job/jsearch/q/" + quote(role, safe="")
    return {
        "job_id": job_id,
        "role": role,
        "company": company,
        "location": location or None,
        "work_mode": work_mode,
        "remote": work_mode == "remote",
        "required_skills": skills,
        "description": _first_text(item, "description", "contents", "jobDescription"),
        "apply_url": apply_url,
        "source_url": apply_url,
        "source": source,
        "retrieved_at": retrieved_at,
        "linkedin_search_url": linkedin_url,
        "rozee_search_url": rozee_url,
    }


def _extract_items(source, payload):
    if source == "the_muse":
        items = payload.get("results") if isinstance(payload, dict) else None
        return items if isinstance(items, list) else None
    if source in {"arbeitnow", "jobicy", "remotive"}:
        if not isinstance(payload, dict):
            return None
        key = "data" if source == "arbeitnow" else "jobs"
        items = payload.get(key)
        return items if isinstance(items, list) else None
    if source == "himalayas":
        if isinstance(payload, list):
            return payload
        items = payload.get("jobs") if isinstance(payload, dict) else None
        return items if isinstance(items, list) else None
    if source == "adzuna":
        items = payload.get("results") if isinstance(payload, dict) else None
        return items if isinstance(items, list) else None
    return None


def _source_urls():
    urls = dict(SOURCE_URLS)
    app_id = os.getenv("ADZUNA_APP_ID")
    app_key = os.getenv("ADZUNA_APP_KEY")
    if app_id and app_key:
        urls["adzuna"] = (
            "https://api.adzuna.com/v1/api/jobs/gb/search/1?"
            + urlencode({"app_id": app_id, "app_key": app_key, "results_per_page": 20})
        )
    return urls


def _fetch_json(url):
    request = Request(url, headers={"User-Agent": "HireTrail/1.0"})
    with urlopen(request, timeout=5) as response:
        content_type = response.headers.get("Content-Type", "")
        if "json" not in content_type.lower():
            raise ValueError("The job API did not return JSON.")
        return json.loads(response.read().decode("utf-8"))


def _role_score(role, roles):
    normalized = role.casefold()
    if not roles:
        return 0
    for desired in roles:
        sought = desired.casefold()
        if sought in normalized or normalized in sought:
            return 100 + len(sought)
    role_words = set(normalized.split())
    return max(
        (len(role_words.intersection(item.casefold().split())) for item in roles),
        default=0,
    )


def _local_fallback(roles, limit, location):
    jobs = []
    for item in read_vacancies():
        role = _text(item.get("role"))
        score = _role_score(role, roles)
        if roles and score == 0:
            continue
        job = normalize_job_payload(
            item.get("source", "local_demo"),
            {
                **item,
                "title": role,
                "company_name": item.get("company"),
                "url": item.get("source_url"),
                "remote": item.get("remote", item.get("work_mode") == "Remote"),
            },
        )
        if job is None:
            job = {
                **item,
                "role": role,
                "apply_url": item.get("source_url"),
                "source_url": item.get("source_url"),
                "work_mode": item.get("work_mode"),
                "linkedin_search_url": (
                    "https://www.linkedin.com/jobs/search/?keywords="
                    + quote(role, safe="")
                ),
                "rozee_search_url": (
                    "https://www.rozee.pk/job/jsearch/q/"
                    + quote(role, safe="")
                ),
            }
        if location and job.get("location"):
            if location.casefold() not in str(job["location"]).casefold():
                if job.get("work_mode") != "remote":
                    continue
        jobs.append((score, job))
    jobs.sort(key=lambda pair: pair[0], reverse=True)
    return [job for _, job in jobs[:limit]]


def fetch_live_jobs(roles, limit=15, location=None):
    """Query public APIs in parallel, rank jobs for requested roles, and normalize."""
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer.")
    if not isinstance(roles, (list, tuple)) or not all(
        isinstance(role, str) for role in roles
    ):
        raise ValueError("roles must be a list of strings.")
    desired_roles = [role.strip() for role in roles if role.strip()]
    source_urls = _source_urls()
    retrieved_at = datetime.now(timezone.utc).isoformat()
    successful_sources = 0
    normalized_jobs = []

    with ThreadPoolExecutor(max_workers=len(source_urls)) as executor:
        future_sources = {
            executor.submit(_fetch_json, url): source
            for source, url in source_urls.items()
        }
        for future in as_completed(future_sources):
            source = future_sources[future]
            try:
                payload = future.result()
            except (OSError, TimeoutError, ValueError, UnicodeError) as error:
                logger.warning("Public job source %s failed: %s", source, error)
                continue
            items = _extract_items(source, payload)
            if items is None:
                logger.warning(
                    "Public job source %s returned an unexpected JSON shape.",
                    source,
                )
                continue
            successful_sources += 1
            for item in items:
                job = normalize_job_payload(source, item, retrieved_at)
                if job:
                    normalized_jobs.append(job)

    if successful_sources == 0:
        logger.warning(
            "All public job sources failed; using bundled vacancy examples."
        )
        return _local_fallback(desired_roles, limit, location)

    deduplicated = {}
    for job in normalized_jobs:
        key = (job["role"].casefold(), job["company"].casefold())
        score = _role_score(job["role"], desired_roles)
        if desired_roles and score == 0:
            continue
        current = deduplicated.get(key)
        if current is None or score > current[0]:
            deduplicated[key] = (score, job)

    ranked = sorted(
        deduplicated.values(),
        key=lambda pair: (pair[0], pair[1]["role"].casefold()),
        reverse=True,
    )
    if location:
        region = location.strip().casefold()
        located = [
            pair for pair in ranked
            if pair[1].get("work_mode") == "remote"
            or not pair[1].get("location")
            or region in pair[1]["location"].casefold()
        ]
        ranked = located
    return [job for _, job in ranked[:limit]]


def fetch_external_jobs(limit=20, roles=None):
    """Backward-compatible public-job fetcher."""
    return fetch_live_jobs(roles or [], limit=limit)
