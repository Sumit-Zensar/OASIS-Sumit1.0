from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oasis.framework import (
    default_artifact_path,
    framework_artifact_type,
    model_feature_file,
    model_test_file,
    replace_generated_block,
    replace_generated_feature_block,
    resolve_framework_file,
)


class FrameworkTests(unittest.TestCase):
    def test_artifact_path_cannot_escape_framework_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            with self.assertRaisesRegex(ValueError, "stay inside"):
                resolve_framework_file(root, "..\\outside.py")

    def test_update_preserves_user_code_outside_generated_section(self) -> None:
        story = {
            "id": "RPG-101",
            "title": "Create character",
            "acceptanceCriteria": ["Name is required."],
        }
        source = (
            "import pytest\n\n"
            "# user setup\n"
            "# <oasis-generated>\nold generated content\n# </oasis-generated>\n"
            "# user teardown\n"
        )

        updated = replace_generated_block(source, story)

        self.assertIn("# user setup", updated)
        self.assertIn("# user teardown", updated)
        self.assertIn("Name is required.", updated)
        self.assertNotIn("old generated content", updated)

    def test_update_rejects_artifact_without_markers(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing a valid"):
            replace_generated_block("user-owned file", {})

    def test_model_test_file_requires_test_functions_only(self) -> None:
        generated = model_test_file("```python\ndef test_character_creation():\n    assert True\n```")
        self.assertIn("def test_character_creation", generated)

        with self.assertRaisesRegex(ValueError, "only pytest functions"):
            model_test_file("import os\n\ndef test_character_creation():\n    assert True")

    def test_detects_cucumber_framework_and_uses_feature_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "package.json").write_text(
                '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
                encoding="utf-8",
            )
            features = root / "features"
            features.mkdir()
            (features / "percipio.feature").write_text("Feature: Percipio\n", encoding="utf-8")
            (features / "tsc-portal.feature").write_text("Feature: TSC Portal\n", encoding="utf-8")
            story = {"id": "ZS0001", "title": "Open eForms"}

            self.assertEqual("playwright-cucumber", framework_artifact_type(root))
            self.assertEqual(
                "features/eforms.feature",
                default_artifact_path(root, story, {"targetApplication": "eForms"}),
            )

    def test_feature_path_requires_an_observed_kebab_case_convention(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "package.json").write_text(
                '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
                encoding="utf-8",
            )
            features = root / "features"
            features.mkdir()
            (features / "SmokeTest.feature").write_text("Feature: Smoke\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "lowercase kebab-case"):
                default_artifact_path(
                    root,
                    {"id": "ZS0001", "title": "Open eForms"},
                    {"targetApplication": "eForms"},
                )

    def test_feature_generation_rejects_undefined_steps_and_preserves_owned_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            steps = root / "src" / "steps"
            steps.mkdir(parents=True)
            (steps / "application.steps.ts").write_text(
                'Given("I open the application", async function () {});',
                encoding="utf-8",
            )
            with patch("oasis.generation_validation.validate_gherkin_and_typescript"):
                generated = model_feature_file(
                    "Feature: Site smoke\n  Scenario: Open the site\n"
                    "    Given I open the application",
                    root,
                )

                with self.assertRaisesRegex(ValueError, "no matching framework definitions"):
                    model_feature_file(
                        "Feature: Character\n  Scenario: Create character\n"
                        "    When I create a character",
                        root,
                    )

            original = (
                "Feature: User-owned feature\n"
                "# <oasis-generated>\nold feature\n# </oasis-generated>\n"
                "# user-owned notes\n"
            )
            updated = replace_generated_feature_block(original, generated)
            self.assertIn("Feature: User-owned feature", updated)
            self.assertIn("Feature: Site smoke", updated)
            self.assertIn("# user-owned notes", updated)
            self.assertNotIn("old feature", updated)

    def test_feature_generation_finds_nested_existing_step_definitions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            nested_steps = root / "src" / "steps" / "shared"
            nested_steps.mkdir(parents=True)
            (nested_steps / "common.steps.ts").write_text(
                'Given("I use the shared step", async function () {});',
                encoding="utf-8",
            )

            with patch("oasis.generation_validation.validate_gherkin_and_typescript"):
                generated = model_feature_file(
                    "Feature: Shared step\n"
                    "  Scenario: Reuse the step\n"
                    "    Given I use the shared step",
                    root,
                )

            self.assertIn("Given I use the shared step", generated)


if __name__ == "__main__":
    unittest.main()
