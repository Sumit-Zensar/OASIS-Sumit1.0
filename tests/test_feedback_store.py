from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from oasis.feedback_store import (
    MAX_GENERATION_REPAIR_ATTEMPTS,
    feedback_summary,
    record_artifact_review,
    record_candidate_evaluation,
    record_case_failure,
    record_case_story,
    record_run_outcome,
    record_repair_attempt,
    record_staged_artifacts,
    search_verified_experiences,
    start_case,
)


class FeedbackStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name) / "framework"
        self.root.mkdir()
        self.database = Path(self.temporary_directory.name) / "feedback.sqlite3"
        self.environment = patch.dict(
            "os.environ",
            {"OASIS_FEEDBACK_DB": str(self.database)},
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.case_id = "case-one"
        start_case(
            case_id=self.case_id,
            story_id="zs0001",
            framework_path=str(self.root),
            framework_fingerprint="fingerprint-1",
            candidate_engine="llm",
            model_name="local-test",
        )
        record_candidate_evaluation(
            case_id=self.case_id,
            quality_status="passed",
            quality_report={
                "status": "passed",
                "checks": [{"id": "criteria-coverage", "passed": True}],
                "acceptanceCriteria": {"total": 1, "covered": 1},
            },
        )
        self.content = "Feature: Example\n  Scenario: Open\n"
        self.content_hash = hashlib.sha256(self.content.encode()).hexdigest()
        record_staged_artifacts(
            case_id=self.case_id,
            proposal_id="proposal-one",
            candidates=[{
                "path": "features/example.feature",
                "evidencePaths": ["features/existing.feature"],
                "criteriaCovered": ["AC1"],
            }],
            staged=[{
                "fileId": "file-one",
                "path": "features/example.feature",
                "content": self.content,
            }],
        )

    def test_exact_approved_artifact_run_becomes_verified_positive_label(self) -> None:
        from oasis.embeddings import EmbeddingMetadata, MODEL_ID

        vector = struct.pack("1024f", 1.0, *([0.0] * 1023))
        with patch(
            "oasis.embeddings.embed_documents",
            return_value=(
                [vector],
                EmbeddingMetadata(MODEL_ID, "local-test-revision", 1024),
            ),
        ):
            record_case_story(
                case_id=self.case_id,
                story={
                    "id": "ZS0001",
                    "title": "Open eForms",
                    "description": "Open eForms from My Applications.",
                    "acceptanceCriteria": ["The eForms page is visible."],
                },
            )
        decision = record_artifact_review(
            proposal_id="proposal-one",
            file_id="file-one",
            decision="approved",
            approved_content=self.content,
        )
        outcome = record_run_outcome(
            framework_path=str(self.root),
            report={
                "featurePath": "features/example.feature",
                "featureSha256": self.content_hash,
                "passed": True,
                "timedOut": False,
                "exitCode": 0,
                "durationSeconds": 1.25,
                "reportPath": "oasis-reports/run-1.json",
                "stdout": "not stored in the feedback database",
            },
        )
        summary = feedback_summary(str(self.root))

        self.assertEqual(self.case_id, decision["caseId"])
        self.assertEqual("exact_approved_artifact", outcome["attribution"])
        self.assertEqual("verified_positive", outcome["labelStrength"])
        self.assertEqual(1, summary["verifiedPositiveArtifacts"])
        self.assertEqual(1, summary["embeddedVerifiedExamples"])
        self.assertEqual(1, summary["runs"]["linked"])
        self.assertEqual("disabled", summary["mlRouting"]["status"])
        self.assertEqual(
            0,
            feedback_summary(str(Path(self.temporary_directory.name) / "other-framework"))[
                "verifiedPositiveArtifacts"
            ],
        )

        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(
                2,
                connection.execute("PRAGMA user_version").fetchone()[0],
            )
            stored = connection.execute(
                "SELECT payload_json FROM feedback_events"
            ).fetchall()
            approved_content = connection.execute(
                "SELECT approved_content FROM feedback_artifacts"
            ).fetchone()[0]
            stored_text = json.dumps(stored)
        self.assertEqual(self.content, approved_content)
        self.assertNotIn("not stored in the feedback database", stored_text)

    def test_only_exactly_verified_local_experiences_are_searchable(self) -> None:
        from oasis.embeddings import EmbeddingMetadata, MODEL_ID

        vector = struct.pack("1024f", 1.0, *([0.0] * 1023))
        metadata = EmbeddingMetadata(MODEL_ID, "local-test-revision", 1024)
        with patch(
            "oasis.embeddings.embed_documents",
            return_value=([vector], metadata),
        ):
            story_memory = record_case_story(
                case_id=self.case_id,
                story={
                    "id": "ZS0001",
                    "title": "Open eForms",
                    "description": "Open eForms from My Applications.",
                    "acceptanceCriteria": ["The eForms page is visible."],
                },
            )
        self.assertEqual("ready", story_memory["status"])
        with closing(sqlite3.connect(self.database)) as connection:
            story_embedding, story_events = connection.execute(
                """
                SELECT feedback_cases.story_embedding,
                    (SELECT GROUP_CONCAT(payload_json, ' ')
                     FROM feedback_events WHERE event_type = 'story_embedded')
                FROM feedback_cases WHERE case_id = ?
                """,
                (self.case_id,),
            ).fetchone()
        self.assertIsNotNone(story_embedding)
        self.assertNotIn("Open eForms", story_events)
        record_artifact_review(
            proposal_id="proposal-one",
            file_id="file-one",
            decision="approved",
            approved_content=self.content,
        )
        record_run_outcome(
            framework_path=str(self.root),
            report={
                "featurePath": "features/example.feature",
                "featureSha256": self.content_hash,
                "passed": True,
                "timedOut": False,
                "exitCode": 0,
                "durationSeconds": 1.0,
            },
        )

        with patch(
            "oasis.embeddings.embed_query",
            return_value=(vector, metadata),
        ):
            experiences = search_verified_experiences(
                framework_path=str(self.root),
                framework_fingerprint="fingerprint-1",
                story_text="Navigate to the eForms workspace.",
            )

        self.assertEqual(1, len(experiences))
        self.assertEqual(self.content, experiences[0]["content"])
        self.assertEqual("features/example.feature", experiences[0]["path"])
        self.assertAlmostEqual(1.0, experiences[0]["similarity"])
        with patch(
            "oasis.embeddings.embed_query",
            return_value=(vector, metadata),
        ):
            mismatched_framework = search_verified_experiences(
                framework_path=str(self.root),
                framework_fingerprint="different-fingerprint",
                story_text="Navigate to the eForms workspace.",
            )
        self.assertEqual([], mismatched_framework)

    def test_skipped_candidate_is_weak_feedback_not_a_verified_failure(self) -> None:
        record_artifact_review(
            proposal_id="proposal-one",
            file_id="file-one",
            decision="skipped",
        )
        summary = feedback_summary(str(self.root))

        self.assertEqual(1, summary["artifacts"]["skipped"])
        self.assertEqual(0, summary["verifiedPositiveArtifacts"])
        with closing(sqlite3.connect(self.database)) as connection:
            label_strength = connection.execute(
                "SELECT label_strength FROM feedback_events WHERE event_type = 'artifact_skipped'"
            ).fetchone()[0]
        self.assertEqual("weak_negative", label_strength)

    def test_failed_or_changed_artifact_run_is_not_misattributed(self) -> None:
        record_artifact_review(
            proposal_id="proposal-one",
            file_id="file-one",
            decision="approved",
        )
        outcome = record_run_outcome(
            framework_path=str(self.root),
            report={
                "featurePath": "features/example.feature",
                "featureSha256": "different-hash",
                "passed": False,
                "timedOut": False,
                "exitCode": 1,
                "durationSeconds": 2,
                "reportPath": "oasis-reports/run-2.json",
                "stdout": "private output",
                "stderr": "raw logs must not enter the feedback ledger",
            },
        )

        self.assertEqual("unattributed", outcome["attribution"])
        self.assertEqual("unclassified", outcome["labelStrength"])
        with closing(sqlite3.connect(self.database)) as connection:
            stored_run = connection.execute(
                "SELECT case_id, artifact_id, outcome FROM feedback_runs"
            ).fetchone()
        self.assertIsNone(stored_run[0])
        self.assertIsNone(stored_run[1])
        self.assertEqual("failed", stored_run[2])

    def test_decision_for_unknown_artifact_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "No pending feedback record"):
            record_artifact_review(
                proposal_id="missing",
                file_id="missing",
                decision="approved",
            )

    def test_failure_for_unknown_case_is_reported(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown feedback case"):
            record_case_failure(case_id="missing", failure_code="generation_failed")

    def test_generation_repair_attempts_are_capped_and_recorded(self) -> None:
        self.assertEqual(1, record_repair_attempt(case_id=self.case_id))
        self.assertEqual(2, record_repair_attempt(case_id=self.case_id))
        with self.assertRaisesRegex(ValueError, "maximum of two"):
            record_repair_attempt(case_id=self.case_id)

        with closing(sqlite3.connect(self.database)) as connection:
            events = connection.execute(
                """
                SELECT payload_json FROM feedback_events
                WHERE case_id = ? AND event_type = 'repair_attempt_started'
                ORDER BY occurred_at, event_id
                """,
                (self.case_id,),
            ).fetchall()
        payloads = [json.loads(row[0]) for row in events]
        self.assertEqual(MAX_GENERATION_REPAIR_ATTEMPTS, len(payloads))
        self.assertEqual(
            [1, 2],
            sorted(item["attemptNumber"] for item in payloads),
        )
        self.assertTrue(all(
            item["attemptLimit"] == MAX_GENERATION_REPAIR_ATTEMPTS
            for item in payloads
        ))

    def test_newer_feedback_schema_is_not_silently_modified(self) -> None:
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute("PRAGMA user_version = 3")

        with self.assertRaisesRegex(sqlite3.DatabaseError, "newer than supported"):
            feedback_summary(str(self.root))

    def test_schema_version_one_migrates_embedding_and_approval_columns(self) -> None:
        legacy_database = Path(self.temporary_directory.name) / "legacy.sqlite3"
        with patch.dict("os.environ", {"OASIS_FEEDBACK_DB": str(legacy_database)}):
            with closing(sqlite3.connect(legacy_database)) as connection:
                connection.executescript(
                    """
                    CREATE TABLE feedback_cases (
                        case_id TEXT PRIMARY KEY, story_id TEXT NOT NULL,
                        framework_key TEXT NOT NULL, framework_fingerprint TEXT,
                        candidate_engine TEXT NOT NULL, model_name TEXT, status TEXT NOT NULL,
                        quality_status TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE feedback_artifacts (
                        artifact_id TEXT PRIMARY KEY, case_id TEXT NOT NULL,
                        proposal_id TEXT NOT NULL, file_id TEXT NOT NULL UNIQUE,
                        path TEXT NOT NULL, candidate_sha256 TEXT NOT NULL,
                        evidence_paths_json TEXT NOT NULL, criteria_covered_json TEXT NOT NULL,
                        decision TEXT NOT NULL DEFAULT 'pending', approved_sha256 TEXT,
                        reviewed_at TEXT
                    );
                    PRAGMA user_version = 1;
                    """
                )

            feedback_summary(str(self.root))

            with closing(sqlite3.connect(legacy_database)) as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                case_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(feedback_cases)")
                }
                artifact_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(feedback_artifacts)")
                }
        self.assertEqual(2, version)
        self.assertTrue({
            "story_embedding",
            "embedding_model_id",
            "embedding_model_revision",
        }.issubset(case_columns))
        self.assertIn("approved_content", artifact_columns)


if __name__ == "__main__":
    unittest.main()
