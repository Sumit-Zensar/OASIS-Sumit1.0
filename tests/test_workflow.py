from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from oasis.workflow import (
    _framework_context_for_sources,
    prepare_story_artifacts_context,
    propose_story_artifacts,
    run_story_workflow,
)


class LangGraphWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def test_framework_context_filter_preserves_blank_lines_inside_source_sections(self) -> None:
        context = (
            "[step_definition: application | source: src/steps/application.steps.ts]\n"
            "Given(\"I open the application\", async function () {\n\n"
            "  await this.page.goto(this.baseUrl);\n\n"
            "});\n\n"
            "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]\n"
            "export class OneRpgPage {}"
        )

        filtered = _framework_context_for_sources(
            context,
            ["src/steps/application.steps.ts"],
        )

        self.assertIn("await this.page.goto(this.baseUrl);", filtered)
        self.assertIn("async function () {\n\n  await", filtered)
        self.assertNotIn("OneRpgPage", filtered)

    async def test_generation_proposal_passes_matched_application_context_explicitly(self) -> None:
        story = {
            "id": "ZS0001",
            "title": "Open eForms",
            "description": "As a One RPG User I should be able to open eforms.",
            "acceptanceCriteria": ["eforms Home page successfully loaded"],
        }
        application_context = {
            "application": {"entryPointEnvironmentVariable": "BASE_URL"},
            "userProvidedRequirements": [{
                "name": "User-provided eForms navigation",
                "description": (
                    "Use My Applications to open eForms. The Zensar eForm image must "
                    "be visible at the top; no role is required and failures must fail."
                ),
                "provenance": "user-provided",
            }],
            "savedApplicationNotes": [],
        }
        root = Path("C:\\RPGAutomation")
        generated = {"analysis": "Proposed an eForms flow.", "artifacts": []}
        with (
            patch(
                "oasis.workflow.call_mcp",
                new_callable=AsyncMock,
                side_effect=[story, generated],
            ) as call_mcp,
            patch(
                "oasis.workflow.application_context_for_story",
                return_value=application_context,
            ),
            patch("oasis.workflow.resolve_framework_directory", return_value=root),
            patch(
                "oasis.workflow.index_framework",
                return_value={
                    "frameworkMetadata": {
                        "metadataComplete": True,
                        "metadataFingerprint": "fresh-framework-fingerprint",
                    },
                },
            ),
            patch(
                "oasis.workflow.load_framework_metadata",
                return_value={
                    "filesByRole": {
                        "features": ["features/percipio.feature"],
                        "stepDefinitions": ["src/steps/application.steps.ts"],
                        "pageObjects": ["src/pages/OneRpgPage.ts"],
                    },
                },
            ),
            patch(
                "oasis.workflow.retrieve_framework_context",
                return_value={
                    "context": (
                        "[user_provided_navigation: User-provided eForms navigation | "
                        "source: OASIS application requirements; not framework evidence]\n"
                        "Open eForms through My Applications.\n\n"
                        "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]\n"
                        "Existing One RPG page object."
                    ),
                    "matches": [
                        {
                            "source": "src/pages/OneRpgPage.ts",
                            "kind": "page_object",
                            "label": "OneRpgPage",
                        },
                        {
                            "source": "user_provided_navigation",
                            "kind": "user_provided_navigation",
                            "label": "User-provided eForms navigation",
                        },
                    ],
                },
            ) as retrieve_context,
        ):
            await propose_story_artifacts(
                story_id="ZS0001",
                framework_path=str(root),
                include_framework_context=True,
            )

        retrieval_query = retrieve_context.call_args.args[1]
        self.assertIn("Zensar eForm image", retrieval_query)
        self.assertEqual("ZS0001", retrieve_context.call_args.kwargs["story_id"])
        proposal_arguments = call_mcp.await_args_list[1].args[2]
        self.assertEqual(application_context, proposal_arguments["application_context"])
        self.assertEqual(
            ["src/pages/OneRpgPage.ts"],
            proposal_arguments["source_paths"],
        )
        self.assertNotEqual(
            proposal_arguments["source_paths"],
            proposal_arguments["destination_paths"],
        )
        self.assertIn("features", proposal_arguments["destination_paths"])
        self.assertIn("src/steps", proposal_arguments["destination_paths"])
        self.assertIn("src/pages", proposal_arguments["destination_paths"])
        self.assertNotIn(
            "user_provided_navigation",
            proposal_arguments["framework_context"],
        )
        self.assertIn("Existing One RPG page object.", proposal_arguments["framework_context"])

    async def test_generation_indexes_and_retrieves_locally_before_mcp_dispatch(self) -> None:
        story = {
            "id": "RPG-101",
            "title": "Create a player character",
            "description": "Create a character.",
            "acceptanceCriteria": ["A character can be created."],
        }
        with (
            patch(
                "oasis.workflow.call_mcp",
                new_callable=AsyncMock,
                side_effect=[[story], {"artifactPath": "features/oasis/rpg-101.feature"}],
            ) as call_mcp,
            patch(
                "oasis.workflow.index_framework",
                return_value={
                    "indexed": True,
                    "filesIndexed": 4,
                    "nodes": 12,
                    "relationships": 8,
                    "frameworkMetadata": {
                        "metadataComplete": True,
                        "metadataFingerprint": "fresh-framework-fingerprint",
                    },
                },
            ) as index_framework,
            patch(
                "oasis.workflow.retrieve_framework_context",
                return_value={
                    "context": (
                        "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]"
                    ),
                    "matches": [{"source": "src/pages/OneRpgPage.ts"}],
                },
            ) as retrieve_context,
        ):
            result = await run_story_workflow(
                action="generate",
                story_id="RPG-101",
                framework_path="C:\\RPGAutomation",
                model_profile="ollama-local",
                include_framework_context=True,
            )

        self.assertEqual("features/oasis/rpg-101.feature", result["artifactPath"])
        self.assertTrue(result["knowledge"]["frameworkContextSharingAuthorized"])
        index_framework.assert_called_once_with("C:\\RPGAutomation")
        retrieve_context.assert_called_once_with(
            "C:\\RPGAutomation",
            "RPG-101\nCreate a player character\nCreate a character.\nA character can be created.",
        )
        self.assertEqual(
            [
                ("jira", "list_user_stories", {}),
                (
                    "generate",
                    "generate_test_artifact",
                    {
                        "framework_path": "C:\\RPGAutomation",
                        "story": story,
                        "model_profile": "ollama-local",
                        "indexed_framework_fingerprint": "fresh-framework-fingerprint",
                        "framework_context": (
                            "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]"
                        ),
                        "include_framework_context": True,
                    },
                ),
            ],
            [call.args for call in call_mcp.await_args_list],
        )

    async def test_context_retrieves_complete_existing_feature_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "package.json").write_text(
                '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
                encoding="utf-8",
            )
            features = root / "features"
            features.mkdir()
            existing_feature = (
                "Feature: eForms\n"
                "  Scenario: Existing eForms flow\n"
                "    Given I open the application\n"
            )
            (features / "eforms.feature").write_text(existing_feature, encoding="utf-8")
            steps = root / "src" / "steps"
            pages = root / "src" / "pages"
            steps.mkdir(parents=True)
            pages.mkdir(parents=True)
            (steps / "application.steps.ts").write_text(
                'Given("I open the application", async function () {});',
                encoding="utf-8",
            )
            (pages / "OneRpgPage.ts").write_text(
                "export class OneRpgPage {}",
                encoding="utf-8",
            )
            story = {
                "id": "ZS0001",
                "title": "Open eForms",
                "description": "Open eForms.",
                "acceptanceCriteria": ["The page opens."],
            }
            with (
                patch(
                    "oasis.workflow.call_mcp",
                    new_callable=AsyncMock,
                    return_value=story,
                ),
                patch(
                    "oasis.workflow.application_context_for_story",
                    return_value={
                        "targetApplication": "eForms",
                        "userProvidedRequirements": [],
                        "savedApplicationNotes": [],
                    },
                ),
                patch(
                    "oasis.workflow.index_framework",
                    return_value={
                        "frameworkMetadata": {
                            "metadataComplete": True,
                            "metadataFingerprint": "fingerprint",
                            "frameworkType": "playwright-cucumber",
                        },
                    },
                ),
                patch(
                    "oasis.workflow.retrieve_framework_context",
                    return_value={
                        "context": (
                            "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]\n"
                            "Existing page object."
                        ),
                        "matches": [{"source": "src/pages/OneRpgPage.ts"}],
                    },
                ),
                patch(
                    "oasis.workflow.load_framework_metadata",
                    return_value={
                        "filesByRole": {
                            "features": ["features/eforms.feature"],
                            "stepDefinitions": ["src/steps/application.steps.ts"],
                            "pageObjects": ["src/pages/OneRpgPage.ts"],
                        },
                    },
                ),
            ):
                context = await prepare_story_artifacts_context(
                    story_id="ZS0001",
                    framework_path=str(root),
                )

        self.assertIn("features/eforms.feature", context["source_paths"])
        self.assertIn(
            existing_feature,
            context["retrieved"]["context"],
        )

    async def test_context_includes_existing_feature_folder_without_feature_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "features").mkdir()
            steps = root / "src" / "steps"
            pages = root / "src" / "pages"
            steps.mkdir(parents=True)
            pages.mkdir(parents=True)
            (steps / "application.steps.ts").write_text(
                'Given("I open the application", async function () {});',
                encoding="utf-8",
            )
            (pages / "OneRpgPage.ts").write_text("export class OneRpgPage {}", encoding="utf-8")
            story = {
                "id": "ZS0001",
                "title": "Open eForms",
                "description": "Open eForms.",
                "acceptanceCriteria": ["The page opens."],
            }
            with (
                patch(
                    "oasis.workflow.call_mcp",
                    new_callable=AsyncMock,
                    return_value=story,
                ),
                patch(
                    "oasis.workflow.application_context_for_story",
                    return_value={
                        "userProvidedRequirements": [],
                        "savedApplicationNotes": [],
                    },
                ),
                patch(
                    "oasis.workflow.index_framework",
                    return_value={
                        "frameworkMetadata": {
                            "metadataComplete": True,
                            "metadataFingerprint": "fingerprint",
                        },
                    },
                ),
                patch(
                    "oasis.workflow.retrieve_framework_context",
                    return_value={
                        "context": (
                            "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]\n"
                            "Existing page object."
                        ),
                        "matches": [{"source": "src/pages/OneRpgPage.ts"}],
                    },
                ),
                patch(
                    "oasis.workflow.load_framework_metadata",
                    return_value={
                        "filesByRole": {
                            "features": [],
                            "stepDefinitions": ["src/steps/application.steps.ts"],
                            "pageObjects": ["src/pages/OneRpgPage.ts"],
                        },
                    },
                ),
            ):
                context = await prepare_story_artifacts_context(
                    story_id="ZS0001",
                    framework_path=str(root),
                )

        self.assertIn("features", context["destination_paths"])
        self.assertNotIn("features", context["source_paths"])
        self.assertIn("features", context["destination_directories"])

    async def test_workflow_refuses_generation_without_framework_context_consent(self) -> None:
        with (
            patch(
                "oasis.workflow.call_mcp",
                new_callable=AsyncMock,
            ) as call_mcp,
            patch(
                "oasis.workflow.index_framework",
                return_value={"indexed": True, "filesIndexed": 2, "nodes": 3, "relationships": 1},
            ) as index_framework,
            patch(
                "oasis.workflow.retrieve_framework_context",
                return_value={"context": "private source excerpt", "matches": []},
            ) as retrieve_context,
        ):
            with self.assertRaisesRegex(ValueError, "must be enabled"):
                await run_story_workflow(
                    action="generate",
                    story_id="RPG-101",
                    framework_path="C:\\RPGAutomation",
                )

        call_mcp.assert_not_awaited()
        index_framework.assert_not_called()

    async def test_workflow_refuses_update_without_framework_context_consent(self) -> None:
        with patch("oasis.workflow.call_mcp", new_callable=AsyncMock) as call_mcp:
            with self.assertRaisesRegex(ValueError, "must be enabled"):
                await run_story_workflow(
                    action="update",
                    story_id="RPG-101",
                    framework_path="C:\\RPGAutomation",
                    artifact_path="features/existing.feature",
                )

        call_mcp.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
