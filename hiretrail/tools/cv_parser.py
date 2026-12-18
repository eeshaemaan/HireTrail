"""Extract structured resume data and register immutable CV versions."""

import hashlib
import re
from pathlib import Path

from hiretrail.memory.cv_memory import register_new_cv_version


_KNOWN_SKILLS = {
    "python", "sql", "pandas", "numpy", "scikit-learn",
    "machine learning", "deep learning", "excel", "power bi",
    "tableau", "data visualization", "statistics", "java",
    "javascript", "typescript", "react", "node.js", "aws",
    "azure", "gcp", "docker", "kubernetes", "git",
}
_SECTION = re.compile(
    r"^\s*#{0,3}\s*(summary|skills|technical skills|projects?|"
    r"work experience|experience|education|certifications?)\s*:?\s*$",
    re.IGNORECASE,
)


def _read_resume_text(path):
    extension = path.suffix.lower()
    if extension == ".pdf":
        from pypdf import PdfReader

        pages = PdfReader(str(path)).pages
        return "\n".join(page.extract_text() or "" for page in pages)
    if extension in {".md", ".txt"}:
        return path.read_text(encoding="utf-8-sig")
    raise ValueError("Resume must be a .pdf, .md, or .txt file.")


def _sections(text):
    sections = {}
    current = "summary"
    sections[current] = []
    for line in text.splitlines():
        match = _SECTION.match(line)
        if match:
            current = match.group(1).strip().lower()
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line.strip())
    return {
        name: "\n".join(lines).strip()
        for name, lines in sections.items()
    }


def _extract_skills(text, sections):
    skill_text = "\n".join(
        value
        for name, value in sections.items()
        if "skill" in name
    )
    extracted = []
    if skill_text:
        for item in re.split(r"[,;|\n•]+", skill_text):
            skill = re.sub(r"^[-*\s]+", "", item).strip()
            if skill and len(skill) <= 80:
                extracted.append(skill)
    lowered_text = text.lower()
    for skill in sorted(_KNOWN_SKILLS):
        if re.search(r"(?<![\w+#.])" + re.escape(skill) + r"(?![\w+#.])", lowered_text):
            extracted.append(skill)
    unique = {}
    for skill in extracted:
        unique.setdefault(skill.casefold(), skill)
    return sorted(unique.values(), key=str.casefold)


def _extract_projects(sections):
    project_text = next(
        (
            value for name, value in sections.items()
            if "project" in name
        ),
        "",
    )
    projects = []
    current = None
    for line in project_text.splitlines():
        line = line.strip()
        if not line:
            continue
        item = re.sub(r"^[-*•]\s*", "", line)
        if current is None or line.startswith(("-", "*", "•")):
            if current:
                projects.append(current)
            current = {"title": item[:200], "description": ""}
        else:
            current["description"] = (
                f"{current['description']} {item}".strip()
            )[:1000]
    if current:
        projects.append(current)
    return projects


def parse_and_register_cv(profile_id, file_path):
    """Parse a resume file and register its content as a new CV version."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Resume file not found: {path}")
    raw_text = _read_resume_text(path)
    if not raw_text.strip():
        raise ValueError("No readable text was extracted from the resume.")

    sections = _sections(raw_text)
    skills = _extract_skills(raw_text, sections)
    projects = _extract_projects(sections)
    summary = next(
        (
            line.strip()
            for line in raw_text.splitlines()
            if line.strip()
        ),
        "",
    )[:2000]
    digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:12]
    cv_version = f"cv_{digest}"
    result = register_new_cv_version(
        profile_id=profile_id,
        cv_version=cv_version,
        skills=skills,
        summary=summary,
        raw_text=raw_text,
        projects=projects,
    )
    return {**result, "skills": skills, "projects": projects}


def register_cv_from_file(profile_id, file_path):
    """Compatibility-named entry point for parsing and registering a CV."""
    return parse_and_register_cv(profile_id, file_path)
