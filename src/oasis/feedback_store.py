from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_GENERATION_REPAIR_ATTEMPTS = 2

from oasis.stories import project_root

FEEDBACK_SCHEMA_VERSION = 2


def _database_path() -> Path:
    configured = os.environ.get("OASIS_FEEDBACK_DB")
    if configured:
        return Path(configured).expanduser().resolve()
    return project_root() / "data" / "feedback" / "feedback.sqlite3"


def _framework_key(framework_path: str) -> str:
    normalized = os.path.normcase(str(Path(framework_path).expanduser().resolve())).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    database = _database_path()
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
    if schema_version > FEEDBACK_SCHEMA_VERSION:
        connection.close()
        raise sqlite3.DatabaseError(
            f"Feedback database schema {schema_version} is newer than supported "
            f"version {FEEDBACK_SCHEMA_VERSION}."
        )
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS feedback_cases (
            case_id TEXT PRIMARY KEY,
            story_id TEXT NOT NULL,
            framework_key TEXT NOT NULL,
            framework_fingerprint TEXT,
            story_embedding BLOB,
            embedding_model_id TEXT,
            embedding_model_revision TEXT,
            candidate_engine TEXT NOT NULL,
            model_name TEXT,
            status TEXT NOT NULL,
            quality_status TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS feedback_artifacts (
            artifact_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL REFERENCES feedback_cases(case_id),
            proposal_id TEXT NOT NULL,
            file_id TEXT NOT NULL UNIQUE,
            path TEXT NOT NULL,
            candidate_sha256 TEXT NOT NULL,
            evidence_paths_json TEXT NOT NULL,
            criteria_covered_json TEXT NOT NULL,
            approved_content TEXT,
            decision TEXT NOT NULL DEFAULT 'pending',
            approved_sha256 TEXT,
            reviewed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS feedback_artifacts_review_lookup
            ON feedback_artifacts(proposal_id, file_id);
        CREATE TABLE IF NOT EXISTS feedback_runs (
            run_id TEXT PRIMARY KEY,
            case_id TEXT REFERENCES feedback_cases(case_id),
            artifact_id TEXT REFERENCES feedback_artifacts(artifact_id),
            framework_key TEXT NOT NULL,
            feature_path TEXT,
            feature_sha256 TEXT,
            outcome TEXT NOT NULL,
            attribution TEXT NOT NULL,
            exit_code INTEGER,
            timed_out INTEGER NOT NULL,
            duration_seconds REAL NOT NULL,
            report_path TEXT,
            occurred_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS feedback_events (
            event_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL REFERENCES feedback_cases(case_id),
            artifact_id TEXT REFERENCES feedback_artifacts(artifact_id),
            event_type TEXT NOT NULL,
            provenance TEXT NOT NULL,
            label_strength TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            occurred_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS feedback_events_case_time
            ON feedback_events(case_id, occurred_at);
        """
    )
    if schema_version == 1:
        with connection:
            connection.execute(
                "ALTER TABLE feedback_cases ADD COLUMN story_embedding BLOB"
            )
            connection.execute(
                "ALTER TABLE feedback_cases ADD COLUMN embedding_model_id TEXT"
            )
            connection.execute(
                "ALTER TABLE feedback_cases ADD COLUMN embedding_model_revision TEXT"
            )
            connection.execute(
                "ALTER TABLE feedback_artifacts ADD COLUMN approved_content TEXT"
            )
    if schema_version < FEEDBACK_SCHEMA_VERSION:
        connection.execute(f"PRAGMA user_version = {FEEDBACK_SCHEMA_VERSION}")
    return connection


def _add_event(
    connection: sqlite3.Connection,
    *,
    case_id: str,
    event_type: str,
    provenance: str,
    label_strength: str,
    payload: dict[str, Any],
    artifact_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO feedback_events
        (event_id, case_id, artifact_id, event_type, provenance, label_strength,
         payload_json, occurred_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            uuid.uuid4().hex,
            case_id,
            artifact_id,
            event_type,
            provenance,
            label_strength,
            json.dumps(payload, sort_keys=True),
            _now(),
        ),
    )


def start_case(
    *,
    case_id: str,
    story_id: str,
    framework_path: str,
    framework_fingerprint: str | None,
    candidate_engine: str,
    model_name: str | None,
) -> None:
    now = _now()
    connection = _connect()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO feedback_cases
                (case_id, story_id, framework_key, framework_fingerprint, candidate_engine,
                 model_name, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'generating', ?, ?)
                """,
                (
                    case_id,
                    story_id.strip().upper(),
                    _framework_key(framework_path),
                    framework_fingerprint,
                    candidate_engine,
                    model_name,
                    now,
                    now,
                ),
            )
            _add_event(
                connection,
                case_id=case_id,
                event_type="generation_started",
                provenance="oasis_workflow",
                label_strength="none",
                payload={"candidateEngine": candidate_engine, "model": model_name},
            )
    finally:
        connection.close()


def record_candidate_evaluation(
    *,
    case_id: str,
    quality_status: str,
    quality_report: dict[str, Any],
) -> None:
    now = _now()
    check_ids = [
        check.get("id")
        for check in quality_report.get("checks", [])
        if isinstance(check, dict) and isinstance(check.get("id"), str)
    ]
    criteria = quality_report.get("acceptanceCriteria", {})
    payload = {
        "qualityStatus": quality_status,
        "checkIds": sorted(check_ids),
        "acceptanceCriteria": {
            "total": criteria.get("total", 0) if isinstance(criteria, dict) else 0,
            "covered": criteria.get("covered", 0) if isinstance(criteria, dict) else 0,
        },
    }
    connection = _connect()
    try:
        with connection:
            row = connection.execute(
                "SELECT case_id FROM feedback_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown feedback case: {case_id}")
            connection.execute(
                """
                UPDATE feedback_cases
                SET quality_status = ?, status = ?, updated_at = ?
                WHERE case_id = ?
                """,
                (
                    quality_status,
                    "evaluated" if quality_status in {"passed", "not_applicable"} else "quality_failed",
                    now,
                    case_id,
                ),
            )
            _add_event(
                connection,
                case_id=case_id,
                event_type="candidate_evaluated",
                provenance="deterministic_quality_gate",
                label_strength="objective_check",
                payload=payload,
            )
    finally:
        connection.close()


def record_case_story(*, case_id: str, story: dict[str, Any]) -> dict[str, Any]:
    criteria = story.get("acceptanceCriteria", [])
    if not isinstance(criteria, list):
        criteria = []
    story_text = "\n".join(
        [
            str(story.get("id", "")),
            str(story.get("title", "")),
            str(story.get("description", "")),
            *(
                str(item)
                for item in criteria
                if isinstance(item, str) and item.strip()
            ),
        ]
    ).strip()
    if not story_text:
        return {"status": "not_available", "warning": "The Jira story had no text to embed."}

    from oasis.embeddings import EmbeddingUnavailableError, embed_documents
    from oasis.security import redact_sensitive_text

    redacted_text, redactions = redact_sensitive_text(story_text[:12_000])
    try:
        vectors, metadata = embed_documents([redacted_text])
    except EmbeddingUnavailableError as error:
        connection = _connect()
        try:
            with connection:
                connection.execute(
                    """
                    UPDATE feedback_cases
                    SET story_embedding = NULL, embedding_model_id = NULL,
                        embedding_model_revision = NULL, updated_at = ?
                    WHERE case_id = ?
                    """,
                    (_now(), case_id),
                )
        finally:
            connection.close()
        return {"status": "unavailable", "warning": str(error)}

    connection = _connect()
    try:
        with connection:
            cursor = connection.execute(
                """
                UPDATE feedback_cases
                SET story_embedding = ?, embedding_model_id = ?,
                    embedding_model_revision = ?, updated_at = ?
                WHERE case_id = ?
                """,
                (
                    vectors[0],
                    metadata.model_id,
                    metadata.revision or "unresolved",
                    _now(),
                    case_id,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Unknown feedback case: {case_id}")
            _add_event(
                connection,
                case_id=case_id,
                event_type="story_embedded",
                provenance="local_embedding_model",
                label_strength="none",
                payload={
                    "modelId": metadata.model_id,
                    "modelRevision": metadata.revision,
                    "redactedSensitiveValues": len(redactions),
                },
            )
    finally:
        connection.close()
    return {
        "status": "ready",
        "modelId": metadata.model_id,
        "modelRevision": metadata.revision,
        "redactedSensitiveValues": len(redactions),
    }


def record_case_failure(*, case_id: str, failure_code: str) -> None:
    now = _now()
    connection = _connect()
    try:
        with connection:
            row = connection.execute(
                "SELECT case_id FROM feedback_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown feedback case: {case_id}")
            connection.execute(
                "UPDATE feedback_cases SET status = ?, updated_at = ? WHERE case_id = ?",
                ("failed", now, case_id),
            )
            _add_event(
                connection,
                case_id=case_id,
                event_type="generation_failed",
                provenance="oasis_workflow",
                label_strength="unclassified",
                payload={"failureCode": failure_code},
            )
    finally:
        connection.close()


def record_repair_attempt(*, case_id: str) -> int:
    connection = _connect()
    try:
        with connection:
            row = connection.execute(
                "SELECT case_id FROM feedback_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown feedback case: {case_id}")
            attempt_count = connection.execute(
                """
                SELECT COUNT(*) FROM feedback_events
                WHERE case_id = ? AND event_type = 'repair_attempt_started'
                """,
                (case_id,),
            ).fetchone()[0]
            if attempt_count >= MAX_GENERATION_REPAIR_ATTEMPTS:
                raise ValueError(
                    "The maximum of two generation repair attempts has been reached."
                )
            attempt_number = attempt_count + 1
            connection.execute(
                "UPDATE feedback_cases SET status = ?, updated_at = ? WHERE case_id = ?",
                ("repairing", _now(), case_id),
            )
            _add_event(
                connection,
                case_id=case_id,
                event_type="repair_attempt_started",
                provenance="oasis_workflow",
                label_strength="none",
                payload={
                    "attemptNumber": attempt_number,
                    "attemptLimit": MAX_GENERATION_REPAIR_ATTEMPTS,
                },
            )
            return attempt_number
    finally:
        connection.close()


def record_staged_artifacts(
    *,
    case_id: str,
    proposal_id: str | None,
    candidates: list[dict[str, Any]],
    staged: list[dict[str, Any]],
) -> None:
    if not proposal_id and staged:
        raise ValueError("A proposal ID is required to persist staged artifact feedback.")
    candidate_by_path = {
        str(item.get("path", "")): item
        for item in candidates
    }
    now = _now()
    connection = _connect()
    try:
        with connection:
            for item in staged:
                candidate = candidate_by_path.get(str(item["path"]), {})
                content = item.get("content")
                if not isinstance(content, str):
                    raise ValueError("Staged artifact content was missing from the feedback record.")
                artifact_id = uuid.uuid4().hex
                content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
                connection.execute(
                    """
                    INSERT INTO feedback_artifacts
                    (artifact_id, case_id, proposal_id, file_id, path, candidate_sha256,
                     evidence_paths_json, criteria_covered_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        artifact_id,
                        case_id,
                        proposal_id,
                        item["fileId"],
                        item["path"],
                        content_hash,
                        json.dumps(candidate.get("evidencePaths", []), sort_keys=True),
                        json.dumps(candidate.get("criteriaCovered", []), sort_keys=True),
                    ),
                )
                _add_event(
                    connection,
                    case_id=case_id,
                    artifact_id=artifact_id,
                    event_type="artifact_staged",
                    provenance="oasis_generation_review",
                    label_strength="none",
                    payload={
                        "path": item["path"],
                        "candidateSha256": content_hash,
                        "evidencePaths": candidate.get("evidencePaths", []),
                        "criteriaCovered": candidate.get("criteriaCovered", []),
                    },
                )
            connection.execute(
                "UPDATE feedback_cases SET status = ?, updated_at = ? WHERE case_id = ?",
                ("awaiting_review" if staged else "complete", now, case_id),
            )
    finally:
        connection.close()


def record_artifact_review(
    *,
    proposal_id: str,
    file_id: str,
    decision: str,
    approved_content: str | None = None,
) -> dict[str, Any]:
    if decision not in {"approved", "skipped"}:
        raise ValueError(f"Unsupported artifact decision: {decision}")
    now = _now()
    connection = _connect()
    try:
        with connection:
            artifact = connection.execute(
                """
                SELECT artifact_id, case_id, path, candidate_sha256
                FROM feedback_artifacts
                WHERE proposal_id = ? AND file_id = ? AND decision = 'pending'
                """,
                (proposal_id, file_id),
            ).fetchone()
            if artifact is None:
                raise ValueError("No pending feedback record exists for this reviewed file.")
            approved_hash = artifact["candidate_sha256"] if decision == "approved" else None
            stored_content = None
            if decision == "approved" and approved_content is not None:
                content_hash = hashlib.sha256(
                    approved_content.encode("utf-8")
                ).hexdigest()
                if content_hash != artifact["candidate_sha256"]:
                    raise ValueError(
                        "Approved artifact content did not match its staged SHA-256."
                    )
                stored_content = approved_content
            connection.execute(
                """
                UPDATE feedback_artifacts
                SET decision = ?, approved_sha256 = ?, approved_content = ?, reviewed_at = ?
                WHERE artifact_id = ?
                """,
                (decision, approved_hash, stored_content, now, artifact["artifact_id"]),
            )
            _add_event(
                connection,
                case_id=artifact["case_id"],
                artifact_id=artifact["artifact_id"],
                event_type=f"artifact_{decision}",
                provenance="qa_reviewer",
                label_strength="weak_positive" if decision == "approved" else "weak_negative",
                payload={
                    "path": artifact["path"],
                    "candidateSha256": artifact["candidate_sha256"],
                },
            )
            pending = connection.execute(
                """
                SELECT COUNT(*) AS count
                FROM feedback_artifacts
                WHERE case_id = ? AND decision = 'pending'
                """,
                (artifact["case_id"],),
            ).fetchone()["count"]
            if pending == 0:
                connection.execute(
                    "UPDATE feedback_cases SET status = ?, updated_at = ? WHERE case_id = ?",
                    ("reviewed", now, artifact["case_id"]),
                )
            return {
                "caseId": artifact["case_id"],
                "artifactId": artifact["artifact_id"],
                "decision": decision,
            }
    finally:
        connection.close()


def record_run_outcome(
    *,
    framework_path: str,
    report: dict[str, Any],
) -> dict[str, Any]:
    framework_key = _framework_key(framework_path)
    feature_path = report.get("featurePath")
    feature_hash = report.get("featureSha256")
    connection = _connect()
    try:
        with connection:
            match = None
            if isinstance(feature_path, str) and isinstance(feature_hash, str):
                match = connection.execute(
                    """
                    SELECT artifact_id, case_id
                    FROM feedback_artifacts
                    JOIN feedback_cases USING (case_id)
                    WHERE feedback_cases.framework_key = ?
                        AND feedback_artifacts.path = ?
                        AND feedback_artifacts.approved_sha256 = ?
                        AND feedback_artifacts.decision = 'approved'
                    ORDER BY feedback_artifacts.reviewed_at DESC
                    LIMIT 1
                    """,
                    (framework_key, feature_path, feature_hash),
                ).fetchone()
            outcome = (
                "passed"
                if report.get("passed") is True
                else "timed_out"
                if report.get("timedOut") is True
                else "failed"
            )
            attribution = (
                "exact_approved_artifact"
                if match is not None
                else "unattributed"
            )
            run_id = uuid.uuid4().hex
            connection.execute(
                """
                INSERT INTO feedback_runs
                (run_id, case_id, artifact_id, framework_key, feature_path, feature_sha256,
                 outcome, attribution, exit_code, timed_out, duration_seconds, report_path,
                 occurred_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    match["case_id"] if match else None,
                    match["artifact_id"] if match else None,
                    framework_key,
                    feature_path if isinstance(feature_path, str) else None,
                    feature_hash if isinstance(feature_hash, str) else None,
                    outcome,
                    attribution,
                    report.get("exitCode") if isinstance(report.get("exitCode"), int) else None,
                    int(report.get("timedOut") is True),
                    float(report.get("durationSeconds") or 0),
                    report.get("reportPath") if isinstance(report.get("reportPath"), str) else None,
                    _now(),
                ),
            )
            if match:
                _add_event(
                    connection,
                    case_id=match["case_id"],
                    artifact_id=match["artifact_id"],
                    event_type=f"execution_{outcome}",
                    provenance="oasis_run_report",
                    label_strength="verified_positive" if outcome == "passed" else "observed_unclassified",
                    payload={
                        "featurePath": feature_path,
                        "featureSha256": feature_hash,
                        "runId": run_id,
                    },
                )
            return {
                "runId": run_id,
                "outcome": outcome,
                "attribution": attribution,
                "caseId": match["case_id"] if match else None,
                "labelStrength": (
                    "verified_positive" if outcome == "passed" and match else "unclassified"
                ),
            }
    finally:
        connection.close()


def search_verified_experiences(
    *,
    framework_path: str,
    framework_fingerprint: str | None,
    story_text: str,
    limit: int = 2,
) -> list[dict[str, Any]]:
    if not framework_fingerprint or not story_text.strip():
        return []

    from oasis.embeddings import embed_query
    from oasis.security import redact_sensitive_text

    query_text, _ = redact_sensitive_text(story_text[:12_000])
    query_vector, metadata = embed_query(query_text)

    connection = _connect()
    try:
        import sqlite_vec

        connection.enable_load_extension(True)
        try:
            sqlite_vec.load(connection)
        finally:
            connection.enable_load_extension(False)
        rows = connection.execute(
            """
            SELECT cases.story_id, cases.framework_fingerprint,
                artifacts.path, artifacts.approved_content,
                vec_distance_cosine(cases.story_embedding, ?) AS distance
            FROM feedback_cases AS cases
            JOIN feedback_artifacts AS artifacts ON artifacts.case_id = cases.case_id
            WHERE cases.framework_key = ?
                AND cases.framework_fingerprint = ?
                AND cases.embedding_model_id = ?
                AND cases.embedding_model_revision = ?
                AND cases.story_embedding IS NOT NULL
                AND artifacts.decision = 'approved'
                AND artifacts.approved_content IS NOT NULL
                AND artifacts.approved_sha256 = artifacts.candidate_sha256
                AND EXISTS (
                    SELECT 1 FROM feedback_runs AS runs
                    WHERE runs.artifact_id = artifacts.artifact_id
                        AND runs.outcome = 'passed'
                        AND runs.attribution = 'exact_approved_artifact'
                        AND runs.feature_path = artifacts.path
                        AND runs.feature_sha256 = artifacts.approved_sha256
                )
            ORDER BY distance, artifacts.reviewed_at DESC
            LIMIT ?
            """,
            (
                query_vector,
                _framework_key(framework_path),
                framework_fingerprint,
                metadata.model_id,
                metadata.revision or "unresolved",
                max(1, min(limit, 3)),
            ),
        ).fetchall()
    finally:
        connection.close()

    return [
        {
            "storyId": row["story_id"],
            "path": row["path"],
            "content": row["approved_content"],
            "cosineDistance": float(row["distance"]),
            "similarity": 1.0 - float(row["distance"]),
        }
        for row in rows
    ]


def feedback_summary(framework_path: str | None = None) -> dict[str, Any]:
    connection = _connect()
    try:
        filter_clause = ""
        parameters: tuple[Any, ...] = ()
        if framework_path:
            filter_clause = "WHERE framework_key = ?"
            parameters = (_framework_key(framework_path),)
        cases = connection.execute(
            f"""
            SELECT COUNT(*) AS total,
                SUM(CASE WHEN quality_status = 'passed' THEN 1 ELSE 0 END) AS quality_passed,
                SUM(CASE WHEN quality_status = 'failed' THEN 1 ELSE 0 END) AS quality_failed,
                SUM(CASE WHEN candidate_engine = 'learned' THEN 1 ELSE 0 END) AS learned_candidates
            FROM feedback_cases {filter_clause}
            """,
            parameters,
        ).fetchone()
        artifacts = connection.execute(
            f"""
            SELECT COUNT(*) AS total,
                SUM(CASE WHEN decision = 'approved' THEN 1 ELSE 0 END) AS approved,
                SUM(CASE WHEN decision = 'skipped' THEN 1 ELSE 0 END) AS skipped,
                SUM(CASE WHEN decision = 'pending' THEN 1 ELSE 0 END) AS pending
            FROM feedback_artifacts
            JOIN feedback_cases USING (case_id) {filter_clause}
            """,
            parameters,
        ).fetchone()
        runs = connection.execute(
            f"""
            SELECT COUNT(*) AS total,
                SUM(CASE WHEN outcome = 'passed' THEN 1 ELSE 0 END) AS passed,
                SUM(CASE WHEN outcome IN ('failed', 'timed_out') THEN 1 ELSE 0 END) AS failed,
                SUM(CASE WHEN attribution = 'exact_approved_artifact' THEN 1 ELSE 0 END) AS linked
            FROM feedback_runs {filter_clause}
            """,
            parameters,
        ).fetchone()
        verified = connection.execute(
            f"""
            SELECT COUNT(DISTINCT feedback_runs.artifact_id) AS count
            FROM feedback_runs
            JOIN feedback_cases USING (case_id)
            WHERE feedback_runs.outcome = 'passed'
                AND feedback_runs.attribution = 'exact_approved_artifact'
                {"AND feedback_cases.framework_key = ?" if framework_path else ""}
            """,
            parameters,
        ).fetchone()["count"]
        embedded_verified = connection.execute(
            f"""
            SELECT COUNT(DISTINCT feedback_runs.artifact_id) AS count
            FROM feedback_runs
            JOIN feedback_cases USING (case_id)
            JOIN feedback_artifacts USING (artifact_id)
            WHERE feedback_runs.outcome = 'passed'
                AND feedback_runs.attribution = 'exact_approved_artifact'
                AND feedback_artifacts.decision = 'approved'
                AND feedback_artifacts.approved_content IS NOT NULL
                AND feedback_cases.story_embedding IS NOT NULL
                AND feedback_cases.embedding_model_id IS NOT NULL
                AND feedback_cases.embedding_model_revision IS NOT NULL
                {"AND feedback_cases.framework_key = ?" if framework_path else ""}
            """,
            parameters,
        ).fetchone()["count"]
        return {
            "schemaVersion": FEEDBACK_SCHEMA_VERSION,
            "cases": {key: int(cases[key] or 0) for key in cases.keys()},
            "artifacts": {key: int(artifacts[key] or 0) for key in artifacts.keys()},
            "runs": {key: int(runs[key] or 0) for key in runs.keys()},
            "verifiedPositiveArtifacts": int(verified or 0),
            "embeddedVerifiedExamples": int(embedded_verified or 0),
            "mlRouting": {
                "status": "disabled",
                "reason": "No learned generator has passed held-out calibration.",
            },
        }
    finally:
        connection.close()
