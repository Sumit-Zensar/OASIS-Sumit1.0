from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from oasis.framework_analysis import (
    analyze_framework,
    extract_relevant_class_excerpt,
    extract_relevant_step_excerpt,
    validate_proposed_artifacts,
)
from oasis.generation_review import stage_generation


class FrameworkAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        (self.root / "features").mkdir()
        (self.root / "src" / "pages").mkdir(parents=True)
        (self.root / "src" / "steps").mkdir(parents=True)
        (self.root / "src" / "support").mkdir(parents=True)
        (self.root / "features" / "smoke.feature").write_text(
            "Feature: Existing\n"
            "  Scenario: Open\n"
            "    Given I open the application\n",
            encoding="utf-8",
        )
        (self.root / "src" / "pages" / "OneRpgPage.ts").write_text(
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {\n"
            "    await this.waitUntilReady();\n"
            "  }\n"
            "  async waitUntilReady(): Promise<void> {}\n"
            "}\n",
            encoding="utf-8",
        )
        (self.root / "src" / "steps" / "application.steps.ts").write_text(
            'import { Given } from "@cucumber/cucumber";\n'
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'Given("I open the application", async function () {\n'
            "  await new OneRpgPage().open();\n"
            "});\n",
            encoding="utf-8",
        )
        (self.root / "src" / "support" / "config.ts").write_text(
            "export function loadTestConfig() {\n"
            "  return {};\n"
            "}\n",
            encoding="utf-8",
        )
        (self.root / "src" / "support" / "hooks.ts").write_text(
            'import { Before } from "@cucumber/cucumber";\n'
            'import { loadTestConfig } from "./config.js";\n'
            "Before(async function () {\n"
            "  loadTestConfig();\n"
            "});\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_inventory_links_existing_step_to_page_object_and_internal_method(self) -> None:
        inventory = analyze_framework(str(self.root))

        self.assertTrue(inventory["analysisComplete"], inventory["analysisErrors"])
        self.assertIn(
            {
                "from": "I open the application [src/steps/application.steps.ts:3]",
                "to": "OneRpgPage.open [src/pages/OneRpgPage.ts]",
            },
            inventory["callHierarchy"],
        )
        self.assertIn(
            {
                "from": "Before hook [src/support/hooks.ts:3]",
                "to": "loadTestConfig() [src/support/config.ts]",
            },
            inventory["callHierarchy"],
        )
        self.assertIn(
            {
                "from": "OneRpgPage.open [src/pages/OneRpgPage.ts]",
                "to": "OneRpgPage.waitUntilReady [src/pages/OneRpgPage.ts]",
            },
            inventory["callHierarchy"],
        )

    def test_extract_relevant_step_excerpt_excludes_unrelated_steps_and_imports(self) -> None:
        step_file = self.root / "src" / "steps" / "tsc-portal.steps.ts"
        step_file.write_text(
            'import { When, Then } from "@cucumber/cucumber";\n'
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'import { TscPortalPage } from "../pages/TscPortalPage.js";\n'
            'import { TestWorld } from "../support/world.js";\n'
            'When("I open the My Applications dropdown", async function (this: TestWorld) {\n'
            "  await new OneRpgPage(this.getPage(), this.getContext()).openMyApplications();\n"
            "});\n"
            'Then("the TSC Portal page is ready", async function (this: TestWorld) {\n'
            "  await new TscPortalPage(this.getPage()).expectHomePageLoaded();\n"
            "});\n",
            encoding="utf-8",
        )

        excerpt = extract_relevant_step_excerpt(
            str(self.root),
            "src/steps/tsc-portal.steps.ts",
            {"I open the My Applications dropdown"},
        )

        self.assertIn("When", excerpt)
        self.assertIn("OneRpgPage", excerpt)
        self.assertIn("TestWorld", excerpt)
        self.assertNotIn("TscPortalPage", excerpt)
        self.assertNotIn("TSC Portal page is ready", excerpt)

    def test_story_excerpt_keeps_only_shared_and_requested_page_methods(self) -> None:
        page_source = (
            'import { Page } from "playwright";\n'
            "export class OneRpgPage {\n"
            "  constructor(private readonly page: Page) {}\n"
            "  async open(): Promise<void> {\n"
            "    await this.page.goto(getTestConfig().baseURL);\n"
            "  }\n"
            "  async openMyApplications(): Promise<void> {\n"
            "    await this.page.getByRole(\"link\", { name: /^My Applications/ }).click();\n"
            "  }\n"
            "  async openPercipio(): Promise<void> {\n"
            "    await this.page.getByRole(\"link\", { name: \"Percipio\" }).click();\n"
            "  }\n"
            "}\n"
        )
        page_path = self.root / "src" / "pages" / "OneRpgPage.ts"
        page_path.write_text(page_source, encoding="utf-8")

        excerpt = extract_relevant_class_excerpt(
            str(self.root),
            "src/pages/OneRpgPage.ts",
            "OneRpgPage",
            ["My Applications", "eForms"],
        )

        self.assertIn("async open():", excerpt)
        self.assertIn("async openMyApplications():", excerpt)
        self.assertNotIn("openPercipio", excerpt)
        self.assertNotIn("Percipio", excerpt)

    def test_proposed_duplicate_step_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "already exists"):
            validate_proposed_artifacts(
                str(self.root),
                [{
                    "path": "src/steps/new.steps.ts",
                    "content": (
                        'Given("I open the application", async function () {\n'
                        "  await new OneRpgPage().open();\n"
                        "});\n"
                    ),
                }],
            )

    def test_proposed_step_cannot_call_an_unknown_page_object_method(self) -> None:
        with self.assertRaisesRegex(ValueError, "calls missing method"):
            validate_proposed_artifacts(
                str(self.root),
                [{
                    "path": "src/steps/new.steps.ts",
                    "content": (
                        'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
                        'Given("I call the unknown page action", async function () {\n'
                        "  await new OneRpgPage().createCharacter();\n"
                        "});\n"
                    ),
                }],
            )

    def test_proposed_duplicate_method_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate methods"):
            validate_proposed_artifacts(
                str(self.root),
                [{
                    "path": "src/pages/OneRpgPage.ts",
                    "content": (
                        "export class OneRpgPage {\n"
                        "  async open(): Promise<void> {}\n"
                        "  async open(): Promise<void> {}\n"
                        "  async waitUntilReady(): Promise<void> {}\n"
                        "}\n"
                    ),
                }],
            )

    def test_existing_page_object_methods_must_be_preserved(self) -> None:
        with self.assertRaisesRegex(ValueError, "removes existing"):
            validate_proposed_artifacts(
                str(self.root),
                [{
                    "path": "src/pages/OneRpgPage.ts",
                    "content": (
                        "export class OneRpgPage {\n"
                        "  async open(): Promise<void> {}\n"
                        "}\n"
                    ),
                }],
            )

    def test_nested_existing_source_directory_is_accepted_for_review(self) -> None:
        nested_steps = self.root / "src" / "steps" / "shared"
        nested_steps.mkdir()
        (nested_steps / "common.steps.ts").write_text(
            'Then("the page is ready", async function () {});\n',
            encoding="utf-8",
        )
        review = stage_generation(
            framework_path=str(self.root),
            artifacts=[{
                "path": "src/steps/shared/generated.steps.ts",
                "purpose": "Add the missing step to an existing nested source folder.",
                "evidencePaths": ["src/steps/application.steps.ts"],
                "content": 'Then("the page is ready", async function () {});\n',
            }],
            source_paths=["src/steps/application.steps.ts"],
            destination_paths=["src/steps/shared/common.steps.ts"],
        )
        self.assertEqual(
            "src/steps/shared/generated.steps.ts",
            review["artifacts"][0]["path"],
        )


if __name__ == "__main__":
    unittest.main()
