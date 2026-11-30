from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from oasis.framework import framework_artifact_type, resolve_framework_directory

BROWSE_EXCLUDED_DIRECTORIES = {
    ".git",
    ".venv",
    "appdata",
    "application data",
    "build",
    "cache",
    "cookies",
    "dist",
    "local settings",
    "node_modules",
    "recent",
    "reports",
    "sendto",
    "system volume information",
}


def _node_executable() -> str:
    executable = shutil.which("node")
    if executable:
        return executable

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        programs = Path(local_app_data) / "Programs"
        candidates = [
            path
            for path in programs.glob("node-v*-win-x64/node.exe")
            if path.is_file()
        ]
        if candidates:
            return str(max(candidates, key=lambda path: path.stat().st_mtime))
    return "node"


def framework_browse_root() -> Path:
    root = Path.home().resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Framework browse root is not a directory: {root}")
    return root


def list_framework_directories(path: str | None = None) -> dict[str, Any]:
    root = framework_browse_root()
    current = Path(path).expanduser().resolve(strict=True) if path else root
    if not current.is_dir():
        raise ValueError(f"Directory does not exist: {current}")
    if not current.is_relative_to(root):
        raise ValueError(f"Browse outside the user folder is not allowed: {root}")

    directories: list[dict[str, Any]] = []
    for candidate in current.iterdir():
        if (
            not candidate.is_dir()
            or candidate.is_symlink()
            or candidate.name.startswith(".")
            or candidate.name.lower() in BROWSE_EXCLUDED_DIRECTORIES
        ):
            continue
        directories.append({
            "name": candidate.name,
            "path": str(candidate),
        })
    directories.sort(key=lambda item: item["name"].casefold())
    return {
        "rootPath": str(root),
        "currentPath": str(current),
        "parentPath": str(current.parent) if current != root else None,
        "isFramework": any(
            (current / marker).is_file() if marker != "features" else (current / marker).is_dir()
            for marker in ("package.json", "pyproject.toml", "features")
        ),
        "directories": directories,
    }


def list_framework_features(framework_path: str) -> dict[str, Any]:
    root = resolve_framework_directory(framework_path)
    features_root = root / "features"
    features: list[str] = []
    if features_root.is_dir() and not features_root.is_symlink():
        for current, directories, filenames in os.walk(
            features_root,
            topdown=True,
            followlinks=False,
        ):
            current_path = Path(current)
            directories[:] = [
                name for name in directories
                if name.lower() not in BROWSE_EXCLUDED_DIRECTORIES
                and not name.startswith(".")
                and not (current_path / name).is_symlink()
            ]
            for filename in filenames:
                candidate = current_path / filename
                if (
                    candidate.suffix.lower() != ".feature"
                    or candidate.is_symlink()
                    or not candidate.is_file()
                ):
                    continue
                resolved = candidate.resolve(strict=True)
                if resolved.is_relative_to(root):
                    features.append(resolved.relative_to(root).as_posix())

    runner = None
    if framework_artifact_type(root) == "playwright-cucumber":
        runner = {
            "executable": _node_executable(),
            "args": [
                "--import",
                "tsx",
                "./node_modules/@cucumber/cucumber/bin/cucumber.js",
            ],
        }
    return {
        "frameworkPath": str(root),
        "runner": runner,
        "features": sorted(set(features), key=str.casefold),
    }
