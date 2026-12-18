"""Standard-library MCP-compatible JSON-RPC server for HireTrail."""

import json
import sys
import uuid
from dataclasses import asdict

from hiretrail.agents.gap_analyzer_agent import run_gap_analyzer_agent
from hiretrail.memory.agent_memory import (
    get_application_kits,
    get_pending_actions,
    get_preferences,
    get_review_cycles,
    initialize_agent_memory,
    initialize_preferences,
)
from hiretrail.memory.cv_memory import (
    get_cv_versions,
    initialize_cv_memory,
    save_cv_version,
)
from hiretrail.memory.database import get_external_jobs, initialize_db
from hiretrail.memory.semantic_memory import recall_similar_episodes
from hiretrail.tools.external_job_tool import retrieve_and_save_external_jobs
from hiretrail.tools.matching import analyze_vacancies
from hiretrail.tools.reader import read_candidate_profile, read_vacancies


_SERVER_INFO = {"name": "hiretrail", "version": "2.0.0"}
_PROTOCOL_VERSION = "2024-11-05"


class HireTrailMCPServer:
    """Expose profile-scoped HireTrail functions as MCP tools/resources."""

    def __init__(self, profile_id=None):
        profile = read_candidate_profile()
        self.profile_id = profile_id or profile["profile_id"]
        initialize_db()
        initialize_agent_memory()
        initialize_cv_memory()

    def _profile_context(self, profile_id):
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise ValueError("profile_id must be non-empty text.")
        profile_id = profile_id.strip()
        profile = dict(read_candidate_profile())
        profile["profile_id"] = profile_id
        initialize_preferences(profile)
        preferences = get_preferences(profile_id)
        versions = get_cv_versions(profile_id)

        if not any(
            item.get("cv_version") == preferences["cv_version"]
            for item in versions
        ):
            if versions:
                raise ValueError(
                    "The profile's active CV version is not registered."
                )
            save_cv_version(
                profile_id,
                profile["cv_version"],
                profile["skills"],
                summary=str(profile.get("summary", "")),
                raw_text=str(profile.get("raw_text", "")),
                projects=profile.get("projects", []),
            )
            versions = get_cv_versions(profile_id)

        cv_record = next(
            (
                item for item in versions
                if item["cv_version"] == preferences["cv_version"]
            ),
            None,
        )
        if cv_record is None:
            raise ValueError(
                "The profile's active CV version is not registered."
            )
        profile["target_roles"] = list(preferences["target_roles"])
        profile["cv_version"] = preferences["cv_version"]
        profile["preferences"] = {
            **profile.get("preferences", {}),
            "work_modes": list(preferences["work_modes"]),
            "minimum_match_score": preferences["minimum_match_score"],
        }
        return profile, preferences, cv_record

    @staticmethod
    def _validate_limit(limit):
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= 50
        ):
            raise ValueError("limit must be an integer from 1 to 50.")
        return limit

    def search_and_score_vacancies(
        self,
        profile_id,
        include_external=False,
        limit=10,
    ):
        """Return local (and optionally fetched external) scored vacancies."""
        limit = self._validate_limit(limit)
        if not isinstance(include_external, bool):
            raise ValueError("include_external must be a boolean.")
        profile, preferences, cv_record = self._profile_context(profile_id)
        vacancies = list(read_vacancies())
        if include_external:
            result = retrieve_and_save_external_jobs(profile_id, limit=limit)
            if not result.get("success"):
                raise RuntimeError(
                    "External job retrieval failed: "
                    + str(result.get("error", "unknown error"))
                )
            for item in get_external_jobs(profile_id, limit=limit):
                vacancies.append({
                    "job_id": item["job_id"],
                    "company": item["company"],
                    "role": item["role"],
                    "required_skills": item["required_skills"],
                    "source": item["source"],
                    "source_url": item["source_url"],
                    "location": item.get("location"),
                    "remote": item.get("remote"),
                    "description": item.get("description", ""),
                    "deadline": item.get("deadline"),
                })

        unique = []
        seen = set()
        for vacancy in vacancies:
            job_id = str(vacancy.get("job_id", "")).strip()
            if job_id and job_id not in seen:
                seen.add(job_id)
                unique.append(vacancy)
        analyzed = analyze_vacancies(
            profile,
            unique,
            cv_skills=cv_record["skills"],
            cv_version=preferences["cv_version"],
        )
        return analyzed[:limit]

    def analyze_cv_project_fit(
        self,
        profile_id,
        job_id,
        role,
        company,
        required_skills,
        description,
    ):
        """Compare a supplied vacancy with the active version of the CV."""
        if not isinstance(required_skills, list) or not all(
            isinstance(item, str) and item.strip()
            for item in required_skills
        ):
            raise ValueError("required_skills must be a list of strings.")
        for value, name in (
            (job_id, "job_id"),
            (role, "role"),
            (company, "company"),
            (description, "description"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be non-empty text.")

        _, _, cv_record = self._profile_context(profile_id)
        report = run_gap_analyzer_agent(
            run_id=f"mcp-{uuid.uuid4()}",
            profile_id=profile_id,
            vacancy={
                "job_id": job_id,
                "role": role,
                "company": company,
                "required_skills": required_skills,
                "description": description,
            },
            cv_record=cv_record,
            offline_mode=True,
        )
        return asdict(report)

    def recall_episodic_memory(self, profile_id, query_text, top_k=3):
        return recall_similar_episodes(
            profile_id=profile_id,
            query_text=query_text,
            top_k=top_k,
        )

    def get_pending_hitl_actions(self, profile_id):
        return {
            "pending": get_pending_actions(profile_id, status="pending"),
            "approved": get_pending_actions(profile_id, status="approved"),
        }

    def list_tools(self):
        return [
            {
                "name": "search_and_score_vacancies",
                "description": (
                    "Search local vacancies and optionally fetch external "
                    "jobs, then score them against the active CV."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "profile_id": {"type": "string"},
                        "include_external": {"type": "boolean", "default": False},
                        "limit": {"type": "integer", "default": 10},
                    },
                    "required": ["profile_id"],
                },
            },
            {
                "name": "analyze_cv_project_fit",
                "description": (
                    "Analyze vacancy requirements against verified CV "
                    "skills and projects."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "profile_id": {"type": "string"},
                        "job_id": {"type": "string"},
                        "role": {"type": "string"},
                        "company": {"type": "string"},
                        "required_skills": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "description": {"type": "string"},
                    },
                    "required": [
                        "profile_id", "job_id", "role", "company",
                        "required_skills", "description",
                    ],
                },
            },
            {
                "name": "recall_episodic_memory",
                "description": (
                    "Recall semantically similar feedback and decisions "
                    "belonging to this profile."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "profile_id": {"type": "string"},
                        "query_text": {"type": "string"},
                        "top_k": {"type": "integer", "default": 3},
                    },
                    "required": ["profile_id", "query_text"],
                },
            },
            {
                "name": "get_pending_hitl_actions",
                "description": (
                    "List pending and approved human-in-the-loop actions."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {"profile_id": {"type": "string"}},
                    "required": ["profile_id"],
                },
            },
        ]

    def call_tool(self, name, arguments=None):
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object.")
        tools = {
            "search_and_score_vacancies": self.search_and_score_vacancies,
            "analyze_cv_project_fit": self.analyze_cv_project_fit,
            "recall_episodic_memory": self.recall_episodic_memory,
            "get_pending_hitl_actions": self.get_pending_hitl_actions,
        }
        if name not in tools:
            raise KeyError(f"Unknown tool: {name}")
        return tools[name](**arguments)

    def list_resources(self):
        profile_id = self.profile_id
        return [
            {
                "uri": f"hiretrail://profile/{profile_id}/state",
                "name": f"HireTrail profile state ({profile_id})",
                "description": (
                    "Preferences, active CV version, and recent review cycle."
                ),
                "mimeType": "application/json",
            },
            {
                "uri": f"hiretrail://profile/{profile_id}/kits",
                "name": f"HireTrail application kits ({profile_id})",
                "description": (
                    "Generated application kits with critic scores and "
                    "export status."
                ),
                "mimeType": "application/json",
            },
        ]

    def read_resource(self, uri):
        if not isinstance(uri, str) or not uri.startswith(
            "hiretrail://profile/"
        ):
            raise ValueError("Unsupported HireTrail resource URI.")
        parts = uri[len("hiretrail://profile/"):].split("/")
        if len(parts) != 2 or not all(parts):
            raise ValueError("Resource URI must identify a profile and view.")
        profile_id, resource_name = parts
        if resource_name == "state":
            _, preferences, cv_record = self._profile_context(profile_id)
            cycles = get_review_cycles(profile_id)
            latest = cycles[-1] if cycles else None
            return {
                "profile_id": profile_id,
                "preferences": preferences,
                "active_cv_version": cv_record["cv_version"],
                "recent_cycle_summary": (
                    {
                        "cycle_number": latest["cycle_number"],
                        "status": latest["status"],
                        "summary": latest["summary"],
                        "finished_at": latest["finished_at"],
                    }
                    if latest else None
                ),
            }
        if resource_name == "kits":
            return get_application_kits(profile_id)
        raise ValueError("Unknown HireTrail profile resource.")

    def handle_message(self, message):
        """Handle one parsed JSON-RPC request; return None for notifications."""
        request_id = message.get("id") if isinstance(message, dict) else None
        if not isinstance(message, dict):
            return self._error(request_id, -32600, "Request must be an object.")
        if message.get("jsonrpc") != "2.0" or not isinstance(
            message.get("method"), str
        ):
            return self._error(request_id, -32600, "Invalid JSON-RPC request.")
        method = message["method"]
        if "id" not in message:
            return None
        params = message.get("params", {})
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "params must be an object.")

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": _PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {},
                        "resources": {},
                    },
                    "serverInfo": _SERVER_INFO,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str):
                    return self._error(
                        request_id, -32602, "tools/call requires a name."
                    )
                try:
                    value = self.call_tool(name, params.get("arguments", {}))
                    result = {
                        "content": [{
                            "type": "text",
                            "text": json.dumps(value, ensure_ascii=False),
                        }],
                        "isError": False,
                    }
                except Exception as error:
                    result = {
                        "content": [{
                            "type": "text",
                            "text": f"{type(error).__name__}: {error}",
                        }],
                        "isError": True,
                    }
            elif method == "resources/list":
                result = {"resources": self.list_resources()}
            elif method == "resources/read":
                uri = params.get("uri")
                value = self.read_resource(uri)
                result = {
                    "contents": [{
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(value, ensure_ascii=False),
                    }]
                }
            elif method == "notifications/initialized":
                return None
            else:
                return self._error(
                    request_id, -32601, f"Method not found: {method}"
                )
        except ValueError as error:
            return self._error(request_id, -32602, str(error))
        except Exception as error:
            return self._error(
                request_id,
                -32603,
                f"{type(error).__name__}: {error}",
            )

        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id, code, message):
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": message},
        }

    def serve_stdio(self, input_stream=None, output_stream=None):
        """Serve newline-delimited MCP JSON-RPC messages over stdio."""
        input_stream = input_stream or sys.stdin
        output_stream = output_stream or sys.stdout
        for line in input_stream:
            try:
                message = json.loads(line)
                response = self.handle_message(message)
            except json.JSONDecodeError as error:
                response = self._error(
                    None,
                    -32700,
                    f"Parse error at character {error.pos}.",
                )
            if response is not None:
                output_stream.write(json.dumps(response, ensure_ascii=False))
                output_stream.write("\n")
                output_stream.flush()


def serve_stdio(profile_id=None):
    """Launch a HireTrail MCP server instance on standard input/output."""
    HireTrailMCPServer(profile_id=profile_id).serve_stdio()
