
# Import json so Python can read data stored in JSON files.
import json
# Import Path to work with file and folder locations.
from pathlib import Path

from hiretrail.config import DATA_DIR


def read_json_file(filename):
    # Read a JSON file from HireTrail's data folder.
    # The filename is provided when this function is called.

    # Build the complete path to the requested file.
    file_path = DATA_DIR / filename

    # Allow only these two files to be read by this function.
    # This prevents callers from requesting unexpected filenames.
    allowed_files = {
        "candidate_profile.json",
        "vacancies.json",
    }

    # Reject any filename that is not on the allowed list.
    if filename not in allowed_files:
        raise ValueError("Unsupported input file.")

    # Open the file in read mode using UTF-8 text encoding.
    # "with" automatically closes the file after reading it.
    with file_path.open("r", encoding="utf-8") as file:

        # Convert the JSON text into Python dictionaries and lists.
        # Return the converted data to the function that called us.
        return json.load(file)


def read_candidate_profile():
    # Load the candidate's profile and check that its structure is valid.

    # Read candidate_profile.json using our helper function above.
    profile = read_json_file("candidate_profile.json")

    # List the fields that every candidate profile must contain.
    required_fields = {
        "profile_id",    # Identifies the candidate's profile.
        "target_roles",  # Job roles the candidate wants.
        "skills",        # Skills the candidate has listed.
        "cv_version",    # Identifies the current CV version.
        "preferences",   # Stores preferences such as work mode.
    }

    # A profile must be a dictionary, like a JSON object.
    # A dictionary stores information as key-value pairs.
    if not isinstance(profile, dict):
        raise ValueError("Candidate profile must be a JSON object.")

    # Check that every required field exists in the profile.
    # Extra fields are allowed; required fields cannot be missing.
    if not required_fields.issubset(profile):
        raise ValueError("Candidate profile is missing required fields.")

    # target_roles must be a list, such as ["Data Analyst", "AI Engineer"].
    if not isinstance(profile["target_roles"], list):
        raise ValueError("target_roles must be a list.")

    # skills must also be a list, such as ["Python", "SQL"].
    if not isinstance(profile["skills"], list):
        raise ValueError("skills must be a list.")

    # Return the validated profile so other parts of HireTrail can use it.
    return profile


def read_vacancies():
    # Load and validate the job vacancies stored in vacancies.json.

    # Read the vacancy file and convert its JSON into Python data.
    vacancies = read_json_file("vacancies.json")

    # The file must contain a list of job vacancies.
    # Each vacancy in that list should be a dictionary.
    if not isinstance(vacancies, list):
        raise ValueError("Vacancies must be a JSON list.")

    # List the fields that every vacancy must contain.
    required_fields = {
        "job_id",           # Unique identifier for the vacancy.
        "company",          # Company offering the job.
        "role",             # Job title.
        "required_skills",  # Skills requested by the employer.
        "source",           # Where the vacancy information came from.
    }

    # Create an empty set to remember job IDs we have already seen.
    # A set stores unique values and makes duplicate checks convenient.
    seen_ids = set()

    # Go through each vacancy in the list, one at a time.
    for vacancy in vacancies:

        # Each vacancy must be a dictionary containing its information.
        if not isinstance(vacancy, dict):
            raise ValueError("Each vacancy must be a JSON object.")

        # Check that all required fields exist in this vacancy.
        if not required_fields.issubset(vacancy):
            raise ValueError("A vacancy is missing required fields.")

        # Check that the job ID, company, role, and source are all
        # non-empty strings. "all()" passes only if every check passes.
        # "strip()" detects strings containing only spaces.
        if not all(
            isinstance(vacancy[field], str) and vacancy[field].strip()
            for field in ("job_id", "company", "role", "source")
        ):
            raise ValueError("Vacancy identifiers and names must be non-empty.")

        # The required skills must be stored as a list.
        if not isinstance(vacancy["required_skills"], list):
            raise ValueError("required_skills must be a list.")

        # Check whether this job ID has already appeared in this file.
        # If it has, stop because the input contains a duplicate ID.
        if vacancy["job_id"] in seen_ids:
            raise ValueError(
                f"Duplicate job ID in input file: {vacancy['job_id']}"
            )

        # Remember this ID so we can detect it if it appears again.
        seen_ids.add(vacancy["job_id"])

    # If all vacancies pass validation, return the complete list.
    return vacancies
