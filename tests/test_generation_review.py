from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from oasis.generation_review import (
    approve_generation_file,
    skip_generation_file,
    stage_generation,
)


class GenerationReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        (self.root / "features").mkdir()
        steps = self.root / "src" / "steps"
        steps.mkdir(parents=True)
        (steps / "application.steps.ts").write_text(
            'Given("I open the application", async function () {});',
            encoding="utf-8",
        )
        self.source_paths = ["src/steps/application.steps.ts"]
        self.destination_paths = [
            "features",
            "src/steps",
        ]

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def _stage_new_file(self) -> tuple[str, str, Path]:
        path = self.root / "features" / "rpg-101.feature"
        review = stage_generation(
            framework_path=str(self.root),
            artifacts=[{
                "path": "features/rpg-101.feature",
                "purpose": "Cover the supplied story with the existing application step.",
                "evidencePaths": self.source_paths,
                "content": "# <oasis-generated>\nFeature: Application\n",
            }],
            source_paths=self.source_paths,
            destination_paths=self.destination_paths,
        )
        artifact = review["artifacts"][0]
        return review["proposalId"], artifact["fileId"], path

    def test_generated_file_is_not_written_until_its_approval(self) -> None:
        proposal_id, file_id, path = self._stage_new_file()

        self.assertFalse(path.exists())
        result = approve_generation_file(proposal_id, file_id)

        self.assertEqual("approved", result["status"])
        self.assertTrue(path.is_file())
        self.assertIn("Feature: Application", path.read_text(encoding="utf-8"))

    def test_skipping_a_file_never_writes_it(self) -> None:
        proposal_id, file_id, path = self._stage_new_file()

        result = skip_generation_file(proposal_id, file_id)

        self.assertEqual("skipped", result["status"])
        self.assertFalse(path.exists())

    def test_approval_rejects_a_file_changed_after_review(self) -> None:
        target = self.root / "src" / "steps" / "application.steps.ts"
        review = stage_generation(
            framework_path=str(self.root),
            artifacts=[{
                "path": "src/steps/application.steps.ts",
                "purpose": "Add the requested step to the existing step file.",
                "evidencePaths": self.source_paths,
                "content": 'Given("I open the application", async function () {});\n',
            }],
            source_paths=self.source_paths,
            destination_paths=self.destination_paths,
        )
        original = target.read_text(encoding="utf-8")
        target.write_text(original + "\n// changed after review\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "changed after review"):
            approve_generation_file(review["proposalId"], review["artifacts"][0]["fileId"])

    def test_existing_file_proposal_cannot_replace_user_authored_content(self) -> None:
        target = self.root / "src" / "steps" / "application.steps.ts"
        target.write_text(
            'Given("I open the application", async function () {});\n'
            "// user-owned helper\n",
            encoding="utf-8",
        )

        with self.assertRaisesRegex(ValueError, "removes or changes"):
            stage_generation(
                framework_path=str(self.root),
                artifacts=[{
                    "path": "src/steps/application.steps.ts",
                    "purpose": "Update the existing step file.",
                    "evidencePaths": self.source_paths,
                    "content": (
                        'Given("I open the application", async function () {});\n'
                        "// rewritten helper\n"
                    ),
                }],
                source_paths=self.source_paths,
                destination_paths=self.destination_paths,
            )

    def test_existing_generated_section_can_change_without_touching_surrounding_content(self) -> None:
        target = self.root / "features" / "smoke.feature"
        prefix = "Feature: User-owned feature\n"
        suffix = "# user-owned notes\n"
        original = (
            prefix
            + "# <oasis-generated>\n"
            + "Feature: Old generated name\n"
            + "# </oasis-generated>\n"
            + suffix
        )
        target.write_text(original, encoding="utf-8")
        evidence_paths = self.source_paths + ["features/smoke.feature"]
        review = stage_generation(
            framework_path=str(self.root),
            artifacts=[{
                "path": "features/smoke.feature",
                "purpose": "Update the generated story section.",
                "evidencePaths": evidence_paths,
                "content": (
                    prefix
                    + "# <oasis-generated>\n"
                    + "Feature: Updated generated name\n"
                    + "# </oasis-generated>\n"
                    + suffix
                ),
            }],
            source_paths=evidence_paths,
            destination_paths=self.destination_paths,
        )

        approve_generation_file(
            review["proposalId"],
            review["artifacts"][0]["fileId"],
        )

        updated = target.read_text(encoding="utf-8")
        self.assertTrue(updated.startswith(prefix))
        self.assertTrue(updated.endswith(suffix))
        self.assertIn("Feature: Updated generated name", updated)


if __name__ == "__main__":
    unittest.main()
