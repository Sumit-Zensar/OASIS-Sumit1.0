from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from oasis.desktop import run


class DesktopLauncherTests(unittest.TestCase):
    def test_missing_optional_webview_dependency_is_reported(self) -> None:
        with patch.dict(sys.modules, {"webview": None}):
            with self.assertRaisesRegex(RuntimeError, "requires the optional dependency"):
                run()


if __name__ == "__main__":
    unittest.main()
