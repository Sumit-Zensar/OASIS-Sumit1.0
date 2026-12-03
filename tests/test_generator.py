from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from oasis.mcps.generate import (
    ArtifactBlueprintResponse,
    _blueprint_application_context,
    _blueprint_framework_evidence,
    _compact_framework_metadata,
    _validate_artifact_blueprints,
    generate_test_artifact,
    propose_test_artifacts,
)
from oasis.mcps.update import update_test_artifact
from oasis.generation_validation import UnresolvedSelectorPlaceholderError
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
        self.approval_environment = patch.dict(os.environ, {
            "OASIS_BLUEPRINT_APPROVAL_SECRET": "test-blueprint-approval-secret-value-32-bytes",
        })
        self.approval_environment.start()
        self.addCleanup(self.approval_environment.stop)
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

    def _approved_blueprint(
        self,
        blueprint: dict[str, object],
        story_id: str = "RPG-101",
    ) -> dict[str, object]:
        from oasis.blueprint_approval import sign_blueprint_approval

        return {
            "blueprint": blueprint,
            "modelProfile": "ollama-local",
            "model": "ollama_chat/qwen2.5-coder:7b",
            "approvalToken": sign_blueprint_approval(
                story_id,
                str(self.framework),
                blueprint,
            ),
        }

    @staticmethod
    def _eforms_feature_blueprint(
        planned_steps: list[str],
        planned_methods: list[str],
    ) -> dict[str, object]:
        return {
            "analysis": "The application entry step is reusable.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application\n"
                "    When I select eForms"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
            "artifact_blueprints": [{
                "artifact_type": "step_definition",
                "path": "src/steps/eforms.steps.ts",
                "operation": "create",
                "purpose": "Implement the missing eForms navigation step.",
                "planned_steps": planned_steps,
                "planned_methods": planned_methods,
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
            }],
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

    async def test_generation_updates_existing_feature_without_claiming_user_content(self) -> None:
        feature_path = self.framework / "features" / "create-character.feature"
        original = (
            "Feature: Character creation\n"
            "  Scenario: Existing scenario\n"
            "    Given I open the application\n"
        )
        feature_path.write_text(original, encoding="utf-8")
        proposed = (
            "Feature: Character creation\n"
            "  Scenario: Existing scenario\n"
            "    Given I open the application\n"
            "  Scenario: Create a character\n"
            "    Given I open the application"
        )
        completion = ModelCompletion(
            content=json.dumps({
                "analysis": "Added the requested scenario to the existing feature.",
                "question": None,
                "feature_content": proposed,
                "evidence_paths": ["features/create-character.feature"],
                "criteria_covered": ["AC1"],
            }),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        framework_context = (
            "[framework_file: Existing feature destination | source: "
            "features/create-character.feature]\n"
            + original
        )

        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                self.story,
                framework_context,
                ["features/create-character.feature"],
                ["features"],
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint({
                        "analysis": "Added the requested scenario to the existing feature.",
                        "question": None,
                        "feature_content": proposed,
                        "evidence_paths": ["features/create-character.feature"],
                        "criteria_covered": ["AC1"],
                    }),
            ))

        artifact = result["artifacts"][0]
        self.assertEqual("features/create-character.feature", artifact["path"])
        self.assertEqual(proposed + "\n", artifact["content"])
        self.assertNotIn("# <oasis-generated>", artifact["content"])
        complete.assert_not_awaited()
        self.assertEqual(original, feature_path.read_text(encoding="utf-8"))

    async def test_approved_blueprint_skips_replanning_before_implementation(self) -> None:
        blueprint = {
            "analysis": "The existing application step is reusable.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application\n"
                "    When I select eForms"
            ),
            "evidence_paths": [
                "features/smoke.feature",
                "src/steps/application.steps.ts",
            ],
            "criteria_covered": ["AC1"],
            "artifact_blueprints": [{
                "artifact_type": "step_definition",
                "path": "src/steps/eforms.steps.ts",
                "operation": "create",
                "purpose": "Implement the missing eForms step.",
                "planned_steps": ["I select eForms"],
                "planned_methods": [],
                "evidence_paths": [
                    "features/smoke.feature",
                    "src/steps/application.steps.ts",
                ],
                "criteria_covered": ["AC1"],
            }],
        }
        implementation = {
            "analysis": "Added the missing eForms step definition.",
            "question": None,
            "artifacts": [{
                "path": "src/steps/eforms.steps.ts",
                "purpose": "Implement the missing eForms step.",
                "evidence_paths": [
                    "features/smoke.feature",
                    "src/steps/application.steps.ts",
                ],
                "criteria_covered": ["AC1"],
                "content": 'When("I select eForms", async function () {});',
            }],
        }
        completion = ModelCompletion(
            content=json.dumps(implementation),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        framework_context = (
            "[framework_file: Existing feature | source: features/smoke.feature]\n"
            "Feature: Application smoke\n"
            "  Scenario: Open the application\n"
            "    Given I open the application\n\n"
            "[framework_file: Existing steps | source: src/steps/application.steps.ts]\n"
            'Given("I open the application", async function () {});'
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {**self.story, "acceptanceCriteria": ["The eForms page loads."]},
                framework_context,
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                ["features", "src/steps"],
                application_context={"targetApplication": "eForms"},
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint),
            ))

        self.assertEqual(1, complete.await_count)
        self.assertEqual(
            ["features/eforms.feature", "src/steps/eforms.steps.ts"],
            [artifact["path"] for artifact in result["artifacts"]],
        )
        self.assertIn("Validated feature blueprint", complete.await_args.kwargs["user_prompt"])

    async def test_legacy_one_shot_cucumber_generation_requires_blueprint_review(self) -> None:
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
        ) as complete:
            with self.assertRaisesRegex(ValueError, "One-shot Cucumber generation is disabled"):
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

        complete.assert_not_awaited()

    async def test_proposal_generation_requires_reviewed_blueprint(self) -> None:
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
        ):
            with self.assertRaisesRegex(ValueError, "reviewed feature blueprint is required"):
                await propose_test_artifacts(
                    str(self.framework),
                    self.story,
                    "[framework_file: Existing steps | source: "
                    "src/steps/application.steps.ts]\n"
                    'Given("I open the application", async function () {});',
                    ["src/steps/application.steps.ts"],
                    ["features", "src/steps"],
                    include_framework_context=True,
                )

        blueprint = {
            "analysis": "The application entry step is reusable.",
            "question": None,
            "feature_content": (
                "Feature: Character creation\n"
                "  Scenario: Open the application\n"
                "    Given I open the application"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
        }
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
        ) as complete:
            with self.assertRaisesRegex(ValueError, "approval could not be verified"):
                await propose_test_artifacts(
                    str(self.framework),
                    self.story,
                    "[framework_file: Existing steps | source: "
                    "src/steps/application.steps.ts]\n"
                    'Given("I open the application", async function () {});',
                    ["src/steps/application.steps.ts"],
                    ["features", "src/steps"],
                    include_framework_context=True,
                    approved_blueprint=self._approved_blueprint(blueprint, "RPG-999"),
                )

        complete.assert_not_awaited()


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
        invalid_response = {
            key: value
            for key, value in response.items()
            if key != "analysis"
        }
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=[
                ModelCompletion(
                    content=json.dumps(invalid_response),
                    profile="ollama-local",
                    model="ollama_chat/qwen2.5-coder:7b",
                ),
                ModelCompletion(
                    content=json.dumps(response),
                    profile="ollama-local",
                    model="ollama_chat/qwen2.5-coder:7b",
                ),
            ],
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
                blueprint_only=True,
            ))

        self.assertEqual("features/eforms.feature", result["artifacts"][0]["path"])
        self.assertIn("Given I open the application", result["artifacts"][0]["content"])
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
        self.assertEqual(2, complete.await_count)
        retry_prompt = complete.await_args_list[1].kwargs["user_prompt"]
        self.assertIn("analysis (missing)", retry_prompt)
        self.assertIn("Return the complete JSON object again", retry_prompt)
        self.assertEqual(1, result["frameworkAnalysis"]["testCaseCount"])
        self.assertEqual(1, result["frameworkAnalysis"]["stepDefinitionCount"])
        self.assertEqual("json_schema", complete.await_args_list[0].kwargs["response_format"]["type"])
        schema = complete.await_args_list[0].kwargs["response_format"]["json_schema"]["schema"]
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
        self.assertEqual(1400, complete.await_args_list[0].kwargs["max_tokens"])
        self.assertFalse((features / "eforms.feature").exists())

    async def test_blueprint_schema_retry_exhaustion_is_reported(self) -> None:
        invalid_response = {
            "question": None,
            "feature_content": (
                "Feature: Character creation\n"
                "  Scenario: Open the application\n"
                "    Given I open the application"
            ),
            "evidence_paths": ["src/steps/application.steps.ts"],
            "criteria_covered": ["AC1"],
        }
        invalid_completion = ModelCompletion(
            content=json.dumps(invalid_response),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=[invalid_completion, invalid_completion, invalid_completion],
        ) as complete:
            with self.assertRaisesRegex(
                ValueError,
                r"analysis \(missing\).*blueprint-repair attempts exhausted \(2\)",
            ):
                await propose_test_artifacts(
                    str(self.framework),
                    {**self.story, "id": "ZS0001", "title": "Open eForms"},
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
                    blueprint_only=True,
                )

        self.assertEqual(3, complete.await_count)

    async def test_blueprint_repairs_invalid_step_definition_plan(self) -> None:
        invalid_blueprint = self._eforms_feature_blueprint(
            planned_steps=[],
            planned_methods=["selectEforms"],
        )
        valid_blueprint = self._eforms_feature_blueprint(
            planned_steps=["I select eForms"],
            planned_methods=[],
        )
        invalid_schema_blueprint = dict(invalid_blueprint)
        invalid_schema_blueprint.pop("analysis")
        completions = [
            ModelCompletion(
                content=json.dumps(blueprint),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            )
            for blueprint in (
                invalid_schema_blueprint,
                invalid_blueprint,
                valid_blueprint,
            )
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
                    "title": "Open eForms",
                    "acceptanceCriteria": ["The eForms page loads."],
                },
                "[step_definition: application | source: "
                "src/steps/application.steps.ts]\n"
                'Given("I open the application", async function () {});',
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "eForms",
                    "userProvidedRequirements": [],
                },
                include_framework_context=True,
                blueprint_only=True,
            ))

        self.assertEqual(3, complete.await_count)
        self.assertIn(
            "analysis (missing)",
            complete.await_args_list[1].kwargs["user_prompt"],
        )
        repair_prompt = complete.await_args_list[2].kwargs["user_prompt"]
        self.assertIn("must have non-empty planned_steps", repair_prompt)
        self.assertIn("Repair only artifact_blueprints", repair_prompt)
        self.assertIn("I select eForms", repair_prompt)
        plan = result["implementationPlan"]["artifactBlueprints"][0]
        self.assertEqual(["I select eForms"], plan["planned_steps"])
        self.assertEqual([], plan["planned_methods"])

    async def test_blueprint_plan_repair_exhaustion_is_reported(self) -> None:
        invalid_completion = ModelCompletion(
            content=json.dumps(self._eforms_feature_blueprint(
                planned_steps=[],
                planned_methods=["selectEforms"],
            )),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=[
                invalid_completion,
                invalid_completion,
                invalid_completion,
            ],
        ) as complete:
            with self.assertRaisesRegex(
                ValueError,
                r"must have non-empty planned_steps.*"
                r"Automatic blueprint-repair attempts exhausted \(2\)",
            ):
                await propose_test_artifacts(
                    str(self.framework),
                    {
                        **self.story,
                        "id": "ZS0001",
                        "title": "Open eForms",
                        "acceptanceCriteria": ["The eForms page loads."],
                    },
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    'Given("I open the application", async function () {});',
                    ["src/steps/application.steps.ts"],
                    ["features/smoke.feature", "src/steps/application.steps.ts"],
                    application_context={
                        "targetApplication": "eForms",
                        "userProvidedRequirements": [],
                    },
                    include_framework_context=True,
                    blueprint_only=True,
                )

        self.assertEqual(3, complete.await_count)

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
            "artifact_blueprints": [{
                "artifact_type": "step_definition",
                "path": "src/steps/eforms.steps.ts",
                "operation": "create",
                "purpose": "Implement the missing eForms navigation step.",
                "planned_steps": ["I select eForms"],
                "planned_methods": [],
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
            }],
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
        completion = ModelCompletion(
            content=json.dumps(implementation),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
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
                approved_blueprint=self._approved_blueprint(blueprint, "ZS0001"),
            ))

        self.assertEqual(1, complete.await_count)
        self.assertEqual(
            ["features/eforms.feature", "src/steps/eforms.steps.ts"],
            [artifact["path"] for artifact in result["artifacts"]],
        )
        self.assertIn(
            '"I open the application"',
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn(
            '"I select eForms"',
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertIn(
            "Do not select an existing source file as an artifact destination",
            complete.await_args_list[0].kwargs["user_prompt"],
        )
        self.assertEqual(
            "json_schema",
            complete.await_args_list[0].kwargs["response_format"]["type"],
        )

    async def test_named_user_interface_requirement_gets_one_clarification_recovery(self) -> None:
        blueprint = self._eforms_feature_blueprint(
            ["I select eForms"],
            [],
        )
        clarification = {
            "analysis": "The page element mapping is not confirmed.",
            "question": (
                "Please provide DOM/accessibility evidence for the eForms option "
                "and My Actions title."
            ),
            "artifacts": [],
        }
        implementation = {
            "analysis": "Proposed exact-name locators; the DOM mapping is unverified.",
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
            for response in (clarification, implementation)
        ]
        application_context = {
            "targetApplication": "eForms",
            "userProvidedRequirements": [{
                "name": "User-provided eForms navigation",
                "navigation_steps": ["Select eForms from My Applications."],
                "title_assertion": {
                    "expected_visible_text": "My Actions",
                    "dom_role": "not_confirmed",
                },
                "provenance": "user-provided",
            }],
        }
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=completions,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {**self.story, "id": "ZS0001", "title": "Open eForms"},
                (
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Existing application step definition."
                ),
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context=application_context,
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint, "ZS0001"),
            ))

        self.assertEqual(2, complete.await_count)
        self.assertIn(
            "src/steps/eforms.steps.ts",
            [artifact["path"] for artifact in result["artifacts"]],
        )
        self.assertIn(
            "mark its DOM mapping unverified",
            complete.await_args_list[0].kwargs["system_prompt"],
        )
        self.assertIn("Targeted correction", complete.await_args_list[1].kwargs["user_prompt"])
        self.assertIn("My Actions", complete.await_args_list[1].kwargs["user_prompt"])

    async def test_locator_question_without_named_user_signals_is_not_retried(self) -> None:
        blueprint = self._eforms_feature_blueprint(
            ["I select eForms"],
            [],
        )
        clarification = {
            "analysis": "The required locator is not evidenced.",
            "question": "Please provide DOM/accessibility evidence for this control.",
            "artifacts": [],
        }
        completion = ModelCompletion(
            content=json.dumps(clarification),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                self.story,
                (
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Existing application step definition."
                ),
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "eForms",
                    "userProvidedRequirements": [],
                },
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint),
            ))

        self.assertEqual([], result["artifacts"])
        self.assertEqual(clarification["question"], result["question"])
        complete.assert_awaited_once()

    async def test_locator_question_after_one_correction_stays_unstaged(self) -> None:
        blueprint = self._eforms_feature_blueprint(
            ["I select eForms"],
            [],
        )
        responses = [
            {
                "analysis": "The mapping is not evidenced.",
                "question": "Please provide DOM/accessibility evidence for the control.",
                "artifacts": [],
            },
            {
                "analysis": "The requested behavior is present, but no safe candidate was found.",
                "question": "Please provide the observed accessible role for the eForms option.",
                "artifacts": [],
            },
        ]
        completions = [
            ModelCompletion(
                content=json.dumps(response),
                profile="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
            )
            for response in responses
        ]
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            side_effect=completions,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {**self.story, "id": "ZS0001", "title": "Open eForms"},
                (
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Existing application step definition."
                ),
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "eForms",
                    "userProvidedRequirements": [{
                        "navigation_steps": ["Select eForms from My Applications."],
                        "title_assertion": {
                            "expected_visible_text": "My Actions",
                            "dom_role": "not_confirmed",
                        },
                    }],
                },
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint, "ZS0001"),
            ))

        self.assertEqual(2, complete.await_count)
        self.assertEqual([], result["artifacts"])
        self.assertEqual(responses[1]["question"], result["question"])

    async def test_repeated_selector_placeholder_returns_evidence_question(self) -> None:
        blueprint = self._eforms_feature_blueprint(
            ["I select eForms"],
            [],
        )
        implementation = {
            "analysis": "Added the missing eForms navigation step.",
            "question": None,
            "artifacts": [{
                "path": "src/steps/eforms.steps.ts",
                "purpose": "Implement the missing eForms navigation step.",
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
                "content": (
                    'When("I select eForms", async function () {\n'
                    "  // Replace with the actual selector for eForms.\n"
                    "});"
                ),
            }],
        }
        completion = ModelCompletion(
            content=json.dumps(implementation),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )

        def validate_candidate(**kwargs: Any) -> dict[str, object]:
            if kwargs.get("typescript_artifacts"):
                raise UnresolvedSelectorPlaceholderError(
                    "src/steps/eforms.steps.ts",
                    2,
                )
            return self._validate_feature(**kwargs)

        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete, patch(
            "oasis.mcps.generate.validate_gherkin_and_typescript",
            side_effect=validate_candidate,
        ):
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                self.story,
                (
                    "[step_definition: application | source: "
                    "src/steps/application.steps.ts]\n"
                    "Existing application step definition."
                ),
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "eForms",
                    "userProvidedRequirements": [],
                },
                include_framework_context=True,
                repair_feedback=(
                    "Generated TypeScript contains an unresolved selector placeholder "
                    "at src/steps/eforms.steps.ts:1; no artifacts were staged."
                ),
                approved_blueprint=self._approved_blueprint(blueprint),
            ))

        self.assertEqual([], result["artifacts"])
        self.assertIn("src/steps/eforms.steps.ts:2", result["question"])
        self.assertIn("DOM/accessibility evidence", result["question"])
        self.assertIn("Framework Guidance", result["question"])
        self.assertIn(
            "Never emit TODO or replace/update comments",
            complete.await_args.kwargs["system_prompt"],
        )
        complete.assert_awaited_once()

    async def test_implementation_receives_shared_flow_and_linked_page_evidence(self) -> None:
        steps = self.framework / "src" / "steps" / "application.steps.ts"
        steps.write_text(
            'import { Given } from "@cucumber/cucumber";\n'
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'Given("I open the application", async function () {\n'
            "  await new OneRpgPage().open();\n"
            "});\n",
            encoding="utf-8",
        )
        page = self.framework / "src" / "pages" / "OneRpgPage.ts"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {\n"
            "    await page.goto('/');\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        blueprint = {
            "analysis": "The existing application entry flow is reusable.",
            "question": None,
            "feature_content": (
                "Feature: eForms\n"
                "  Scenario: Open eForms\n"
                "    Given I open the application\n"
                "    When I select eForms"
            ),
            "evidence_paths": [
                "features/smoke.feature",
                "src/steps/application.steps.ts",
            ],
            "criteria_covered": ["AC1"],
            "artifact_blueprints": [{
                "artifact_type": "step_definition",
                "path": "src/steps/eforms.steps.ts",
                "operation": "create",
                "purpose": "Implement the missing eForms navigation step.",
                "planned_steps": ["I select eForms"],
                "planned_methods": [],
                "evidence_paths": [
                    "features/smoke.feature",
                    "src/steps/application.steps.ts",
                ],
                "criteria_covered": ["AC1"],
            }, {
                "artifact_type": "page_object",
                "path": "src/pages/OneRpgPage.ts",
                "operation": "update",
                "purpose": "Add the missing eForms page method.",
                "planned_steps": [],
                "planned_methods": ["selectEforms"],
                "evidence_paths": ["src/pages/OneRpgPage.ts"],
                "criteria_covered": ["AC1"],
            }],
        }
        implementation = {
            "analysis": "Added the eForms step and its page-object method.",
            "question": None,
            "artifacts": [
                {
                    "path": "src/steps/eforms.steps.ts",
                    "purpose": "Implement the missing eForms navigation step.",
                    "evidence_paths": [
                        "features/smoke.feature",
                        "src/pages/OneRpgPage.ts",
                        "src/steps/application.steps.ts",
                    ],
                    "criteria_covered": ["AC1"],
                    "content": (
                        'import { When } from "@cucumber/cucumber";\n'
                        'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
                        'When("I select eForms", async function () {\n'
                        "  await new OneRpgPage().selectEforms();\n"
                        "});"
                    ),
                },
                {
                    "path": "src/pages/OneRpgPage.ts",
                    "purpose": "Add the missing eForms page method.",
                    "evidence_paths": ["src/pages/OneRpgPage.ts"],
                    "criteria_covered": ["AC1"],
                    "content": (
                        "export class OneRpgPage {\n"
                        "  async open(): Promise<void> {\n"
                        "    await page.goto('/');\n"
                        "  }\n"
                        "  async selectEforms(): Promise<void> {}\n"
                        "}\n"
                    ),
                },
            ],
        }
        completion = ModelCompletion(
            content=json.dumps(implementation),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        context = (
            "[framework_file: features/smoke.feature | source: features/smoke.feature]\n"
            "Feature: Application smoke\n"
            "  Scenario: Open the application\n"
            "    Given I open the application\n\n"
            "[framework_file: src/steps/application.steps.ts | source: "
            "src/steps/application.steps.ts]\n"
            'import { Given } from "@cucumber/cucumber";\n'
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'Given("I open the application", async function () {\n'
            "  await new OneRpgPage().open();\n"
            "});\n\n"
            "[framework_file: OneRpgPage | source: src/pages/OneRpgPage.ts]\n"
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {\n"
            "    await page.goto('/');\n"
            "  }\n"
            "}"
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {
                    **self.story,
                    "id": "ZS0001",
                    "title": "Open eForms",
                },
                context,
                ["features/smoke.feature", "src/steps/application.steps.ts",
                 "src/pages/OneRpgPage.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts",
                 "src/pages"],
                application_context={"targetApplication": "eForms"},
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint, "ZS0001"),
            ))

        self.assertEqual(
            [
                "features/eforms.feature",
                "src/steps/eforms.steps.ts",
                "src/pages/OneRpgPage.ts",
            ],
            [artifact["path"] for artifact in result["artifacts"]],
        )
        implementation_prompt = complete.await_args_list[0].kwargs["user_prompt"]
        self.assertIn("features/smoke.feature", implementation_prompt)
        self.assertIn("src/pages/OneRpgPage.ts", implementation_prompt)
        self.assertIn("await page.goto('/')", implementation_prompt)
        self.assertIn("async open(): Promise<void>", implementation_prompt)
        self.assertIn("reuse its existing methods", implementation_prompt)
        self.assertIn("Approved implementation blueprints", implementation_prompt)

    async def test_blueprint_rejects_page_methods_that_already_exist(self) -> None:
        page = self.framework / "src" / "pages" / "OneRpgPage.ts"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {}\n"
            "}\n",
            encoding="utf-8",
        )
        blueprint = ArtifactBlueprintResponse.model_validate({
            "artifact_type": "page_object",
            "path": "src/pages/OneRpgPage.ts",
            "operation": "update",
            "purpose": "Update the existing page object.",
            "planned_steps": [],
            "planned_methods": ["open"],
            "evidence_paths": ["src/pages/OneRpgPage.ts"],
            "criteria_covered": ["AC1"],
        })

        with self.assertRaisesRegex(ValueError, "already exist: open"):
            _validate_artifact_blueprints(
                root=self.framework,
                blueprints=[blueprint],
                missing_steps=[],
                allowed_directories={"src/pages"},
                complete_sources={"src/pages/OneRpgPage.ts"},
                source_paths={"src/pages/OneRpgPage.ts"},
                criteria_ids={"AC1"},
                inventory={
                    "files": ["src/pages/OneRpgPage.ts"],
                    "methods": [{
                        "name": "open",
                        "path": "src/pages/OneRpgPage.ts",
                    }],
                },
            )

    async def test_partial_page_excerpt_cannot_be_an_existing_artifact_destination(self) -> None:
        steps = self.framework / "src" / "steps" / "application.steps.ts"
        steps.write_text(
            'import { Given } from "@cucumber/cucumber";\n'
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'Given("I open the application", async function () {\n'
            "  await new OneRpgPage().open();\n"
            "});\n",
            encoding="utf-8",
        )
        page = self.framework / "src" / "pages" / "OneRpgPage.ts"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {}\n"
            "  async openMyApplications(): Promise<void> {}\n"
            "}\n",
            encoding="utf-8",
        )
        responses = [
            {
                "analysis": "The existing entry flow can be reused.",
                "question": None,
                "feature_content": (
                    "Feature: eForms\n"
                    "  Scenario: Open eForms\n"
                    "    Given I open the application\n"
                    "    When I select eForms"
                ),
                "evidence_paths": [
                    "features/smoke.feature",
                    "src/steps/application.steps.ts",
                ],
                "criteria_covered": ["AC1"],
                "artifact_blueprints": [{
                    "artifact_type": "page_object",
                    "path": "src/pages/OneRpgPage.ts",
                    "operation": "update",
                    "purpose": "Add the missing eForms page behavior.",
                    "planned_steps": [],
                    "planned_methods": ["selectEforms"],
                    "evidence_paths": ["src/pages/OneRpgPage.ts"],
                    "criteria_covered": ["AC1"],
                }],
            },
            {
                "analysis": "Added the missing definition to the shared page object.",
                "question": None,
                "artifacts": [{
                    "path": "src/pages/OneRpgPage.ts",
                    "purpose": "Implement the missing eForms navigation step.",
                    "evidence_paths": ["src/pages/OneRpgPage.ts"],
                    "criteria_covered": ["AC1"],
                    "content": 'When("I select eForms", async function () {});',
                }],
            },
        ]
        implementation_completion = ModelCompletion(
            content=json.dumps(responses[1]),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        context = (
            "[framework_file: smoke | source: features/smoke.feature]\n"
            "Feature: Application smoke\n"
            "  Scenario: Open the application\n"
            "    Given I open the application\n\n"
            "[framework_file: application | source: src/steps/application.steps.ts]\n"
            'import { Given } from "@cucumber/cucumber";\n'
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'Given("I open the application", async function () {\n'
            "  await new OneRpgPage().open();\n"
            "});\n\n"
            "[framework_excerpt: OneRpgPage | source: src/pages/OneRpgPage.ts]\n"
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {}\n"
            "}"
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=implementation_completion,
        ):
            with self.assertRaisesRegex(ValueError, "was not retrieved in full"):
                await propose_test_artifacts(
                    str(self.framework),
                    {
                        **self.story,
                        "id": "ZS0001",
                        "title": "Open eForms",
                    },
                    context,
                    [
                        "features/smoke.feature",
                        "src/steps/application.steps.ts",
                        "src/pages/OneRpgPage.ts",
                    ],
                    ["features", "src/steps", "src/pages"],
                    application_context={"targetApplication": "eForms"},
                    include_framework_context=True,
                    approved_blueprint=self._approved_blueprint(responses[0], "ZS0001"),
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
            "artifact_blueprints": [{
                "artifact_type": "step_definition",
                "path": "src/steps/rpg-social.steps.ts",
                "operation": "create",
                "purpose": "Implement the missing heading visibility step.",
                "planned_steps": [step],
                "planned_methods": [],
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
            }],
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
        completion = ModelCompletion(
            content=json.dumps(implementation),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete:
            result = json.loads(await propose_test_artifacts(
                str(self.framework),
                {
                    **self.story,
                    "id": "ZS0001",
                    "title": "Open RPG Social",
                },
                "[framework_file: application | source: "
                "src/steps/application.steps.ts]\n"
                'Given("I open the application", async function () {});',
                ["src/steps/application.steps.ts"],
                ["features/smoke.feature", "src/steps/application.steps.ts"],
                application_context={
                    "targetApplication": "One RPG",
                    "userProvidedRequirements": [],
                },
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint, "ZS0001"),
            ))

        self.assertEqual(1, complete.await_count)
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
            "artifact_blueprints": [{
                "artifact_type": "step_definition",
                "path": "src/steps/application.steps.ts",
                "operation": "update",
                "purpose": "Add the missing eForms navigation step to the shared file.",
                "planned_steps": ["I select eForms"],
                "planned_methods": [],
                "evidence_paths": ["src/steps/application.steps.ts"],
                "criteria_covered": ["AC1"],
            }],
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
        completion = ModelCompletion(
            content=json.dumps(implementation),
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        with patch(
            "oasis.mcps.generate.model_router.complete",
            new_callable=AsyncMock,
            return_value=completion,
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
                "[framework_file: application | source: "
                "src/steps/application.steps.ts]\n"
                'Given("I open the application", async function () {});',
                ["src/steps/application.steps.ts"],
                ["features", "src/steps"],
                application_context={"targetApplication": "eForms"},
                include_framework_context=True,
                approved_blueprint=self._approved_blueprint(blueprint, "ZS0001"),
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
                    blueprint_only=True,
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
                    blueprint_only=True,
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

    async def test_update_mcp_adds_scenario_to_unmarked_feature_additively(self) -> None:
        feature_directory = self.framework / "features"
        feature_directory.mkdir(exist_ok=True)
        target = feature_directory / "existing.feature"
        original = (
            "Feature: Existing module\n"
            "  Scenario: Existing flow\n"
            "    Given I open the application\n"
        )
        target.write_text(original, encoding="utf-8")
        proposed = (
            "Feature: Existing module\n"
            "  Scenario: Existing flow\n"
            "    Given I open the application\n"
            "  Scenario: Updated story flow\n"
            "    Given I open the application"
        )
        generated = ModelCompletion(
            content=proposed,
            profile="ollama-local",
            model="ollama_chat/qwen2.5-coder:7b",
        )
        context = (
            "[feature: existing module | source: features/existing.feature]\n"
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

        self.assertEqual(proposed + "\n", result["artifactContent"])
        self.assertNotIn("# <oasis-generated>", result["artifactContent"])
        self.assertIn(
            "Complete existing user-authored feature file",
            complete.await_args.kwargs["user_prompt"],
        )
        self.assertIn(original, complete.await_args.kwargs["user_prompt"])


if __name__ == "__main__":
    unittest.main()
