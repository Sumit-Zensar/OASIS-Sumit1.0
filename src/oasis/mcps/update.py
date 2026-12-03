from __future__ import annotations

import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from oasis.framework import (
    FEATURE_END_MARKER,
    FEATURE_START_MARKER,
    model_feature_file,
    model_test_file,
    replace_generated_feature_block,
    replace_generated_block,
    resolve_framework_directory,
    resolve_framework_file,
)
from oasis.framework_analysis import validate_framework_context
from oasis.generation_review import _validate_preserved_content
from oasis.framework_metadata import (
    framework_metadata_summary,
    refresh_framework_metadata,
)
from oasis.models import ModelRouter, get_model_router
from oasis.prompts import (
    CUCUMBER_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_feature_prompt,
    build_test_prompt,
)

mcp = FastMCP("oasis-update-mcp")
model_router: ModelRouter = get_model_router()


@mcp.tool()
async def update_test_artifact(
    framework_path: str,
    artifact_path: str,
    story: dict[str, object],
    framework_guidance: str | None = None,
    model_profile: str | None = None,
    framework_context: str | None = None,
    include_framework_context: bool = False,
    allow_cloud_sharing: bool = False,
    indexed_framework_fingerprint: str | None = None,
) -> str:
    """Prepare an update preview; preserve user-owned sections and never write files."""
    if not include_framework_context or not framework_context:
        raise ValueError(
            "Framework context sharing must be enabled and retrieved source evidence supplied "
            "before updating an artifact."
        )
    root = resolve_framework_directory(framework_path)
    metadata = refresh_framework_metadata(root)
    inventory = metadata["inventory"]
    if indexed_framework_fingerprint and (
        metadata["fingerprint"] != indexed_framework_fingerprint
    ):
        raise ValueError(
            "The selected framework changed after Graph RAG indexing; re-index it before "
            "updating artifacts."
        )
    if not metadata["analysisComplete"]:
        unresolved_settings = metadata["runner"]["unresolvedSettings"]
        details = inventory["analysisErrors"] + [
            f"Unresolved runner settings: {', '.join(unresolved_settings)}"
        ] if unresolved_settings else inventory["analysisErrors"]
        raise ValueError(
            "Framework metadata is incomplete; no artifact was updated. "
            + "; ".join(details[:5])
        )
    if inventory["duplicateClasses"] or inventory["duplicateMethods"] \
            or inventory["duplicateFunctions"] or inventory["duplicateSteps"]:
        raise ValueError("Framework analysis found duplicate declarations; resolve them before updating.")
    if inventory["unresolvedCalls"]:
        raise ValueError("Framework analysis found unresolved references; resolve them before updating.")
    validate_framework_context(framework_context, inventory)
    lexical_target = Path(artifact_path)
    cursor = root
    for part in lexical_target.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Artifact path traverses a symbolic link: {artifact_path}")
    target = resolve_framework_file(root, artifact_path, must_exist=True)
    artifact_type = metadata["frameworkType"]
    if artifact_type == "playwright-cucumber" and target.suffix.lower() != ".feature":
        raise ValueError("The detected Playwright/Cucumber framework requires a .feature artifact.")
    if artifact_type == "pytest" and target.suffix.lower() != ".py":
        raise ValueError("The detected pytest framework requires a .py artifact.")
    if target.stat().st_size > 256 * 1024:
        raise ValueError(f"Existing artifact exceeds the 256 KiB update limit: {artifact_path}")
    try:
        existing = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"Existing artifact is not UTF-8 text: {artifact_path}") from error
    start_marker = (
        FEATURE_START_MARKER if artifact_type == "playwright-cucumber" else "# <oasis-generated>"
    )
    end_marker = (
        FEATURE_END_MARKER if artifact_type == "playwright-cucumber" else "# </oasis-generated>"
    )
    existing_start = existing.find(start_marker)
    existing_end = existing.find(end_marker)
    has_generated_block = existing_start >= 0 or existing_end >= 0
    if has_generated_block and (
        existing_start < 0
        or existing_end < existing_start
        or existing.find(start_marker, existing_start + len(start_marker)) >= 0
        or existing.find(end_marker, existing_end + len(end_marker)) >= 0
    ):
        raise ValueError("Artifact has an invalid OASIS-generated section; no changes were made.")
    if artifact_type != "playwright-cucumber" and not has_generated_block:
        raise ValueError(
            "Artifact is missing a valid OASIS-generated section; no changes were made."
        )
    existing_content_for_prompt = (
        existing[existing_start:existing_end + len(end_marker)]
        if has_generated_block
        else existing
    )
    full_source_context = (
        f"[framework_file: Existing update target | source: "
        f"{target.relative_to(root).as_posix()}]\n{existing}"
    )
    update_context = "\n\n".join(
        part for part in (framework_context.strip(), full_source_context) if part
    )

    completion = await model_router.complete(
        "code_update",
        system_prompt=(
            CUCUMBER_SYSTEM_PROMPT
            if artifact_type == "playwright-cucumber"
            else SYSTEM_PROMPT
        ),
        user_prompt=(
            build_feature_prompt(
                story,
                action="Refresh the generated test artifact for the updated story.",
                framework_guidance=framework_guidance,
                framework_context=update_context,
            )
            if artifact_type == "playwright-cucumber"
            else build_test_prompt(
                story,
                action="Refresh the generated test artifact for the updated story.",
                framework_guidance=framework_guidance,
                framework_context=framework_context,
            )
        ) + (
            (
                "\nExisting OASIS-generated block to update; preserve the established naming "
                "and framework patterns:\n"
                if has_generated_block
                else "\nComplete existing user-authored feature file; preserve every existing "
                "line exactly and in order:\n"
            )
            + existing_content_for_prompt
            + "\nMandatory persisted OASIS framework metadata, refreshed for this request. "
            "Always follow it; do not silently skip framework files, test cases, runner "
            "settings, step definitions, page objects, hooks, or call links:\n"
            + json.dumps(metadata, ensure_ascii=False)
            + (
                "\nThe selected feature has no OASIS-generated markers and is user-authored. "
                "Return the complete updated feature file, retain every existing line exactly "
                "and in order, and append only the requested scenario. Do not add OASIS markers."
                if artifact_type == "playwright-cucumber" and not has_generated_block
                else ""
            )
        ),
        profile_name=model_profile,
        allow_cloud_sharing=allow_cloud_sharing,
    )
    if artifact_type == "playwright-cucumber":
        if completion is None:
            raise ValueError(
                "The offline template supports pytest only. Configure a model to update "
                "Playwright/Cucumber artifacts."
            )
        generated_feature = model_feature_file(
            completion.content,
            root,
            wrap_generated=has_generated_block,
        )
        if (
            not has_generated_block
            and (
                FEATURE_START_MARKER in generated_feature
                or FEATURE_END_MARKER in generated_feature
            )
        ):
            raise ValueError(
                "The update cannot mark user-authored feature content as OASIS-generated."
            )
        updated = (
            replace_generated_feature_block(existing, generated_feature)
            if has_generated_block
            else generated_feature
        )
        _validate_preserved_content(artifact_path, existing, updated)
    else:
        generated = model_test_file(completion.content) if completion else None
        if generated:
            generated = generated.removeprefix("import pytest\n\n")
            updated = (
                existing[:existing_start]
                + generated.rstrip("\n")
                + existing[existing_end + len(end_marker):]
            )
        else:
            updated = replace_generated_block(existing, story)
    return json.dumps({
        "artifactPath": target.relative_to(root).as_posix(),
        "artifactContent": updated,
        "updated": True,
        "modelProfile": completion.profile if completion else "offline-template",
        "model": completion.model if completion else None,
        "written": False,
        "requiresApproval": True,
        "frameworkAnalysis": {
            "fileCount": len(inventory["files"]),
            "classCount": len(inventory["classes"]),
            "methodCount": len(inventory["methods"]),
            "stepDefinitionCount": len(inventory["stepDefinitions"]),
            "featureCoverage": inventory["featureCoverage"],
            "callHierarchy": inventory["callHierarchy"],
            **framework_metadata_summary(metadata),
        },
    })


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
