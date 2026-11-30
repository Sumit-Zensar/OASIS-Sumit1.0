from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from oasis.framework import (
    framework_artifact_type,
    resolve_framework_directory,
    resolve_framework_file,
)
from oasis.framework_analysis import analyze_framework
from oasis.stories import project_root

METADATA_SCHEMA_VERSION = 1
MAX_CONFIG_BYTES = 256 * 1024
SENSITIVE_SETTING = re.compile(
    r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"authorization|cookie)\b\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
CUCUMBER_ARRAY_PATTERN = re.compile(
    r"""(['"`])([^'"`]*)\1"""
)
ENVIRONMENT_VARIABLE_PATTERN = re.compile(r"\bprocess\.env\.([A-Za-z_]\w*)")


def _metadata_directory() -> Path:
    configured = os.environ.get("OASIS_FRAMEWORK_METADATA_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return project_root() / "data" / "framework-metadata"


def framework_metadata_path(framework_path: str | Path) -> Path:
    root = resolve_framework_directory(str(framework_path))
    normalized = os.path.normcase(str(root)).casefold()
    root_key = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    safe_name = re.sub(r"[^a-z0-9]+", "-", root.name.casefold()).strip("-") or "framework"
    return _metadata_directory() / f"{safe_name}-{root_key}.json"


def _read_allowlisted_file(root: Path, relative_path: str) -> bytes:
    target = resolve_framework_file(root, relative_path, must_exist=True)
    if target.is_symlink() or target.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError(f"Framework metadata source is unsafe or oversized: {relative_path}")
    return target.read_bytes()


def _json_config(root: Path, relative_path: str, available_files: set[str]) -> dict[str, Any] | None:
    if relative_path not in available_files:
        return None
    try:
        value = json.loads(_read_allowlisted_file(root, relative_path))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Unable to parse framework metadata source {relative_path}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"Framework metadata source must contain a JSON object: {relative_path}")
    return value


def _cucumber_config(
    root: Path,
    available_files: set[str],
) -> dict[str, Any] | None:
    relative_path = "cucumber.mjs"
    if relative_path not in available_files:
        return None
    try:
        source = _read_allowlisted_file(root, relative_path).decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Unable to read framework metadata source {relative_path}: {error}") from error

    settings: dict[str, list[str] | None] = {}
    unresolved: list[str] = []
    for key in ("paths", "import", "format"):
        match = re.search(rf"\b{key}\s*:\s*\[([^\]]*)\]", source, re.DOTALL)
        if not match:
            settings[key] = None
            continue
        body = match.group(1)
        values = [value for _, value in CUCUMBER_ARRAY_PATTERN.findall(body)]
        remainder = CUCUMBER_ARRAY_PATTERN.sub("", body).strip().strip(",").strip()
        if remainder:
            settings[key] = None
            unresolved.append(key)
        else:
            settings[key] = values
    return {
        "path": relative_path,
        "settings": settings,
        "unresolvedSettings": unresolved,
    }


def _safe_scripts(package: dict[str, Any] | None) -> dict[str, str]:
    scripts = package.get("scripts", {}) if package else {}
    if not isinstance(scripts, dict):
        raise ValueError("package.json scripts must be an object.")
    result: dict[str, str] = {}
    for name, command in scripts.items():
        if not isinstance(name, str) or not isinstance(command, str):
            raise ValueError("package.json scripts must map names to command strings.")
        result[name] = (
            "[omitted: sensitive credential-like setting]"
            if SENSITIVE_SETTING.search(command)
            else command
        )
    return result


def _runner_metadata(
    root: Path,
    available_files: set[str],
) -> dict[str, Any]:
    package = _json_config(root, "package.json", available_files)
    tsconfig = _json_config(root, "tsconfig.json", available_files)
    dependencies: dict[str, str] = {}
    if package:
        for key in ("dependencies", "devDependencies", "optionalDependencies"):
            values = package.get(key, {})
            if not isinstance(values, dict) or any(
                not isinstance(name, str) or not isinstance(version, str)
                for name, version in values.items()
            ):
                raise ValueError(f"package.json {key} must map package names to versions.")
            dependencies.update(values)

    environment_variables: set[str] = set()
    for relative_path in available_files:
        if relative_path.startswith("src/support/") and Path(relative_path).suffix == ".ts":
            source = _read_allowlisted_file(root, relative_path).decode("utf-8", errors="replace")
            environment_variables.update(ENVIRONMENT_VARIABLE_PATTERN.findall(source))

    cucumber = _cucumber_config(root, available_files)
    unresolved = list(cucumber["unresolvedSettings"]) if cucumber else []
    package_summary = None
    if package is not None:
        package_summary = {
            "name": package.get("name"),
            "version": package.get("version"),
            "type": package.get("type"),
            "packageManager": package.get("packageManager"),
            "engines": package.get("engines", {}),
            "scripts": _safe_scripts(package),
            "dependencies": dict(sorted(dependencies.items())),
            "sourcePath": "package.json",
        }
    return {
        "frameworkType": framework_artifact_type(root),
        "package": package_summary,
        "cucumber": cucumber,
        "typescript": {
            "path": "tsconfig.json",
            "compilerOptions": tsconfig.get("compilerOptions", {}),
            "include": tsconfig.get("include", []),
            "exclude": tsconfig.get("exclude", []),
        } if tsconfig else None,
        "environmentVariables": sorted(environment_variables),
        "sourcePaths": [
            path for path in ("package.json", "cucumber.mjs", "tsconfig.json")
            if path in available_files
        ],
        "unresolvedSettings": unresolved,
    }


def _framework_fingerprint(
    root: Path,
    relative_paths: list[str],
) -> tuple[str, dict[str, str]]:
    digest = hashlib.sha256()
    file_hashes: dict[str, str] = {}
    for relative_path in sorted(relative_paths):
        content = _read_allowlisted_file(root, relative_path)
        file_hash = hashlib.sha256(content).hexdigest()
        file_hashes[relative_path] = file_hash
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest(), file_hashes


def _build_metadata(root: Path) -> dict[str, Any]:
    inventory = analyze_framework(str(root))
    available_files = set(inventory["files"])
    fingerprint, file_hashes = _framework_fingerprint(root, inventory["files"])
    runner = _runner_metadata(root, available_files)
    scenarios = [
        {
            "feature": feature["name"],
            "featurePath": feature["path"],
            "featureTags": feature["tags"],
            **scenario,
        }
        for feature in inventory["features"]
        for scenario in feature["scenarios"]
    ]
    page_objects = [
        record for record in inventory["classes"]
        if record["path"].startswith("src/pages/")
    ]
    files_by_role = {
        "features": sorted(path for path in available_files if path.endswith(".feature")),
        "stepDefinitions": sorted({item["path"] for item in inventory["stepDefinitions"]}),
        "pageObjects": sorted({item["path"] for item in page_objects}),
        "support": sorted(
            path for path in available_files if path.startswith("src/support/")
        ),
        "configuration": runner["sourcePaths"],
    }
    return {
        "metadataSchemaVersion": METADATA_SCHEMA_VERSION,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "frameworkPath": str(root),
        "frameworkType": runner["frameworkType"],
        "fingerprint": fingerprint,
        "fileHashes": file_hashes,
        "filesByRole": files_by_role,
        "testCases": scenarios,
        "pageObjects": page_objects,
        "stepDefinitions": inventory["stepDefinitions"],
        "hooks": inventory["hooks"],
        "methods": inventory["methods"],
        "functions": inventory["functions"],
        "featureCoverage": inventory["featureCoverage"],
        "callHierarchy": inventory["callHierarchy"],
        "runner": runner,
        "issues": {
            "duplicateClasses": inventory["duplicateClasses"],
            "duplicateMethods": inventory["duplicateMethods"],
            "duplicateFunctions": inventory["duplicateFunctions"],
            "duplicateSteps": inventory["duplicateSteps"],
            "unresolvedCalls": inventory["unresolvedCalls"],
            "analysisErrors": inventory["analysisErrors"],
        },
        "analysisComplete": inventory["analysisComplete"] and not runner["unresolvedSettings"],
        "inventory": inventory,
    }


def load_framework_metadata(framework_path: str | Path) -> dict[str, Any]:
    root = resolve_framework_directory(str(framework_path))
    path = framework_metadata_path(root)
    if not path.is_file():
        raise ValueError(f"Framework metadata is missing for {root}; refresh it before generation.")
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Framework metadata is unreadable at {path}: {error}") from error
    if (
        not isinstance(metadata, dict)
        or metadata.get("metadataSchemaVersion") != METADATA_SCHEMA_VERSION
        or metadata.get("frameworkPath") != str(root)
        or not isinstance(metadata.get("fingerprint"), str)
        or not isinstance(metadata.get("inventory"), dict)
    ):
        raise ValueError(f"Framework metadata is invalid or belongs to another framework: {path}")
    return metadata


def refresh_framework_metadata(framework_path: str | Path) -> dict[str, Any]:
    root = resolve_framework_directory(str(framework_path))
    metadata = _build_metadata(root)
    path = framework_metadata_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            json.dump(metadata, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
            temporary_path = Path(temporary_file.name)
        temporary_path.replace(path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()
    return load_framework_metadata(root)


def framework_metadata_summary(metadata: dict[str, Any]) -> dict[str, Any]:
    path = framework_metadata_path(metadata["frameworkPath"])
    inventory = metadata["inventory"]
    return {
        "metadataPath": str(path),
        "metadataFile": path.name,
        "frameworkType": metadata["frameworkType"],
        "metadataFingerprint": metadata["fingerprint"],
        "metadataGeneratedAt": metadata["generatedAt"],
        "metadataComplete": metadata["analysisComplete"],
        "featureFileCount": len(metadata["filesByRole"]["features"]),
        "testCaseCount": len(metadata["testCases"]),
        "hookCount": len(metadata["hooks"]),
        "frameworkFileCount": len(inventory["files"]),
    }
