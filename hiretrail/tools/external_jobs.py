# Import datetime tools to record when jobs are retrieved.
from datetime import datetime, timezone

# Import urllib tools to send an HTTP request without an extra package.
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# Import json to convert the API response into Python data.
import json


# Primary API (Remotive) - 100% Free, No Key Required, Very Reliable
REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs?limit=20"

# Backup API (Himalayas) - Also free, no key required
HIMALAYAS_API_URL = "https://himalayas.app/jobs/api?limit=20"


def fetch_external_jobs(limit=20):
    """
    Retrieve real job listings and normalize them for HireTrail.
    Tries Remotive first, falls back to Himalayas if blocked.
    This function does not save anything to the database.
    """

    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer.")

    retrieved_at = datetime.now(timezone.utc).isoformat()

    # --- Try Primary API (Remotive) First ---
    try:
        request = Request(
            REMOTIVE_API_URL,
            headers={"User-Agent": "HireTrail/1.0"},
        )
        with urlopen(request, timeout=20) as response:
            content_type = response.headers.get("Content-Type", "")
            if "json" not in content_type.lower():
                raise ValueError("The job API did not return JSON.")
            response_text = response.read().decode("utf-8")
        payload = json.loads(response_text)

        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise ValueError("Unexpected Remotive API response structure.")

        normalized_jobs = []
        seen_ids = set()

        for item in payload["jobs"]:
            if not isinstance(item, dict):
                continue
            title = item.get("title")
            company = item.get("company_name")
            source_url = item.get("url")
            
            if not all(isinstance(v, str) and v.strip() for v in (title, company, source_url)):
                continue
            if not source_url.startswith(("https://", "http://")):
                continue

            external_id = item.get("id") or source_url
            job_id = f"remotive:{external_id}"
            if job_id in seen_ids:
                continue
            seen_ids.add(job_id)

            tags = item.get("tags", [])
            if not isinstance(tags, list):
                tags = []
            required_skills = sorted({
                tag.strip() for tag in tags
                if isinstance(tag, str) and tag.strip()
            })

            normalized_jobs.append({
                "job_id": job_id,
                "company": company.strip(),
                "role": title.strip(),
                "required_skills": required_skills,
                "source": "remotive",
                "source_url": source_url.strip(),
                "retrieved_at": retrieved_at,
                "location": item.get("candidate_required_location"),
                "remote": True,
                "description": item.get("description"),
                "deadline": None,
            })
            if len(normalized_jobs) >= limit:
                break
        return normalized_jobs

    except Exception as primary_error:
        print(f"WARNING: Remotive API failed. Switching to backup. Error: {primary_error}")

    # --- Backup: Himalayas API ---
    try:
        request = Request(
            HIMALAYAS_API_URL,
            headers={"User-Agent": "HireTrail/1.0"},
        )
        with urlopen(request, timeout=20) as response:
            response_text = response.read().decode("utf-8")
        payload = json.loads(response_text)

        job_list = payload if isinstance(payload, list) else payload.get("jobs", [])
        if not isinstance(job_list, list):
            raise ValueError("Unexpected Himalayas response.")

        normalized_jobs = []
        seen_ids = set()

        for item in job_list:
            if not isinstance(item, dict):
                continue
            title = item.get("title")
            company = item.get("companyName")
            source_url = item.get("applicationLink")
            if not all(isinstance(v, str) and v.strip() for v in (title, company, source_url)):
                continue
            if not source_url.startswith(("https://", "http://")):
                continue

            external_id = item.get("guid") or source_url
            job_id = f"himalayas:{external_id.strip()}"
            if job_id in seen_ids:
                continue
            seen_ids.add(job_id)

            tags = item.get("categories", [])
            if not isinstance(tags, list):
                tags = []
            required_skills = sorted({
                tag.strip() for tag in tags
                if isinstance(tag, str) and tag.strip()
            })

            normalized_jobs.append({
                "job_id": job_id,
                "company": company.strip(),
                "role": title.strip(),
                "required_skills": required_skills,
                "source": "himalayas",
                "source_url": source_url.strip(),
                "retrieved_at": retrieved_at,
                "location": None,
                "remote": True,
                "description": item.get("description"),
                "deadline": None,
            })
            if len(normalized_jobs) >= limit:
                break
        return normalized_jobs

    except Exception as backup_error:
        raise RuntimeError(
            "Both primary and backup job APIs are unreachable. "
            f"Backup error: {backup_error}"
        ) from backup_error