from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from oasis.failure_repair import (
    approve_repair,
    investigate_failure,
    latest_run_report,
    reject_repair,
)


class FailureRepairTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name).resolve()
        self.source = self.root / "src" / "pages" / "TscPortalPage.ts"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("export const heading = 'User Profile';\n", encoding="utf-8")
        self.second_source = self.root / "src" / "pages" / "PercipioPage.ts"
        self.second_source.write_text("export const tab = 'Library';\n", encoding="utf-8")
        self.feature = self.root / "features" / "tsc-portal.feature"
        self.feature.parent.mkdir()
        self.feature.write_text("Feature: TSC Portal\n", encoding="utf-8")
        self.report = self.root / "oasis-reports" / "run.json"
        self.report.parent.mkdir()
        self.report.write_text(
            json.dumps({
                "passed": False,
                "exitCode": 1,
                "timedOut": False,
                "stdout": "Expected User Profile text to be visible.",
                "stderr": "",
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_latest_run_report_can_be_reloaded_after_page_refresh(self) -> None:
        latest = self.report.with_name("run-1.json")
        latest.write_text(self.report.read_text(encoding="utf-8"), encoding="utf-8")

        report = latest_run_report(str(self.root))

        self.assertIsNotNone(report)
        self.assertFalse(report["passed"])
        self.assertEqual("oasis-reports/run-1.json", report["reportPath"])

    def test_latest_legacy_run_discovers_reports_written_during_execution(self) -> None:
        started = datetime.now(timezone.utc) - timedelta(seconds=3)
        finished = datetime.now(timezone.utc)
        latest = self.report.with_name("run-1.json")
        latest.write_text(
            json.dumps({
                "passed": True,
                "startedAt": started.isoformat(),
                "finishedAt": finished.isoformat(),
            }),
            encoding="utf-8",
        )
        reports = self.root / "reports"
        reports.mkdir()
        html_report = reports / "cucumber-report.html"
        html_report.write_text("<html>current</html>", encoding="utf-8")

        report = latest_run_report(str(self.root))

        self.assertEqual(
            [{"path": "reports/cucumber-report.html", "format": "html"}],
            report["frameworkReports"],
        )

    def model_router(
        self,
        *,
        question: str | None = None,
        path: str | None = None,
        paths: list[str] | None = None,
    ):
        selected_paths = paths if paths is not None else ([path] if path else [])
        changes = [
            {"path": item, "content": f"export const changed = '{item}';\n"}
            for item in selected_paths
        ]
        content = json.dumps({
            "diagnosis": "The page heading differs from the current assertion.",
            "fix_plan": ["Confirm the intended heading before changing the assertion."],
            "question": question,
            "changes": changes,
        })
        return SimpleNamespace(
            complete=AsyncMock(
                return_value=SimpleNamespace(
                    content=content,
                    profile="ollama-local",
                    model="ollama_chat/qwen2.5-coder:7b",
                )
            )
        )

    async def investigate(
        self,
        router,
        *,
        include_context: bool = True,
        paths: list[str] | None = None,
    ):
        selected_paths = paths or ["src/pages/TscPortalPage.ts"]
        with (
            patch("oasis.failure_repair.index_framework"),
            patch(
                "oasis.failure_repair.retrieve_framework_context",
                return_value={
                    "context": "\n".join(
                        f"[page_object | source: {item}]\n{item}"
                        for item in selected_paths
                    ),
                    "matches": [
                        {
                            "kind": "page_object",
                            "label": Path(item).stem,
                            "source": item,
                        }
                        for item in selected_paths
                    ],
                },
            ),
        ):
            return await investigate_failure(
                framework_path=str(self.root),
                report_path="oasis-reports/run.json",
                feature_path="features/tsc-portal.feature",
                model_profile="ollama-local",
                include_framework_context=include_context,
                user_context=None,
                model_router=router,
            )

    async def test_proposal_does_not_write_until_approved(self) -> None:
        result = await self.investigate(
            self.model_router(path="src/pages/TscPortalPage.ts")
        )

        self.assertTrue(result["proposalId"])
        self.assertIn("-export const heading = 'User Profile';", result["changes"][0]["diff"])
        self.assertEqual(
            "export const heading = 'User Profile';\n",
            self.source.read_text(encoding="utf-8"),
        )

        applied = approve_repair(result["proposalId"], result["changes"][0]["fileId"])

        self.assertEqual(["src/pages/TscPortalPage.ts"], applied["applied"])
        self.assertTrue(applied["readyForRerun"])
        self.assertEqual(
            "export const changed = 'src/pages/TscPortalPage.ts';\n",
            self.source.read_text(encoding="utf-8"),
        )

    async def test_each_repair_file_requires_its_own_approval(self) -> None:
        paths = [
            "src/pages/TscPortalPage.ts",
            "src/pages/PercipioPage.ts",
        ]
        router = self.model_router(paths=paths)
        result = await self.investigate(router, paths=paths)
        first, second = result["changes"]
        self.assertIn(
            "approval of one file must never apply another",
            router.complete.await_args.kwargs["user_prompt"],
        )

        approved_first = approve_repair(result["proposalId"], first["fileId"])

        self.assertEqual([paths[0]], approved_first["applied"])
        self.assertEqual(1, approved_first["remaining"])
        self.assertFalse(approved_first["readyForRerun"])
        self.assertEqual(
            "export const changed = 'src/pages/TscPortalPage.ts';\n",
            self.source.read_text(encoding="utf-8"),
        )
        self.assertEqual(
            "export const tab = 'Library';\n",
            self.second_source.read_text(encoding="utf-8"),
        )

        approved_second = approve_repair(result["proposalId"], second["fileId"])

        self.assertEqual([paths[1]], approved_second["applied"])
        self.assertEqual(0, approved_second["remaining"])
        self.assertTrue(approved_second["readyForRerun"])
        self.assertEqual(
            "export const changed = 'src/pages/PercipioPage.ts';\n",
            self.second_source.read_text(encoding="utf-8"),
        )

    async def test_model_question_prevents_staging_any_changes(self) -> None:
        result = await self.investigate(
            self.model_router(
                question="What heading should the profile page display?",
                path="src/pages/TscPortalPage.ts",
            )
        )

        self.assertIn("What heading", result["question"])
        self.assertNotIn("proposalId", result)
        self.assertEqual([], result["changes"])
        self.assertEqual(
            "export const heading = 'User Profile';\n",
            self.source.read_text(encoding="utf-8"),
        )

    async def test_source_sharing_must_be_enabled_before_staging_a_fix(self) -> None:
        result = await self.investigate(
            self.model_router(path="src/pages/TscPortalPage.ts"),
            include_context=False,
        )

        self.assertIn("enable framework-context sharing", result["question"])
        self.assertEqual([], result["changes"])
        self.assertEqual(
            "export const heading = 'User Profile';\n",
            self.source.read_text(encoding="utf-8"),
        )

    async def test_approval_rejects_source_changed_after_review(self) -> None:
        result = await self.investigate(
            self.model_router(path="src/pages/TscPortalPage.ts")
        )
        self.source.write_text("export const heading = 'Changed elsewhere';\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "changed after the proposal"):
            approve_repair(result["proposalId"], result["changes"][0]["fileId"])

        self.assertEqual(
            "export const heading = 'Changed elsewhere';\n",
            self.source.read_text(encoding="utf-8"),
        )

    async def test_reject_discards_proposal_without_writing(self) -> None:
        result = await self.investigate(
            self.model_router(path="src/pages/TscPortalPage.ts")
        )

        self.assertEqual(
            {
                "rejected": True,
                "discarded": ["src/pages/TscPortalPage.ts"],
            },
            reject_repair(result["proposalId"]),
        )
        with self.assertRaisesRegex(ValueError, "missing, expired"):
            approve_repair(result["proposalId"], result["changes"][0]["fileId"])
        self.assertEqual(
            "export const heading = 'User Profile';\n",
            self.source.read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
