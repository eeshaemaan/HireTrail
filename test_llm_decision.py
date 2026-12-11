import test_env  # noqa: F401  (use a temporary database)

"""Unit tests for HireTrail's LLM decision validation."""

import unittest

from hiretrail.agents.llm_decision import (
    build_trusted_evidence,
    _validate_decision,
)


class TestLLMDecision(unittest.TestCase):

    def setUp(self):
        self.profile = {
            "target_roles": ["Data Analyst"],
            "cv_version": "cv_v1",
            "skills": ["Python", "SQL"],
            "preferences": {
                "work_modes": ["Remote"],
                "minimum_match_score": 60,
            },
        }

        self.vacancy = {
            "job_id": "TEST-001",
            "role": "Junior Data Analyst",
            "company": "Example Company",
            "score": 85,
            "skill_match_score": 85,
            "matching_skills": ["Python", "SQL"],
            "missing_skills": ["Power BI"],
            "target_role_match": True,
            "work_mode_match": True,
            "job_url": "https://example.com/jobs/123",
        }

        self.memory_context = {
            "target_roles": ["Junior AI Engineer"],
            "work_modes": ["Remote"],
            "minimum_match_score": 70,
            "current_cv_version": "cv_v1",
            "current_cv_skills": ["Python", "SQL"],
            "feedback": [],
        }

        self.evidence = build_trusted_evidence(
            self.profile,
            self.vacancy,
            self.memory_context,
        )

    def test_current_preferences_are_used(self):
        self.assertIn(
            "current_target_roles: Junior AI Engineer",
            self.evidence,
        )
        self.assertIn(
            "minimum_match_score: 70",
            self.evidence,
        )
        self.assertNotIn(
            "current_target_roles: Data Analyst",
            self.evidence,
        )
        self.assertIn("job_url: https://example.com/jobs/123", self.evidence)
        self.assertIn("work_mode_match: True", self.evidence)

    def test_valid_decision_is_accepted(self):
        # Evidence must exactly match a trusted evidence item.
        missing_skills_evidence = next(
            item
            for item in self.evidence
            if item.startswith("missing_skills:")
        )

        result = {
            "decision": "investigate_gaps",
            "reason": "The vacancy lists a skill gap.",
            "evidence_used": [missing_skills_evidence],
            "concerns": [
                "Power BI is not in the saved CV skills."
            ],
            "next_step": "Review the Power BI requirement.",
        }

        validated = _validate_decision(
            result,
            self.evidence,
        )

        self.assertEqual(
            validated["decision"],
            "investigate_gaps",
        )
        self.assertEqual(
            validated["evidence_used"],
            [missing_skills_evidence],
        )

    def test_unsupported_decision_is_rejected(self):
        result = {
            "decision": "submit_application",
            "reason": "Apply now.",
            "evidence_used": [self.evidence[0]],
            "concerns": [],
            "next_step": "Submit the application.",
        }

        with self.assertRaises(ValueError):
            _validate_decision(result, self.evidence)

    def test_invented_evidence_is_rejected(self):
        result = {
            "decision": "save_for_review",
            "reason": "The candidate has extensive experience.",
            "evidence_used": [
                "candidate has five years of experience"
            ],
            "concerns": [],
            "next_step": "Review the vacancy.",
        }

        with self.assertRaises(ValueError):
            _validate_decision(result, self.evidence)

    def test_empty_evidence_is_rejected(self):
        result = {
            "decision": "save_for_review",
            "reason": "The vacancy looks relevant.",
            "evidence_used": [],
            "concerns": [],
            "next_step": "Review the vacancy.",
        }

        with self.assertRaises(ValueError):
            _validate_decision(result, self.evidence)


if __name__ == "__main__":
    unittest.main(verbosity=2)
