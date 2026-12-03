from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from oasis.mcps.run import run_test_framework


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_report_lists_framework_reports_updated_during_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            reports = root / "reports"
            reports.mkdir()
            stale_report = reports / "old-report.html"
            stale_report.write_text("<html>old</html>", encoding="utf-8")
            old_timestamp = time.time() - 30
            os.utime(stale_report, (old_timestamp, old_timestamp))
            html_report = reports / "cucumber-report.html"
            json_report = reports / "cucumber-report.json"

            def write_current_reports(command, cwd, timeout_seconds, environment=None):
                html_report.write_text("<html>current</html>", encoding="utf-8")
                json_report.write_text("[]", encoding="utf-8")
                return 0, False, "passed", ""

            with patch(
                "oasis.mcps.run._run_command",
                side_effect=write_current_reports,
            ):
                report = json.loads(await run_test_framework(
                    str(root),
                    "node",
                    ["cucumber.js"],
                ))

            self.assertEqual(
                [
                    {"path": "reports/cucumber-report.html", "format": "html"},
                    {"path": "reports/cucumber-report.json", "format": "json"},
                ],
                report["frameworkReports"],
            )

    async def test_selected_cucumber_feature_overrides_project_feature_glob(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            features = root / "features"
            features.mkdir()
            (features / "smoke.feature").write_text("Feature: Smoke", encoding="utf-8")
            args = [
                "--import",
                "tsx",
                "./node_modules/@cucumber/cucumber/bin/cucumber.js",
                "--tags",
                "@smoke",
            ]
            with patch(
                "oasis.mcps.run._run_command",
                return_value=(0, False, "passed", ""),
            ) as run_command:
                result = json.loads(await run_test_framework(
                    str(root),
                    "node",
                    args,
                    feature_path="features/smoke.feature",
                ))

            self.assertTrue(result["passed"])
            self.assertEqual(
                hashlib.sha256((features / "smoke.feature").read_bytes()).hexdigest(),
                result["featureSha256"],
            )
            command = result["command"]
            self.assertEqual(
                ["node", "--import", "tsx", "--input-type=module", "-e"],
                command[:5],
            )
            script = command[5]
            self.assertIn("runConfiguration.sources.paths = [\"features/smoke.feature\"]", script)
            self.assertIn('"provided": ["--tags", "@smoke"]', script)
            run_command.assert_called_once_with(
                command,
                root,
                300,
                {**os.environ, "HEADLESS": "false"},
            )

    async def test_tag_expression_is_forwarded_to_cucumber_and_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            args = ["./node_modules/@cucumber/cucumber/bin/cucumber.js"]
            with patch(
                "oasis.mcps.run._run_command",
                return_value=(0, False, "passed", ""),
            ) as run_command:
                report = json.loads(await run_test_framework(
                    str(root),
                    "node",
                    args,
                    tags="@smoke and not @slow",
                ))

            self.assertTrue(report["passed"])
            self.assertEqual("@smoke and not @slow", report["tags"])
            self.assertEqual(["--tags", "@smoke and not @slow"], report["command"][-2:])
            run_command.assert_called_once()

    async def test_tags_are_rejected_for_non_cucumber_commands(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch("oasis.mcps.run._run_command") as run_command:
                with self.assertRaisesRegex(ValueError, "only when using the Cucumber CLI"):
                    await run_test_framework(
                        temporary_directory,
                        "python",
                        ["-m", "pytest"],
                        tags="@smoke",
                    )
            run_command.assert_not_called()

    async def test_tag_field_rejects_duplicate_runner_tag_options(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch("oasis.mcps.run._run_command") as run_command:
                with self.assertRaisesRegex(ValueError, "dedicated tags field"):
                    await run_test_framework(
                        temporary_directory,
                        "node",
                        ["cucumber.js", "--tags", "@existing"],
                        tags="@smoke",
                    )
            run_command.assert_not_called()

    async def test_selected_feature_cannot_escape_framework_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            with patch("oasis.mcps.run._run_command") as run_command:
                with self.assertRaisesRegex(ValueError, "stay inside"):
                    await run_test_framework(
                        str(root),
                        "node",
                        feature_path="..\\outside.feature",
                    )
            run_command.assert_not_called()

    async def test_selected_feature_must_exist(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            with patch("oasis.mcps.run._run_command") as run_command:
                with self.assertRaisesRegex(ValueError, "does not exist"):
                    await run_test_framework(
                        str(root),
                        "node",
                        feature_path="features\\missing.feature",
                    )
            run_command.assert_not_called()

    async def test_missing_executable_returns_an_explicit_failure_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            missing_executable = str(root / "missing-node.exe")

            result = json.loads(
                await run_test_framework(
                    str(root),
                    missing_executable,
                    ["--version"],
                )
            )

            self.assertFalse(result["passed"])
            self.assertIsNone(result["exitCode"])
            self.assertFalse(result["timedOut"])
            self.assertIn("was not found", result["stderr"])
            report_path = root / result["reportPath"]
            self.assertTrue(report_path.is_file())
            self.assertEqual(result["stderr"], json.loads(report_path.read_text())["stderr"])


if __name__ == "__main__":
    unittest.main()
