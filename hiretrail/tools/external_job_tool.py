
import uuid

from hiretrail.memory.database import log_execution, save_external_job
from hiretrail.tools.external_jobs import fetch_external_jobs


def retrieve_and_save_external_jobs(profile_id, limit=10):
    """
    Fetch external jobs, save new listings, and log the execution.
    """

    run_id = str(uuid.uuid4())

    # Keep the input summary small and readable.
    input_summary = f"profile_id={profile_id}, limit={limit}"

    try:
        # Step 1: Retrieve jobs from the external API.
        jobs = fetch_external_jobs(limit=limit)

        saved_count = 0
        duplicate_count = 0

        # Step 2: Save each job to persistent storage.
        for job in jobs:
            was_saved = save_external_job(profile_id, job)

            if was_saved:
                saved_count += 1
            else:
                duplicate_count += 1

        # Step 3: Record the successful execution.
        log_execution(
            run_id=run_id,
            profile_id=profile_id,
            tool_name="external_job_retrieval",
            action="fetch_and_save",
            status="success",
            input_summary=input_summary,
            output_summary=(
                f"fetched={len(jobs)}, "
                f"saved={saved_count}, "
                f"duplicates={duplicate_count}"
            ),
            idempotency_key=f"{run_id}:external_job_retrieval",
        )

        return {
            "success": True,
            "run_id": run_id,
            "fetched": len(jobs),
            "saved": saved_count,
            "duplicates": duplicate_count,
            "jobs": jobs,
        }

    except Exception as error:
        # Record failures so we can inspect them later.
        log_execution(
            run_id=run_id,
            profile_id=profile_id,
            tool_name="external_job_retrieval",
            action="fetch_and_save",
            status="error",
            input_summary=input_summary,
            error_message=str(error),
            idempotency_key=f"{run_id}:external_job_retrieval",
        )

        return {
            "success": False,
            "run_id": run_id,
            "error": str(error),
        }
