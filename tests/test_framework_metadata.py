from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oasis.framework_metadata import (
    framework_metadata_path,
    load_framework_metadata,
    refresh_framework_metadata,
)


class FrameworkMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name) / "RPGAutomation"
        self.metadata_directory = Path(self.temporary_directory.name) / "metadata"
        (self.root / "features").mkdir(parents=True)
        (self.root / "src" / "pages").mkdir(parents=True)
        (self.root / "src" / "steps").mkdir(parents=True)
        (self.root / "src" / "support").mkdir(parents=True)
        (self.root / "package.json").write_text(
            json.dumps({
                "name": "rpg-automation",
                "type": "module",
                "scripts": {"test": "node cucumber.js"},
                "devDependencies": {
                    "@cucumber/cucumber": "^11.0.0",
                    "playwright": "^1.0.0",
                },
            }),
            encoding="utf-8",
        )
        (self.root / "cucumber.mjs").write_text(
            "export default {\n"
            '  paths: ["features/**/*.feature"],\n'
            '  import: ["src/support/**/*.ts", "src/steps/**/*.ts"],\n'
            '  format: ["progress"]\n'
            "};\n",
            encoding="utf-8",
        )
        (self.root / "tsconfig.json").write_text(
            '{"compilerOptions":{"strict":true},"include":["src/**/*.ts"]}',
            encoding="utf-8",
        )
        (self.root / "features" / "smoke.feature").write_text(
            "Feature: RPG smoke\n"
            "  @smoke\n"
            "  Scenario: Open the application\n"
            "    Given I open the application\n",
            encoding="utf-8",
        )
        (self.root / "src" / "pages" / "OneRpgPage.ts").write_text(
            "export class OneRpgPage {\n"
            "  async open(): Promise<void> {}\n"
            "}\n",
            encoding="utf-8",
        )
        (self.root / "src" / "steps" / "application.steps.ts").write_text(
            'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
            'Given("I open the application", async function () {\n'
            "  await new OneRpgPage().open();\n"
            "});\n",
            encoding="utf-8",
        )
        (self.root / "src" / "support" / "config.ts").write_text(
            "export function getTestConfig() {\n"
            "  return process.env.BASE_URL;\n"
            "}\n",
            encoding="utf-8",
        )
        (self.root / "src" / "support" / "hooks.ts").write_text(
            'import { Before } from "@cucumber/cucumber";\n'
            'import { getTestConfig } from "./config.js";\n'
            "Before(() => {\n"
            "  getTestConfig();\n"
            "});\n",
            encoding="utf-8",
        )
        (self.root / ".env").write_text(
            "API_TOKEN=private-token-value\n",
            encoding="utf-8",
        )
        self.metadata_environment = patch.dict(os.environ, {
            "OASIS_FRAMEWORK_METADATA_DIR": str(self.metadata_directory),
        })
        self.metadata_environment.start()

    def tearDown(self) -> None:
        self.metadata_environment.stop()
        self.temporary_directory.cleanup()

    def test_metadata_persists_runner_features_calls_and_framework_symbols(self) -> None:
        metadata = refresh_framework_metadata(self.root)
        loaded = load_framework_metadata(self.root)

        self.assertTrue(metadata["analysisComplete"])
        self.assertEqual(metadata, loaded)
        self.assertTrue(framework_metadata_path(self.root).is_file())
        self.assertEqual("playwright-cucumber", metadata["frameworkType"])
        self.assertEqual(
            "node cucumber.js",
            metadata["runner"]["package"]["scripts"]["test"],
        )
        self.assertEqual(
            ["features/**/*.feature"],
            metadata["runner"]["cucumber"]["settings"]["paths"],
        )
        self.assertEqual(
            ["BASE_URL"],
            metadata["runner"]["environmentVariables"],
        )
        self.assertEqual("Open the application", metadata["testCases"][0]["name"])
        self.assertEqual(
            ["open"],
            metadata["pageObjects"][0]["methods"],
        )
        self.assertTrue(metadata["hooks"])
        self.assertTrue(metadata["callHierarchy"])
        self.assertNotIn(".env", metadata["inventory"]["files"])
        self.assertNotIn(
            "private-token-value",
            framework_metadata_path(self.root).read_text(encoding="utf-8"),
        )

    def test_refresh_updates_snapshot_when_allowlisted_framework_changes(self) -> None:
        first = refresh_framework_metadata(self.root)
        feature_path = self.root / "features" / "smoke.feature"
        feature_path.write_text(
            feature_path.read_text(encoding="utf-8")
            + "  Scenario: Second case\n"
            + "    Given I open the application\n",
            encoding="utf-8",
        )

        second = refresh_framework_metadata(self.root)

        self.assertNotEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(2, len(second["testCases"]))


if __name__ == "__main__":
    unittest.main()
