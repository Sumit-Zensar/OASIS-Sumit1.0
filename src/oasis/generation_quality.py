from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any


def evaluate_generation_quality(
    *,
    story: dict[str, Any],
    artifacts: list[dict[str, Any]],
    source_paths: list[str],
    destination_paths: list[str],
    framework_analysis: dict[str, Any],
) -> dict[str, Any]:
    raw_criteria = story.get("acceptanceCriteria", [])
    if not isinstance(raw_criteria, list):
        raw_criteria = []
    criteria = [
        item.strip()
        for item in raw_criteria
        if isinstance(item, str) and item.strip()
    ]
    criterion_ids = {f"AC{index + 1}" for index in range(len(criteria))}
    covered = {
        str(criterion)
        for artifact in artifacts
        for criterion in artifact.get("criteriaCovered", [])
    }
    missing_criteria = sorted(criterion_ids - covered)
    unknown_criteria = sorted(covered - criterion_ids)

    retrieved_sources = {
        PurePosixPath(path.replace("\\", "/")).as_posix()
        for path in source_paths
    }
    invalid_evidence = sorted({
        str(source)
        for artifact in artifacts
        for source in artifact.get("evidencePaths", [])
        if PurePosixPath(str(source).replace("\\", "/")).as_posix() not in retrieved_sources
    })

    allowed_directories = set()
    for path in destination_paths:
        normalized = PurePosixPath(path.replace("\\", "/"))
        allowed_directories.add(
            normalized.as_posix()
            if not normalized.suffix
            else normalized.parent.as_posix()
        )
    invalid_destinations = sorted({
        str(artifact.get("path", ""))
        for artifact in artifacts
        if PurePosixPath(str(artifact.get("path", "")).replace("\\", "/")).parent.as_posix()
        not in allowed_directories
    })

    static_issues = []
    if framework_analysis.get("metadataComplete") is not True:
        static_issues.append("framework metadata is incomplete")
    for field in (
        "duplicateClasses",
        "duplicateMethods",
        "duplicateFunctions",
        "duplicateSteps",
        "unresolvedCalls",
    ):
        if framework_analysis.get(field):
            static_issues.append(f"framework analysis reports {field}")

    checks = [
        {
            "id": "acceptance-criteria-coverage",
            "passed": not missing_criteria and not unknown_criteria,
            "detail": (
                f"{len(criteria) - len(missing_criteria)} of {len(criteria)} criteria mapped"
                if criterion_ids
                else "Story has no acceptance criteria to map"
            ),
        },
        {
            "id": "retrieved-framework-evidence",
            "passed": bool(artifacts) and not invalid_evidence,
            "detail": (
                f"Evidence citations are limited to {len(retrieved_sources)} retrieved sources"
                if not invalid_evidence
                else f"Unretrieved evidence cited: {', '.join(invalid_evidence)}"
            ),
        },
        {
            "id": "framework-static-analysis",
            "passed": not static_issues,
            "detail": (
                "Metadata and call/declaration analysis passed"
                if not static_issues
                else "; ".join(static_issues)
            ),
        },
        {
            "id": "framework-destinations",
            "passed": bool(artifacts) and not invalid_destinations,
            "detail": (
                "All artifact paths target evidenced source directories"
                if not invalid_destinations
                else f"Unsupported destinations: {', '.join(invalid_destinations)}"
            ),
        },
    ]
    failures = [check["detail"] for check in checks if not check["passed"]]
    if missing_criteria:
        failures.append(f"Uncovered acceptance criteria: {', '.join(missing_criteria)}")
    if unknown_criteria:
        failures.append(f"Unknown acceptance criteria: {', '.join(unknown_criteria)}")
    if failures:
        raise ValueError("Generation quality gate failed: " + "; ".join(failures))

    return {
        "status": "passed",
        "checks": checks,
        "acceptanceCriteria": {
            "total": len(criteria),
            "covered": len(criterion_ids),
            "ids": sorted(criterion_ids),
        },
        "frameworkExamples": sorted({
            str(source)
            for artifact in artifacts
            for source in artifact.get("evidencePaths", [])
        }),
    }
