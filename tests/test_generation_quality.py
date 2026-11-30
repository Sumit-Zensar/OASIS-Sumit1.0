from __future__ import annotations

import unittest

from oasis.generation_quality import evaluate_generation_quality


class GenerationQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.story = {
            "acceptanceCriteria": [
                "The eForms home page loads.",
                "The Zensar eForm image is visible.",
            ],
        }
        self.artifacts = [{
            "path": "features/eforms.feature",
            "evidencePaths": ["features/tsc-portal.feature"],
            "criteriaCovered": ["AC1", "AC2"],
        }]
        self.framework_analysis = {
            "metadataComplete": True,
            "duplicateClasses": [],
            "duplicateMethods": [],
            "duplicateFunctions": [],
            "duplicateSteps": [],
            "unresolvedCalls": [],
        }
        self.arguments = {
            "story": self.story,
            "artifacts": self.artifacts,
            "source_paths": ["features/tsc-portal.feature"],
            "destination_paths": ["features"],
            "framework_analysis": self.framework_analysis,
        }

    def test_quality_report_requires_criteria_and_framework_evidence(self) -> None:
        report = evaluate_generation_quality(**self.arguments)

        self.assertEqual("passed", report["status"])
        self.assertEqual(2, report["acceptanceCriteria"]["covered"])
        self.assertTrue(all(check["passed"] for check in report["checks"]))

    def test_uncovered_criteria_block_staging(self) -> None:
        self.artifacts[0]["criteriaCovered"] = ["AC1"]

        with self.assertRaisesRegex(ValueError, "Uncovered acceptance criteria: AC2"):
            evaluate_generation_quality(**self.arguments)

    def test_unretrieved_evidence_blocks_staging(self) -> None:
        self.artifacts[0]["evidencePaths"] = ["features/not-retrieved.feature"]

        with self.assertRaisesRegex(ValueError, "Unretrieved evidence cited"):
            evaluate_generation_quality(**self.arguments)

    def test_incomplete_framework_analysis_blocks_staging(self) -> None:
        self.framework_analysis["metadataComplete"] = False

        with self.assertRaisesRegex(ValueError, "framework metadata is incomplete"):
            evaluate_generation_quality(**self.arguments)


if __name__ == "__main__":
    unittest.main()
