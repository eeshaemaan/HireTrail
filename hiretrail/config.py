"""Centralized paths, environment settings, and canonical values."""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None


ROOT_DIR = Path(__file__).resolve().parent.parent
if load_dotenv is not None:
    load_dotenv(ROOT_DIR / ".env")

DATA_DIR = Path(
    os.environ.get("HIRETRAIL_DATA_DIR") or ROOT_DIR / "data"
).expanduser()
DATABASE_PATH = Path(
    os.environ.get("HIRETRAIL_DB") or ROOT_DIR / "hiretrail.db"
).expanduser()
OUTPUT_DIR = Path(
    os.environ.get("HIRETRAIL_OUTPUT_DIR") or ROOT_DIR / "output"
).expanduser()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MODEL_NAME = os.getenv("HIRETRAIL_MODEL", "gemini-3.5-flash-lite")

FEEDBACK_TYPES = {"rejection", "interest", "correction", "other"}
FEEDBACK_TYPE_ALIASES = {
    "rejected": "rejection",
    "rejection": "rejection",
    "not_interested": "rejection",
    "avoid": "rejection",
    "do_not_recommend": "rejection",
    "irrelevant": "rejection",
    "skip": "rejection",
    "user_opt_out": "rejection",
    "interested": "interest",
    "interest": "interest",
    "correction": "correction",
    "other": "other",
}
ALLOWED_DECISIONS = {
    "save_for_review",
    "investigate_gaps",
    "skip_vacancy",
}


def normalize_feedback_type(value):
    """Map known feedback labels to the canonical feedback vocabulary."""
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return FEEDBACK_TYPE_ALIASES.get(normalized, "other")
