-- HireTrail memory schema (generated from a real database).
-- Created automatically by initialize_db(), initialize_agent_memory()
-- and initialize_cv_memory(); no manual setup is needed.

CREATE TABLE agent_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                reason TEXT NOT NULL,
                evidence_used_json TEXT NOT NULL,
                concerns_json TEXT NOT NULL,
                next_step TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (profile_id, run_id, job_id)
            );

CREATE TABLE agent_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                feedback_type TEXT NOT NULL,
                feedback_text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

CREATE TABLE agent_preferences (
                profile_id TEXT PRIMARY KEY,
                target_roles_json TEXT NOT NULL,
                work_modes_json TEXT NOT NULL,
                minimum_match_score INTEGER NOT NULL,
                cv_version TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

CREATE TABLE application_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                application_id INTEGER NOT NULL,
                field_name TEXT NOT NULL,
                old_value TEXT,
                new_value TEXT,
                change_reason TEXT,
                source_ref TEXT,
                changed_at TEXT NOT NULL,
                FOREIGN KEY (application_id)
                    REFERENCES applications(id)
            );

CREATE TABLE applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL DEFAULT 'default',
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Applied',
                applied_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

CREATE TABLE cv_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                cv_version TEXT NOT NULL,
                skills_json TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(profile_id, cv_version)
            );

CREATE TABLE evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                evidence_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_url TEXT,
                claim TEXT NOT NULL,
                retrieved_at TEXT NOT NULL,
                content_hash TEXT
            );

CREATE TABLE execution_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                input_summary TEXT,
                output_summary TEXT,
                error_message TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                idempotency_key TEXT UNIQUE
            );

CREATE TABLE external_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                external_job_id TEXT NOT NULL,
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                location TEXT,
                remote INTEGER,
                work_mode TEXT,
                required_skills_json TEXT NOT NULL,
                description TEXT,
                deadline TEXT,
                retrieved_at TEXT NOT NULL,
                UNIQUE (profile_id, external_job_id)
            );

CREATE TABLE application_kits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                gap_analysis_json TEXT NOT NULL,
                tailored_bullets_json TEXT NOT NULL,
                cover_letter TEXT NOT NULL,
                interview_prep_json TEXT NOT NULL,
                critic_score REAL NOT NULL,
                critic_verdict TEXT NOT NULL
                    CHECK (critic_verdict IN ('passed', 'flagged')),
                revision_count INTEGER NOT NULL DEFAULT 0,
                critic_notes_json TEXT NOT NULL,
                exported_path TEXT,
                recruiter_dm TEXT NOT NULL DEFAULT '',
                cold_email TEXT NOT NULL DEFAULT '',
                application_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                UNIQUE(profile_id, run_id, job_id)
            );

CREATE TABLE pending_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                resolution_note TEXT
            );

CREATE TABLE preference_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                old_values_json TEXT,
                new_values_json TEXT NOT NULL,
                change_reason TEXT NOT NULL,
                changed_at TEXT NOT NULL
            );

CREATE TABLE review_cycles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                cycle_number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                summary TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                UNIQUE (profile_id, cycle_number)
            );

CREATE INDEX idx_evidence_profile
            ON evidence(profile_id, retrieved_at)
        ;

CREATE INDEX idx_external_jobs_profile
            ON external_jobs(profile_id, retrieved_at)
        ;

CREATE INDEX idx_history_application
            ON application_history(application_id, changed_at)
        ;

CREATE INDEX idx_logs_run
            ON execution_logs(run_id, started_at)
        ;

CREATE UNIQUE INDEX ux_open_action
                ON pending_actions (profile_id, job_id, action_type)
                WHERE status IN ('pending', 'approved')
            ;

CREATE TABLE episodic_embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                source_type TEXT NOT NULL
                    CHECK (source_type IN
                        ('feedback', 'decision', 'job_outcome')),
                source_id TEXT NOT NULL,
                job_id TEXT,
                memory_text TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                embedding_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (profile_id, source_type, source_id)
            );

CREATE INDEX idx_episodic_embeddings_profile_source
                ON episodic_embeddings(profile_id, source_type)
            ;

CREATE TABLE cycle_telemetry (
                profile_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                total_vacancies INTEGER NOT NULL,
                kits_generated INTEGER NOT NULL,
                avg_critic_score REAL NOT NULL,
                reflection_revisions INTEGER NOT NULL,
                semantic_recalls_triggered INTEGER NOT NULL,
                estimated_tokens INTEGER NOT NULL,
                latency_ms REAL NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (profile_id, run_id)
            );
