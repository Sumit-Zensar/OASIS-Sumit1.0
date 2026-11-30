from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oasis.framework_browser import (
    _node_executable,
    list_framework_directories,
    list_framework_features,
)


class FrameworkBrowserTests(unittest.TestCase):
    def test_folder_browser_stays_within_user_root_and_hides_runtime_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            (root / "RPGAutomation").mkdir()
            (root / "node_modules").mkdir()
            (root / ".hidden").mkdir()

            with patch("oasis.framework_browser.framework_browse_root", return_value=root):
                result = list_framework_directories(str(root))

                self.assertEqual(["RPGAutomation"], [item["name"] for item in result["directories"]])
                with self.assertRaisesRegex(ValueError, "Browse outside"):
                    list_framework_directories(str(root.parent))

    def test_feature_listing_recurses_and_returns_runner_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "package.json").write_text(
                '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
                encoding="utf-8",
            )
            (root / "features" / "nested").mkdir(parents=True)
            (root / "features" / ".private").mkdir()
            (root / "features" / "reports").mkdir()
            (root / "features" / "smoke.feature").write_text("Feature: Smoke", encoding="utf-8")
            (root / "features" / "nested" / "portal.feature").write_text(
                "Feature: Portal",
                encoding="utf-8",
            )
            (root / "features" / ".private" / "ignored.feature").write_text(
                "Feature: Private",
                encoding="utf-8",
            )
            (root / "features" / "reports" / "ignored.feature").write_text(
                "Feature: Report",
                encoding="utf-8",
            )

            with patch("oasis.framework_browser.shutil.which", return_value="node"):
                result = list_framework_features(str(root))

            self.assertEqual(
                ["features/nested/portal.feature", "features/smoke.feature"],
                result["features"],
            )
            self.assertEqual("node", result["runner"]["executable"])
            self.assertEqual(
                [
                    "--import",
                    "tsx",
                    "./node_modules/@cucumber/cucumber/bin/cucumber.js",
                ],
                result["runner"]["args"],
            )

    def test_runner_finds_user_local_node_when_node_is_not_on_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            local_app_data = Path(temporary_directory)
            node = local_app_data / "Programs" / "node-v20.0.0-win-x64" / "node.exe"
            node.parent.mkdir(parents=True)
            node.write_bytes(b"")

            with (
                patch("oasis.framework_browser.shutil.which", return_value=None),
                patch.dict("os.environ", {"LOCALAPPDATA": str(local_app_data)}),
            ):
                self.assertEqual(str(node), _node_executable())


if __name__ == "__main__":
    unittest.main()
