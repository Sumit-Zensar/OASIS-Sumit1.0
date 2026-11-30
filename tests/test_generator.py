from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from oasis.mcps.generate import (
    _blueprint_application_context,
    _blueprint_framework_evidence,
    _compact_framework_metadata,
    generate_test_artifact,
    propose_test_artifacts,
)
from oasis.mcps.update import update_test_artifact
from oasis.models import ModelCompletion
from oasis.prompts import CUCUMBER_SYSTEM_PROMPT, build_feature_prompt


class GeneratorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.framework = Path(self.temporary_directory.name)
        self.metadata_directory = self.framework / "oasis-framework-metadata"
        self.metadata_environment = patch.dict(os.environ, {
            "OASIS_FRAMEWORK_METADATA_DIR": str(self.metadata_directory),
        })
        self.metadata_environment.start()
        (self.framework / "package.json").write_text(
            '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
            encoding="utf-8",
        )
        features = self.framework / "features"
        features.mkdir(exist_ok=True)
        (features / "smoke.feature").write_text(
            "Feature: Application smoke\n"
            "  Scenario: Open the application\n"
            "    Given I open the application\n",
            encoding="utf-8",
        )
        steps = self.framework / "src" / "steps"
        steps.mkdir(parents=True)
        (steps / "application.steps.ts").write_text(
            'Given("I open the application", async function () {});',
            encoding="utf-8",
        )
        self.framework_validator = patch(
            "oasis.generation_validation.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        )
        self.generate_validator = patch(
            "oasis.mcps.generate.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        )
        self.framework_validator.start()
        self.generate_validator.start()
        self.addCleanup(self.framework_validator.stop)
        self.addCleanup(self.generate_validator.stop)
        self.story = {
            "id": "RPG-101",
            "title": "Create character",
            "description": "Open the application.",
            "acceptanceCriteria": ["The application can be opened."],
        }

    @staticmethod
    def _validate_feature(
        *,
        feature_content: str,
        definitions: list[dict[str, object]],
        **_: object,
    ) -> dict[str, object]:
        steps = [
            match.group(1).strip()
            for line in feature_content.splitlines()
            if (match := re.match(r"^\s*(?:Given|When|Then|And|But)\s+(.+?)\s*$", line))
        ]
        step_matches = [
            [
                index
                for index, definition in enumerate(definitions)
                if definition.get("expression") == step
            ]
            for step in steps
        ]
        return {
            "steps": steps,
            "stepMatches": step_matches,
            "unresolvedExpressions": [],
            "typeScriptErrors": [],
            "definitions": definitions,
        }

    def tearDown(self) -> None:
        self.metadata_environment.stop()
        self.temporary_directory.cleanup()

    def test_generation_prompt_preserves_user_note_provenance(self) -> None:
        prompt = build_feature_prompt(
            self.story,
            action="Generate",
            framework_context=(
                "[User-provided application details]\n"
                "Provenance: user-provided; not independently verified."
            ),
        )

        self.assertIn("user-provided navigation requirements", prompt)
        self.assertIn("use them and do not ask the", CUCUMBER_SYSTEM_PROMPT)
        self.assertIn("not independent evidence of existing", CUCUMBER_SYSTEM_PROMPT)

    def test_compact_metadata_summarizes_page_object_inventory(self) -> None:
        summary = _compact_framework_metadata(
            {"frameworkType": "playwright-cucumber"},
            {
                "features": [],
                "stepDefinitions": [],
                "classes": [{
                    "name": "OneRpgPage",
                    "path": "src/pages/OneRpgPage.ts",
                    "methods": ["openApplication", "selectEforms"],
                }],
            },
            {"src/pages"},
        )

        self.assertEqual(1, summary["pageObjectCount"])

    def test_blueprint_evidence_omits_duplicate_step_inventory(self) -> None:
        context = (
            "[framework_file: features/smoke.feature | source: features/smoke.feature]\n"
            "Feature: Application smoke\n"
            "  Scenario: Open the application\n\n"
            "[test_flow: Other page | source: features/smoke.feature]\n"
            "Unrelated screenshot title: RPG Social.\n\n"
            "[step_definition: I open the application | source: src/steps/application.steps.ts]\n"
            'Given("I open the application", async function () {});\n\n'
            "[step_definition_inventory: I open the application | source: src/steps/application.steps.ts]\n"
            '{"expression":"I open the application"}'
        )

        evidence = _blueprint_framework_evidence(
            context,
            ["features/smoke.feature", "src/steps/application.steps.ts"],
        )

        self.assertIn("Feature: Application smoke", evidence)
        self.assertIn("I open the application", evidence)
        self.assertNotIn("RPG Social", evidence)
        self.assertNotIn("step_definition_inventory", evidence)

    def test_blueprint_application_context_preserves_provenance_and_behavior(self) -> None:
        compacted = _blueprint_application_context({
            "targetApplication": "eForms",
            "application": {"name": "One RPG"},
            "userProvidedRequirements": [{
                "name": "eForms navigation",
                "description": "Open eForms from My Applications.",
                "navigation_steps": ["Select eForms."],
                "provenance": "user-provided",
                "unrelatedFrameworkStatus": "unknown",
            }],
            "savedApplicationNotes": [],
        })

        self.assertEqual("eForms", compacted["targetApplication"])
        self.assertEqual(
            [{
                "name": "eForms navigation",
                "description": "Open eForms from My Applications.",
                "navigation_steps": ["Select eForms."],
                "provenance": "user-provided",
            }],
            compacted["userProvidedRequirements"],
        )

    async def test_generation_returns_validated_cucumber_proposal_without_writing(self) -> None:
        content = ModelCompletion(
            content=(
                "Feature: Application availability\n"
                "  Scenario: Open the application\n"
                "    Given I open the application"
            ),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=content,
        ) as complete:
            result = json.loads(await generate_test_artifact(
                str(self.framework),
                self.story,
                framework_context=(
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Use the existing application step."
                ),
                include_framework_context=True,
            ))

        self.assertEqual("playwright-cucumber", result["framework"])
        self.assertEqual(
            "features/create-character.feature",
            result["artifactPath"],
        )
        artifact = self.framework / result["artifactPath"]
        self.assertIn("# <oasis-generated>", result["artifactContent"])
        self.assertFalse(artifact.exists())
        self.assertFalse(result["written"])
        self.assertTrue(result["requiresApproval"])
        self.assertIn("Use the existing application step.", complete.await_args.kwargs["user_prompt"])

    async def test_generation_rejects_undefined_steps_without_writing_an_artifact(self) -> None:
        content = ModelCompletion(
            content=(
                "Feature: Character creation\n"
                "  Scenario: Create a character\n"
                "    When I create a character"
            ),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=content,
        ):
            with self.assertRaisesRegex(ValueError, "no matching framework definitions"):
                await generate_test_artifact(
                    str(self.framework),
                    self.story,
                    framework_context=(
                        "[step_definition: application | source: "
                        "src/steps/application.steps.ts]\n"
                        "Use the existing application step."
                    ),
                    include_framework_context=True,
                )

        self.assertFalse((self.framework / "features" / "oasis").exists())

    async def test_legacy_generation_requires_explicit_source_sharing_consent(self) -> None:
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
        ) as complete:
            with self.assertRaisesRegex(ValueError, "sharing must be enabled"):
                await generate_test_artifact(
                    str(self.framework),
                    self.story,
                    framework_context=(
                        "[step_definition: application | source: "
                        "src/steps/application.steps.ts]\n"
                        "Existing application step."
                    ),
                )

        complete.assert_not_awaited()

    async def test_proposal_generation_returns_file_content_without_writing(self) -> None:
        features = self.framework / "features"
        features.mkdir(exist_ok=True)
        (features / "smoke.feature").write_text(
            "Feature: Existing smoke test\n"
            "  Scenario: Open the application\n"
            "    Given I open the application\n",
            encoding="utf-8",
        )
        response = {
            "analysis": "The proposed scenario uses an existing application step.",
            "question": None,
            "feature_content": (
                "Feature: Character creation\n"
                "  Scenario: Open the application\n"
                "    Given I open the application"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
        }
        application_context = {
            "targetApplication": "eForms",
            "userProvidedRequirements": [{
                "name": "User-provided eForms navigation",
                "description": (
                    "Open eForms through My Applications and verify the Zensar eForm "
                    "image at the top. No additional role is required."
                ),
                "provenance": "user-provided",
            }],
        }
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            ),
        ) as complete, patch(
            "oasis.mcps.generate.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        ), patch(
            "oasis.generation_validation.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        ):
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {
                    **self.story,
                    "id": "ZS0001",
                    "title": "Open eForms",
                },
                "[step_definition: application | source: "
                "src/steps/application.steps.ts]\n"
                "Existing application step definition.",
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context=application_context,
                include_framework_context=True,
            ))

        self.assertEqual("features/eforms.feature", result["artifacts"][0]["path"])
        self.assertIn("# <oasis-generated>", result["artifacts"][0]["content"])
        self.assertIn(
            "Existing application step definition.",
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn(
            "Treat user-provided requirements as requested behavior",
            complete.await_args_list[0].kwargs["system_prompt"],
        )
        self.assertIn(
            "Do not add optional checks",
            complete.await_args_list[0].kwargs["system_prompt"],
        )
        self.assertIn(
            "Do not add optional title, URL, branding, or metadata checks",
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn(
            "Never return both a question and feature_content",
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn(
            "Zensar eForm image",
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn(
            "features/eforms.feature",
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn('"id":"AC1"', complete.await_args_list[0].kwargs["user_prompt"])
        prompt = complete.await_args_list[0].kwargs["user_prompt"]
        self.assertIn(
            '["src/steps/application.steps.ts"]',
            prompt,
        )
        self.assertEqual(["AC1"], result["artifacts"][0]["criteriaCovered"])
        self.assertTrue(result["frameworkAnalysis"]["metadataComplete"])
        self.assertEqual(1, result["frameworkAnalysis"]["testCaseCount"])
        self.assertEqual(1, result["frameworkAnalysis"]["stepDefinitionCount"])
        self.assertEqual(1, complete.await_count)
        self.assertEqual("json_schema", complete.await_args.kwargs["response_format"]["type"])
        schema = complete.await_args.kwargs["response_format"]["json_schema"]["schema"]
        self.assertTrue({
            "analysis",
            "question",
            "feature_content",
            "evidence_paths",
            "criteria_covered",
        }.issubset(set(schema["required"])))
        self.assertEqual(
            ["src/steps/application.steps.ts"],
            schema["properties"]["evidence_paths"]["items"]["enum"],
        )
        self.assertEqual(["AC1"], schema["properties"]["criteria_covered"]["items"]["enum"])
        self.assertEqual(1400, complete.await_args.kwargs["max_tokens"])
        self.assertFalse((features / "eforms.feature").exists())

    async def test_proposal_generates_only_steps_missing_from_blueprint(self) -> None:
        blueprint = {
            "analysis": "The feature reuses the application entry step.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application\n"
                "    When I select eForms"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
        }
        implementation = {
            "analysis": "Added one new step definition for the unmatched navigation step.",
            "question": None,
            "artifacts": [{
                "path": "src/steps/eforms.steps.ts",
                "purpose": "Implement the missing eForms navigation step.",
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
                "content": 'When("I select eForms", async function () {});',
            }],
        }
        completions = [
            ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            )
            for response in (blueprint, implementation)
        ]
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=completions,
        ) as complete, patch(
            "oasis.mcps.generate.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        ), patch(
            "oasis.generation_validation.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        ):
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {
                    **self.story,
                    "id": "ZS0001",
                    "title": "Open eForms",
                },
                "[step_definition: application | source: "
                "src/steps/application.steps.ts]\n"
                "Existing application step definition.",
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "eForms",
                    "userProvidedRequirements": [],
                },
                include_framework_context=True,
            ))

        self.assertEqual(2, complete.await_count)
        self.assertEqual(
            ["features/eforms.feature", "src/steps/eforms.steps.ts"],
            [artifact["path"] for artifact in result["artifacts"]],
        )
        self.assertIn(
            '"I open the application"',
            complete.await_args_list[1].kwargs["user_prompt"],
        )
        self.assertIn(
            '"I select eForms"',
            complete.await_args_list[1].kwargs["user_prompt"],
        )
        self.assertEqual(
            "json_schema",
            complete.await_args_list[1].kwargs["response_format"]["type"],
        )

    async def test_generated_step_definition_preserves_embedded_heading_quotes(self) -> None:
        step = 'I wait for the page heading "RPG Social" to be visible'
        blueprint = {
            "analysis": "The application entry step is reusable.",
            "question": None,
            "feature_content": (
                "Feature: RPG Social\n"
                "  Scenario: Open RPG Social\n"
                "    Given I open the application\n"
                f"    Then {step}"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
        }
        implementation = {
            "analysis": "Added the missing heading visibility step.",
            "question": None,
            "artifacts": [{
                "path": "src/steps/rpg-social.steps.ts",
                "purpose": "Wait for the RPG Social page heading.",
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
                "content": f"Then('{step}', async function () {{}});",
            }],
        }
        completions = [
            ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            )
            for response in (blueprint, implementation)
        ]
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=completions,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {
                    **self.story,
                    "id": "ZS0001",
                    "title": "Open RPG Social",
                },
                "[step_definition: application | source: "
                "src/steps/application.steps.ts]\n"
                "Existing application step definition.",
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "One RPG",
                    "userProvidedRequirements": [],
                },
                include_framework_context=True,
            ))

        self.assertEqual(2, complete.await_count)
        self.assertIn(step, result["artifacts"][1]["content"])

    async def test_existing_step_file_can_add_only_the_missing_definition(self) -> None:
        blueprint = {
            "analysis": "The existing application step is reusable.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application\n"
                "    When I select eForms"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
        }
        implementation = {
            "analysis": "Added the missing definition without changing the existing step.",
            "question": None,
            "artifacts": [{
                "path": "src/steps/application.steps.ts",
                "purpose": "Add the missing eForms navigation step.",
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
                "content": (
                    'Given("I open the application", async function () {});\n'
                    'When("I select eForms", async function () {});'
                ),
            }],
        }
        completions = [
            ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            )
            for response in (blueprint, implementation)
        ]
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=completions,
        ), patch(
            "oasis.mcps.generate.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        ), patch(
            "oasis.generation_validation.validate_gherkin_and_typescript",
            side_effect=self._validate_feature,
        ):
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {
                    **self.story,
                    "id": "ZS0001",
                    "title": "Open eForms",
                },
                "[step_definition: application | source: "
                "src/steps/application.steps.ts]\n"
                "Existing application step definition.",
                ["src/steps/application.steps.ts"],
                ["features", "src/steps"],
                application_context={"targetApplication": "eForms"},
                include_framework_context=True,
            ))

        self.assertEqual(
            "src/steps/application.steps.ts",
            result["artifacts"][1]["path"],
        )
        self.assertIn(
            'Given("I open the application"',
            result["artifacts"][1]["content"],
        )
        self.assertIn(
            'When("I select eForms"',
            result["artifacts"][1]["content"],
        )
        self.assertFalse((self.framework / "features" / "eforms.feature").exists())

    async def test_proposal_rejects_nonconforming_feature_filename(self) -> None:
        response = {
            "analysis": "Proposed an eForms feature.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
            "path": "features/zs0001-open-eforms.feature",
        }
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            ),
        ):
            with self.assertRaisesRegex(ValueError, "does not match the required schema"):
                await propose_test_artifacts(
                    str(self.framework),
                    {
                        **self.story,
                        "id": "ZS0001",
                        "title": "Open eForms",
                    },
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Existing application step definition.",
                    ["src/steps/application.steps.ts"],
                    ["features/smoke.feature", "src/steps/application.steps.ts"],
                    application_context={
                        "targetApplication": "eForms",
                        "userProvidedRequirements": [],
                    },
                    include_framework_context=True,
                )

    async def test_proposal_reports_evidence_paths_not_retrieved_for_repair(self) -> None:
        response = {
            "analysis": "Proposed an eForms feature.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application"
            ),
            "evidence_paths": ["features/eforms.feature"],
            "criteria_covered": ["AC1"],
        }
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            ),
        ):
            with self.assertRaisesRegex(
                ValueError,
                r"feature blueprint cites framework evidence not retrieved.*"
                r"features/eforms\.feature.*Cite only exact paths",
            ):
                await propose_test_artifacts(
                    str(self.framework),
                    {
                        **self.story,
                        "id": "ZS0001",
                        "title": "Open eForms",
                    },
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Existing application step definition.",
                    ["src/steps/application.steps.ts"],
                    ["features/smoke.feature", "src/steps/application.steps.ts"],
                    application_context={
                        "targetApplication": "eForms",
                        "userProvidedRequirements": [],
                    },
                    include_framework_context=True,
                )

    async def test_proposal_generation_requires_explicit_source_sharing_consent(self) -> None:
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
        ) as complete:
            with self.assertRaisesRegex(ValueError, "sharing must be enabled"):
                await propose_test_artifacts(
                    str(self.framework),
                    self.story,
                    "Existing application step definition.",
                    ["src/steps/application.steps.ts"],
                    ["src/steps/application.steps.ts"],
                )

        complete.assert_not_awaited()

    async def test_update_mcp_requires_explicit_source_sharing_consent(self) -> None:
        with patch(
            "oasis.mcps.update.model_router.complete",
            new_callable=AsyncMock,
        ) as complete:
            with self.assertRaisesRegex(ValueError, "sharing must be enabled"):
                await update_test_artifact(
                    str(self.framework),
                    "features/smoke.feature",
                    self.story,
                )

        complete.assert_not_awaited()

    async def test_update_mcp_uses_existing_generated_block_as_evidence(self) -> None:
        feature_directory = self.framework / "features"
        feature_directory.mkdir(exist_ok=True)
        target = feature_directory / "existing.feature"
        original = (
            "# <oasis-generated>\n"
            "Feature: Existing name\n"
            "  Scenario: Open\n"
            "    Given I open the application\n"
            "# </oasis-generated>\n"
            "# user-owned notes\n"
        )
        target.write_text(original, encoding="utf-8")
        generated = ModelCompletion(
            content=(
                "Feature: Updated name\n"
                "  Scenario: Open\n"
                "    Given I open the application"
            ),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        context = (
            "[feature: smoke | source: features/existing.feature]\n"
            "Existing feature source."
        )
        with patch(
            "oasis.mcps.update.model_router.complete",
            new_callable=AsyncMock,
            return_value=generated,
        ) as complete:
            result = json.loads(await update_test_artifact(
                str(self.framework),
                "features/existing.feature",
                self.story,
                framework_context=context,
                include_framework_context=True,
            ))

        prompt = complete.await_args.kwargs["user_prompt"]
        self.assertIn("Feature: Existing name", prompt)
        self.assertIn("# user-owned notes", result["artifactContent"])
        self.assertIn("Feature: Updated name", result["artifactContent"])
        self.assertEqual(original, target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
