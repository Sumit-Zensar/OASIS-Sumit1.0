from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oasis.cli import call_mcp


class McpWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.model_dir = tempfile.TemporaryDirectory()
        config_path = Path(self.model_dir.name) / "models.json"
        config_path.write_text("[]", encoding="utf-8")
        self.model_config = patch.dict(os.environ, {
            "OASIS_DISABLE_DEFAULT_OLLAMA": "1",
            "OASIS_MODEL_CONFIG": str(config_path),
            "OASIS_FRAMEWORK_METADATA_DIR": str(
                Path(self.model_dir.name) / "framework-metadata"
            ),
        })
        self.model_config.start()
        self.addCleanup(self.model_config.stop)
        self.addCleanup(self.model_dir.cleanup)

    async def test_jira_generate_and_update_workflow(self) -> None:
        stories = await call_mcp("jira", "list_user_stories", {})
        self.assertEqual({"ZS0001", "ZS0002", "ZS003"}, {story["id"] for story in stories})
        stories_by_id = {story["id"]: story for story in stories}
        self.assertEqual("Unspecified", stories_by_id["ZS0002"]["status"])
        self.assertEqual([], stories_by_id["ZS0002"]["acceptanceCriteria"])
        self.assertEqual("Unspecified", stories_by_id["ZS003"]["status"])
        self.assertEqual([], stories_by_id["ZS003"]["acceptanceCriteria"])
        story = stories[0]
        fetched = await call_mcp("jira", "get_user_story", {"story_id": "zs0001"})
        self.assertEqual("ZS0001", fetched["id"])
        self.assertEqual(
            "As a One RPG User I should be able to open eforms.",
            fetched["description"],
        )
        self.assertEqual(
            ["eforms Home page successfully loaded"],
            fetched["acceptanceCriteria"],
        )
        self.assertEqual(story, fetched)

        with tempfile.TemporaryDirectory() as temporary_directory:
            framework = Path(temporary_directory)
            (framework / "features").mkdir()
            (framework / "features" / "smoke.feature").write_text(
                "Feature: Existing smoke test\n"
                "  Scenario: Open\n"
                "    Given I open the application\n",
                encoding="utf-8",
            )
            steps = framework / "src" / "steps"
            steps.mkdir(parents=True)
            (steps / "application.steps.ts").write_text(
                'Given("I open the application", async function () {});\n',
                encoding="utf-8",
            )
            framework_context = (
                "[feature: smoke | source: features/smoke.feature]\n"
                "Existing mocked framework feature and step definition."
            )
            generated = await call_mcp(
                "generate",
                "generate_test_artifact",
                {
                    "framework_path": str(framework),
                    "story": story,
                    "framework_context": framework_context,
                    "include_framework_context": True,
                },
            )
            artifact = framework / generated["artifactPath"]
            self.assertFalse(generated["written"])
            self.assertTrue(generated["requiresApproval"])
            self.assertFalse(artifact.exists())
            artifact.parent.mkdir(parents=True, exist_ok=True)
            original = generated["artifactContent"] + "\n# user-owned footer\n"
            artifact.write_text(original, encoding="utf-8")

            changed_story = {**story, "title": "Updated character story"}
            updated = await call_mcp(
                "update",
                "update_test_artifact",
                {
                    "framework_path": str(framework),
                    "artifact_path": generated["artifactPath"],
                    "story": changed_story,
                    "framework_context": framework_context,
                    "include_framework_context": True,
                },
            )

            self.assertTrue(updated["updated"])
            self.assertEqual("offline-template", updated["modelProfile"])
            self.assertFalse(updated["written"])
            self.assertTrue(updated["requiresApproval"])
            self.assertEqual(original, artifact.read_text(encoding="utf-8"))
            content = updated["artifactContent"]
            self.assertIn("test_zs0001_updated_character_story", content)
            self.assertIn("# user-owned footer", content)

    async def test_run_tool_writes_report_for_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            result = await call_mcp(
                "run",
                "run_test_framework",
                {
                    "framework_path": temporary_directory,
                    "executable": sys.executable,
                    "args": ["-c", "print('OASIS test output')"],
                    "timeout_seconds": 15,
                },
            )

            self.assertTrue(result["passed"], result)
            self.assertIn("OASIS test output", result["stdout"])
            self.assertTrue((Path(temporary_directory) / result["reportPath"]).is_file())

            failed_result = await call_mcp(
                "run",
                "run_test_framework",
                {
                    "framework_path": temporary_directory,
                    "executable": sys.executable,
                    "args": ["-c", "raise SystemExit(3)"],
                    "timeout_seconds": 15,
                },
            )
            self.assertFalse(failed_result["passed"])
            self.assertEqual(3, failed_result["exitCode"])


if __name__ == "__main__":
    unittest.main()
