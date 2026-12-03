from __future__ import annotations

import unittest

from oasis.generation_validation import validate_gherkin_and_typescript


class GenerationValidationTests(unittest.TestCase):
    def test_explicit_selector_placeholder_blocks_generated_typescript(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            r"unresolved selector placeholder at src/steps/eforms\.steps\.ts:1",
        ):
            validate_gherkin_and_typescript(
                framework_path=".",
                feature_content=(
                    "Feature: eForms\n"
                    "  Scenario: Open eForms\n"
                    "    When I select eForms\n"
                ),
                definitions=[],
                typescript_artifacts=[
                    {
                        "path": "src/steps/eforms.steps.ts",
                        "content": (
                            "// Replace the selector below with the actual selector "
                            "for the eForms option.\n"
                            "const option = page.locator('text=eForms');\n"
                        ),
                    },
                ],
            )


if __name__ == "__main__":
    unittest.main()
