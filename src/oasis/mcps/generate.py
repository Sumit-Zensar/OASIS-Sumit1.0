from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from oasis.blueprint_approval import verify_blueprint_approval
from oasis.framework import (
    FEATURE_END_MARKER,
    FEATURE_START_MARKER,
    default_artifact_path,
    model_test_file,
    model_feature_file,
    new_test_file,
    replace_generated_feature_block,
    resolve_framework_directory,
    resolve_framework_file,
    STEP_DEFINITION_PATTERN,
)
from oasis.framework_analysis import (
    validate_framework_context,
    validate_proposed_artifacts,
)
from oasis.generation_review import _diff, _validate_preserved_content
from oasis.framework_context import (
    compact_framework_context,
    framework_context_sections,
)
from oasis.framework_metadata import (
    framework_metadata_summary,
    refresh_framework_metadata,
)
from oasis.generation_validation import (
    UnresolvedSelectorPlaceholderError,
    validate_gherkin_and_typescript,
)
from oasis.knowledge import application_context_for_story
from oasis.models import (
    ModelCompletion,
    ModelRouter,
    get_model_router,
    json_schema_response_format,
)
from oasis.prompts import (
    CUCUMBER_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_feature_prompt,
    build_test_prompt,
)

mcp = FastMCP("oasis-generate-mcp")
model_router: ModelRouter = get_model_router()
logger = logging.getLogger(__name__)
MAX_BLUEPRINT_REPAIR_RETRIES = 2


class ProposedArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=240)
    purpose: str = Field(min_length=1, max_length=1000)
    evidence_paths: list[str] = Field(min_length=1, max_length=8)
    criteria_covered: list[str] = Field(max_length=32)
    content: str = Field(min_length=1, max_length=256 * 1024)


class ArtifactProposalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis: str = Field(min_length=1, max_length=4000)
    question: str | None = Field(max_length=1000)
    artifacts: list[ProposedArtifact] = Field(max_length=8)


class ArtifactBlueprintResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_type: Literal["step_definition", "page_object"]
    path: str = Field(min_length=1, max_length=240)
    operation: Literal["create", "update"]
    purpose: str = Field(min_length=1, max_length=1000)
    planned_steps: list[str] = Field(max_length=32)
    planned_methods: list[str] = Field(max_length=32)
    evidence_paths: list[str] = Field(min_length=1, max_length=8)
    criteria_covered: list[str] = Field(max_length=32)


class FeatureBlueprintResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis: str = Field(min_length=1, max_length=1000)
    question: str | None = Field(max_length=1000)
    feature_content: str | None = Field(max_length=16 * 1024)
    evidence_paths: list[str] = Field(max_length=8)
    criteria_covered: list[str] = Field(max_length=32)
    artifact_blueprints: list[ArtifactBlueprintResponse] = Field(
        default_factory=list,
        max_length=8,
    )


def _generation_metadata(
    root: Path,
    indexed_framework_fingerprint: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    metadata = refresh_framework_metadata(root)
    inventory = metadata["inventory"]
    if indexed_framework_fingerprint and (
        metadata["fingerprint"] != indexed_framework_fingerprint
    ):
        raise ValueError(
            "The selected framework changed after Graph RAG indexing; re-index it before "
            "generating artifacts."
        )
    if not metadata["analysisComplete"]:
        unresolved_settings = metadata["runner"]["unresolvedSettings"]
        details = inventory["analysisErrors"] + [
            f"Unresolved runner settings: {', '.join(unresolved_settings)}"
        ] if unresolved_settings else inventory["analysisErrors"]
        raise ValueError(
            "Framework metadata is incomplete; no artifacts were generated. "
            + "; ".join(details[:5])
        )
    if inventory["duplicateClasses"]:
        raise ValueError(
            "Framework analysis found duplicate class declarations; resolve them before "
            "generation: " + ", ".join(inventory["duplicateClasses"][:8])
        )
    if (
        inventory["duplicateMethods"]
        or inventory["duplicateFunctions"]
        or inventory["duplicateSteps"]
    ):
        duplicate_details = []
        duplicate_details.extend(
            f'{item["class"]}.{item["method"]}'
            for item in inventory["duplicateMethods"][:5]
        )
        duplicate_details.extend(
            f'{item["name"]} in {item["path"]}'
            for item in inventory["duplicateFunctions"][:5]
        )
        duplicate_details.extend(inventory["duplicateSteps"][:5])
        raise ValueError(
            "Framework analysis found duplicate declarations; resolve them before "
            "generation: " + "; ".join(duplicate_details)
        )
    if inventory["unresolvedCalls"]:
        unresolved = [
            f'{item["target"]} from {item["from"]} ({item["reason"]})'
            for item in inventory["unresolvedCalls"][:5]
        ]
        raise ValueError(
            "Framework analysis found unresolved framework references; no artifacts were "
            "generated. Resolve the framework source references first: "
            + "; ".join(unresolved)
        )
    return metadata, inventory


def _parse_artifact_proposals(content: str) -> ArtifactProposalResponse:
    return _parse_model_response(
        content,
        ArtifactProposalResponse,
        "artifact-proposal",
    )


def _parse_feature_blueprint(content: str) -> FeatureBlueprintResponse:
    return _parse_model_response(
        content,
        FeatureBlueprintResponse,
        "feature-blueprint",
    )


def _validate_artifact_blueprints(
    *,
    root: Path,
    blueprints: list[ArtifactBlueprintResponse],
    missing_steps: list[str],
    allowed_directories: set[str],
    complete_sources: set[str],
    source_paths: set[str],
    criteria_ids: set[str],
    inventory: dict[str, Any],
) -> list[ArtifactBlueprintResponse]:
    validated: list[ArtifactBlueprintResponse] = []
    seen_paths: set[str] = set()
    planned_steps: list[str] = []

    for blueprint in blueprints:
        relative_path = Path(blueprint.path.replace("\\", "/")).as_posix()
        parent = Path(relative_path).parent.as_posix()
        expected_directory = (
            "src/steps"
            if blueprint.artifact_type == "step_definition"
            else "src/pages"
        )
        if (
            Path(relative_path).suffix.casefold() != ".ts"
            or not (parent == expected_directory or parent.startswith(expected_directory + "/"))
            or parent not in allowed_directories
        ):
            raise ValueError(
                "Implementation blueprint targets must be .ts files under an existing "
                f"{expected_directory} directory: {blueprint.path}"
            )
        if relative_path in seen_paths:
            raise ValueError(
                f"Implementation blueprint contains duplicate target paths: {relative_path}"
            )
        seen_paths.add(relative_path)
        target = resolve_framework_file(root, relative_path)
        if blueprint.operation == "update":
            if not target.is_file() or relative_path not in inventory["files"]:
                raise ValueError(
                    f"Implementation blueprint update target does not exist: {relative_path}"
                )
            if relative_path not in complete_sources:
                raise ValueError(
                    f"Existing source {relative_path} was not retrieved in full; "
                    "refusing to plan an update."
                )
        elif target.exists():
            raise ValueError(
                f"Implementation blueprint marks an existing file for creation: {relative_path}"
            )

        cited_sources = {
            Path(path.replace("\\", "/")).as_posix()
            for path in blueprint.evidence_paths
        }
        unsupported_sources = sorted(cited_sources - source_paths)
        if not cited_sources or unsupported_sources:
            raise ValueError(
                f"Implementation blueprint {relative_path} cites framework evidence not "
                f"retrieved for this request: {', '.join(unsupported_sources) or '(none)'}."
            )
        unknown_criteria = set(blueprint.criteria_covered) - criteria_ids
        if unknown_criteria:
            raise ValueError(
                f"Implementation blueprint {relative_path} cites unknown acceptance "
                "criteria: " + ", ".join(sorted(unknown_criteria))
            )
        if blueprint.artifact_type == "step_definition":
            if not blueprint.planned_steps or blueprint.planned_methods:
                raise ValueError(
                    f"Step-definition blueprint {relative_path} must have non-empty "
                    "planned_steps containing unmatched step texts and an empty "
                    "planned_methods list."
                )
            planned_steps.extend(blueprint.planned_steps)
        elif blueprint.planned_steps or not blueprint.planned_methods:
            raise ValueError(
                f"Page-object blueprint {relative_path} must list planned methods only."
            )
        else:
            existing_methods = {
                method["name"]
                for method in inventory["methods"]
                if method["path"] == relative_path
            }
            duplicate_methods = sorted(
                existing_methods.intersection(blueprint.planned_methods)
            )
            if duplicate_methods:
                raise ValueError(
                    f"Page-object blueprint {relative_path} plans methods that already "
                    "exist: " + ", ".join(duplicate_methods)
                )
        validated.append(blueprint.model_copy(update={"path": relative_path}))

    if sorted(planned_steps) != sorted(missing_steps) or len(planned_steps) != len(set(planned_steps)):
        raise ValueError(
            "Implementation blueprints must cover every unmatched feature step exactly once "
            "and must not plan reusable steps."
        )
    return validated


def _parse_model_response(
    content: str,
    response_model: type[BaseModel],
    response_name: str,
) -> Any:
    source = content.strip()
    if source.startswith("```"):
        lines = source.splitlines()
        if lines[-1].strip() == "```":
            source = "\n".join(lines[1:-1]).strip()
    try:
        payload = json.loads(source)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"The generation model returned malformed {response_name} JSON "
            f"at line {error.lineno}, column {error.colno}."
        ) from error
    try:
        return response_model.model_validate(payload)
    except ValidationError as error:
        issues = [
            f"{'.'.join(str(part) for part in item['loc']) or 'response'} ({item['type']})"
            for item in error.errors(include_input=False)[:5]
        ]
        raise ValueError(
            f"The generation model returned {response_name} JSON that does not match "
            f"the required schema: {'; '.join(issues)}."
        ) from error


def _compact_framework_metadata(
    metadata: dict[str, Any],
    inventory: dict[str, Any],
    allowed_directories: set[str],
) -> dict[str, Any]:
    return {
        "frameworkType": metadata["frameworkType"],
        "featureExamples": [
            {
                "path": feature["path"],
                "name": feature["name"],
                "scenarioCount": len(feature["scenarios"]),
            }
            for feature in inventory["features"][:2]
        ],
        "stepDefinitionFileCount": len({
            item["path"] for item in inventory["stepDefinitions"]
        }),
        "pageObjectCount": len([
            item for item in inventory["classes"]
            if item["path"].startswith("src/pages/")
        ]),
        "existingDestinationDirectories": sorted(allowed_directories),
    }


def _blueprint_framework_evidence(
    framework_context: str,
    source_paths: list[str],
) -> str:
    source_priority = {
        path.replace("\\", "/"): index
        for index, path in enumerate(source_paths)
    }
    sections = framework_context_sections(framework_context)
    selected_by_source = {
        section.source.replace("\\", "/"): section
        for section in sections
        if section.kind == "framework_file"
        and section.source.replace("\\", "/") in source_priority
    }
    for section in sections:
        source = section.source.replace("\\", "/")
        if (
            section.kind == "step_definition"
            and source in source_priority
            and source not in selected_by_source
        ):
            selected_by_source[source] = section
    evidence: list[str] = []
    feature_sections = sorted(
        (
            section
            for source, section in selected_by_source.items()
            if source.casefold().endswith(".feature")
        ),
        key=lambda section: source_priority[section.source.replace("\\", "/")],
    )
    for section in feature_sections:
        gherkin_lines = [
            line.strip()
            for line in section.content.splitlines()[1:]
            if line.strip().startswith((
                "@",
                "Feature:",
                "Rule:",
                "Background:",
                "Scenario:",
                "Scenario Outline:",
                "Given ",
                "When ",
                "Then ",
                "And ",
                "But ",
                "Examples:",
            ))
        ][:16]
        if gherkin_lines:
            path = section.source.replace("\\", "/")
            evidence.append(
                f"[blueprint_evidence: Gherkin example | source: {path}]\n"
                + "\n".join(gherkin_lines)
            )
    step_sections = sorted(
        (
            section
            for source, section in selected_by_source.items()
            if source.casefold().endswith((".ts", ".js", ".mjs", ".cjs"))
            and "/steps/" in f"/{source.casefold()}"
        ),
        key=lambda section: source_priority[section.source.replace("\\", "/")],
    )
    for section in step_sections:
        expressions = list(dict.fromkeys(
            match.group("expression").strip()
            for match in STEP_DEFINITION_PATTERN.finditer(section.content)
        ))[:10]
        if expressions:
            path = section.source.replace("\\", "/")
            evidence.append(
                f"[blueprint_evidence: Existing Cucumber steps | source: {path}]\n"
                + "\n".join(f"- {expression}" for expression in expressions)
            )
    page_sections = sorted(
        (
            section
            for source, section in selected_by_source.items()
            if "/pages/" in f"/{source.casefold()}"
            and source.casefold().endswith((".ts", ".js", ".mjs", ".cjs"))
        ),
        key=lambda section: source_priority[section.source.replace("\\", "/")],
    )
    evidence.extend(section.content for section in page_sections)
    if not evidence:
        fallback_sections = sorted(
            selected_by_source.values(),
            key=lambda section: source_priority[section.source.replace("\\", "/")],
        )
        for section in fallback_sections:
            excerpt = "\n".join(section.content.splitlines()[1:]).strip()
            if excerpt:
                path = section.source.replace("\\", "/")
                evidence.append(
                    f"[blueprint_evidence: Retrieved source excerpt | source: {path}]\n"
                    + excerpt[:600]
                )
    return "\n\n".join(evidence)


def _blueprint_application_context(
    application_context: dict[str, Any] | None,
) -> dict[str, Any]:
    context = application_context or {}
    requirements = context.get("userProvidedRequirements", [])
    notes = context.get("savedApplicationNotes", [])

    def select_fields(
        items: Any,
        fields: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        if not isinstance(items, list):
            return []
        return [
            {field: item[field] for field in fields if field in item}
            for item in items
            if isinstance(item, dict)
        ]

    compacted: dict[str, Any] = {
        "userProvidedRequirements": select_fields(
            requirements,
            (
                "name",
                "description",
                "preconditions",
                "navigation_steps",
                "validation_target",
                "provenance",
            ),
        ),
        "savedApplicationNotes": select_fields(
            notes,
            ("title", "content", "provenance"),
        ),
    }
    if isinstance(context.get("targetApplication"), str):
        compacted["targetApplication"] = context["targetApplication"]
    return compacted


def _has_named_user_interface_requirements(
    application_context: dict[str, Any] | None,
) -> bool:
    context = application_context or {}
    requirements = context.get("userProvidedRequirements", [])
    if not isinstance(requirements, list):
        return False
    for requirement in requirements:
        if not isinstance(requirement, dict):
            continue
        navigation_steps = requirement.get("navigation_steps")
        title_assertion = requirement.get("title_assertion")
        visible_text = (
            title_assertion.get("expected_visible_text")
            if isinstance(title_assertion, dict)
            else None
        )
        if (
            isinstance(navigation_steps, list)
            and any(isinstance(step, str) and step.strip() for step in navigation_steps)
            and isinstance(visible_text, str)
            and visible_text.strip()
        ):
            return True
    return False


def _is_locator_evidence_question(question: str) -> bool:
    normalized = question.casefold()
    return "evidence" in normalized and any(
        term in normalized
        for term in ("dom", "accessibility", "selector", "locator")
    )


def _validate_prompt_budget(
    system_prompt: str,
    user_prompt: str,
    prompt_budget: int,
) -> None:
    if len(system_prompt) + len(user_prompt) > prompt_budget:
        raise ValueError(
            "The complete generation prompt exceeds the selected model's context budget; "
            "no required story or application details were removed."
        )


def _constrained_response_format(
    response_model: type[BaseModel],
    source_paths: list[str],
    criteria_ids: list[str],
) -> dict[str, Any]:
    response_format = json_schema_response_format(
        response_model.__name__.casefold(),
        response_model,
    )
    schema = response_format["json_schema"]["schema"]
    if response_model is FeatureBlueprintResponse:
        evidence_properties = schema["properties"]
        artifact_evidence_properties = schema["$defs"][
            "ArtifactBlueprintResponse"
        ]["properties"]
        artifact_evidence_properties["evidence_paths"]["items"]["enum"] = source_paths
        if criteria_ids:
            artifact_evidence_properties["criteria_covered"]["items"]["enum"] = criteria_ids
    else:
        evidence_properties = schema["$defs"]["ProposedArtifact"]["properties"]
    evidence_properties["evidence_paths"]["items"]["enum"] = source_paths
    if criteria_ids:
        evidence_properties["criteria_covered"]["items"]["enum"] = criteria_ids
    return response_format


def _bounded_framework_prompt(
    *,
    prompt_parts: list[str],
    system_prompt: str,
    framework_context: str,
    source_paths: list[str],
    model_profile: str | None,
    max_tokens: int,
    response_model: type[BaseModel],
    criteria_ids: list[str],
) -> tuple[str, list[str], dict[str, Any], set[str]]:
    source_placeholder = "__OASIS_RETRIEVED_SOURCE_PATHS__"
    context_placeholder = "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__"
    prompt_template = "\n".join(prompt_parts)
    prompt_budget = model_router.prompt_character_budget(
        "code_generation",
        profile_name=model_profile,
        max_tokens=max_tokens,
    )
    prompt_without_evidence = prompt_template.replace(
        source_placeholder,
        json.dumps(source_paths, ensure_ascii=False, separators=(",", ":")),
    ).replace(context_placeholder, "")
    evidence_budget = (
        prompt_budget - len(system_prompt) - len(prompt_without_evidence)
    )
    if evidence_budget <= 0:
        fixed_prompt_characters = len(system_prompt) + len(prompt_without_evidence)
        raise ValueError(
            "The required story, application requirements, and generation instructions need "
            f"approximately {fixed_prompt_characters} prompt characters before framework "
            f"evidence, but the selected model allows {prompt_budget}. Select a model with a "
            "larger context window or reduce optional framework guidance."
        )
    bounded_context, bounded_sources = compact_framework_context(
        framework_context,
        source_paths,
        evidence_budget,
    )
    if not bounded_context or not bounded_sources:
        raise ValueError(
            "The required story, application requirements, and generation instructions "
            "leave no room for retrieved framework evidence within the selected model's "
            "context window. Select a model with a larger context window."
        )
    response_format = _constrained_response_format(
        response_model,
        bounded_sources,
        criteria_ids,
    )
    user_prompt = prompt_template.replace(
        source_placeholder,
        json.dumps(bounded_sources, ensure_ascii=False, separators=(",", ":")),
    ).replace(context_placeholder, bounded_context)
    _validate_prompt_budget(system_prompt, user_prompt, prompt_budget)
    complete_sources = {
        section.source.replace("\\", "/")
        for section in framework_context_sections(bounded_context)
        if section.kind == "framework_file"
        and "[Excerpt abbreviated to fit the model context budget.]" not in section.content
        and "[truncated]" not in section.content
    }
    return user_prompt, bounded_sources, response_format, complete_sources


def _reject_truncated_completion(completion: Any, response_name: str) -> None:
    if completion.finish_reason == "length":
        raise ValueError(
            f"The generation model truncated the {response_name} response at its output-token "
            "limit. Increase the selected model's completion budget or simplify the requested "
            "artifact."
        )


def _framework_analysis_payload(
    metadata: dict[str, Any],
    inventory: dict[str, Any],
) -> dict[str, Any]:
    return {
        "fileCount": len(inventory["files"]),
        "classCount": len(inventory["classes"]),
        "methodCount": len(inventory["methods"]),
        "stepDefinitionCount": len(inventory["stepDefinitions"]),
        "featureCoverage": inventory["featureCoverage"],
        "callHierarchy": inventory["callHierarchy"],
        "duplicateClasses": inventory["duplicateClasses"],
        "duplicateMethods": inventory["duplicateMethods"],
        "duplicateFunctions": inventory["duplicateFunctions"],
        "duplicateSteps": inventory["duplicateSteps"],
        "unresolvedCalls": inventory["unresolvedCalls"],
        **framework_metadata_summary(metadata),
    }


async def _propose_cucumber_artifacts(
    *,
    root: Path,
    story: dict[str, object],
    framework_context: str,
    source_paths: list[str],
    application_context: dict[str, Any] | None,
    framework_guidance: str | None,
    model_profile: str | None,
    allow_cloud_sharing: bool,
    repair_feedback: str | None,
    metadata: dict[str, Any],
    inventory: dict[str, Any],
    criteria_catalog: list[dict[str, str]],
    allowed_directories: set[str],
    expected_feature_path: str,
    blueprint_only: bool = False,
    approved_blueprint: dict[str, Any] | None = None,
) -> str:
    if (
        Path(expected_feature_path).suffix.casefold() != ".feature"
        or Path(expected_feature_path).parent.as_posix() not in allowed_directories
    ):
        raise ValueError(
            "The feature blueprint destination is not an existing framework feature directory."
        )
    existing_feature: str | None = None
    has_generated_feature_block = False
    cursor = root
    for part in Path(expected_feature_path).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(
                f"The selected feature destination traverses a symbolic link: {expected_feature_path}"
            )
    feature_target = resolve_framework_file(root, expected_feature_path)
    if feature_target.exists():
        if not feature_target.is_file():
            raise ValueError(
                f"The selected feature destination is not a regular file: {expected_feature_path}"
            )
        if feature_target.stat().st_size > 256 * 1024:
            raise ValueError(
                f"Existing feature exceeds the 256 KiB source limit: {expected_feature_path}"
            )
        try:
            existing_feature = feature_target.read_text(encoding="utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"Existing feature is not UTF-8 text: {expected_feature_path}"
            ) from error
        has_generated_feature_block = (
            FEATURE_START_MARKER in existing_feature
            or FEATURE_END_MARKER in existing_feature
        )
        source_sections = [
            section
            for section in framework_context_sections(framework_context)
            if section.kind == "framework_file"
            and section.source.replace("\\", "/") == expected_feature_path
        ]
        if (
            expected_feature_path not in source_paths
            or len(source_sections) != 1
            or source_sections[0].content.partition("\n")[2] != existing_feature.rstrip("\r\n")
        ):
            raise ValueError(
                f"Existing feature {expected_feature_path} was not retrieved in full; "
                "refusing to update it."
            )

    blueprint_system_prompt = (
        "Write one concise Gherkin feature for the Jira story and cover every acceptance "
        "criterion. Treat user-provided requirements as requested behavior; use framework "
        "evidence only for existing conventions and steps. Do not add optional checks or invent "
        "selectors, routes, or readiness signals. Ask only if essential requested behavior is "
        "missing. If a complete existing feature is supplied at the destination, update that "
        "feature by adding the requested scenario and preserving all existing scenarios. Include "
        "every required field in the response schema, including a concise analysis. Return JSON only."
    )
    blueprint_max_tokens = 1400
    blueprint_evidence = _blueprint_framework_evidence(framework_context, source_paths)
    complete_sources = {
        section.source.replace("\\", "/")
        for section in framework_context_sections(framework_context)
        if section.kind == "framework_file"
        and "[Excerpt abbreviated to fit the model context budget.]" not in section.content
        and "[truncated]" not in section.content
    }
    implementation_directories = sorted({
        path
        for path in allowed_directories
        if any(path == base or path.startswith(base + "/") for base in ("src/steps", "src/pages"))
    })
    compact_application_context = _blueprint_application_context(application_context)
    blueprint_story = {
        "id": story.get("id"),
        "title": story.get("title"),
        "description": story.get("description"),
        "acceptanceCriteria": criteria_catalog,
    }
    blueprint_prompt_parts = [
        f"Framework: {metadata['frameworkType']}; feature destination: {expected_feature_path}",
        "Existing feature at the destination; preserve all existing scenarios and add "
        "the requested scenario. If no file exists, create a new feature:",
        existing_feature if existing_feature is not None else "(no existing feature)",
        "Jira story and required acceptance criteria:",
        json.dumps(blueprint_story, ensure_ascii=False, separators=(",", ":")),
        "User-provided application requirements; treat these as requested behavior:",
        json.dumps(
            compact_application_context,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "Additional user framework guidance:",
        (framework_guidance or "").strip() or "(none)",
        "Relevant existing feature, step-definition, and page-object evidence:",
        "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__",
        "Existing full-source implementation candidates and allowed directories:",
        json.dumps({
            "completeSourcePaths": sorted(complete_sources),
            "existingDirectories": implementation_directories,
        }, ensure_ascii=False, separators=(",", ":")),
        "Exact retrieved source paths you may cite:",
        "__OASIS_RETRIEVED_SOURCE_PATHS__",
        "Return exactly one outcome and include every required response-schema field. "
        "Always include a concise analysis. Success: question=null, feature_content is the "
        "complete Gherkin feature, evidence_paths and criteria_covered contain the exact "
        "required values, and artifact_blueprints is a list. Clarification: question explains "
        "missing essential behavior, feature_content=null, and all evidence, criteria, and "
        "artifact-plan lists are empty. Never return both a question and feature_content. "
        "Compare every feature step against existing Cucumber expressions: place only unmatched "
        "step texts into exactly one step_definition plan; leave reusable steps out. For each "
        "planned file include its exact relative path, create/update operation, purpose, "
        "planned_steps or planned_methods, evidence_paths, and criteria_covered. Use an "
        "existing-file destination only when its path is in completeSourcePaths; otherwise "
        "choose a new .ts path under an existing src/steps or src/pages directory. Include "
        "a page_object plan only for genuinely missing page behavior, and reuse existing "
        "page methods rather than duplicating them. If no implementation is needed, return "
        "an empty artifact_blueprints list. Do not invent directories or cite folder paths. "
        "For every step_definition blueprint, planned_steps must be a non-empty list of the "
        "exact unmatched Gherkin step texts and planned_methods must be empty. For every "
        "page_object blueprint, planned_steps must be empty and planned_methods must be a "
        "non-empty list of new page-object method names. Never put method names in "
        "planned_steps or Gherkin steps in planned_methods. "
        "The local validator will reject plans that do not exactly cover unmatched steps. "
        "Do not add optional title, URL, branding, or metadata checks. Return JSON only.",
        (
            "Repair feedback:\n" + repair_feedback
            if repair_feedback
            else "No prior repair feedback."
        ),
    ]

    def build_blueprint_prompt(
        prompt_parts: list[str],
    ) -> tuple[str, list[str], dict[str, Any], set[str]]:
        return _bounded_framework_prompt(
            prompt_parts=prompt_parts,
            system_prompt=blueprint_system_prompt,
            framework_context=blueprint_evidence,
            source_paths=source_paths,
            model_profile=model_profile,
            max_tokens=blueprint_max_tokens,
            response_model=FeatureBlueprintResponse,
            criteria_ids=[item["id"] for item in criteria_catalog],
        )

    async def request_blueprint_completion(
        prompt_parts: list[str],
    ) -> tuple[ModelCompletion, list[str]]:
        (
            blueprint_prompt,
            requested_source_paths,
            blueprint_response_format,
            _,
        ) = build_blueprint_prompt(prompt_parts)
        completion = await model_router.complete(
            "code_generation",
            system_prompt=blueprint_system_prompt,
            user_prompt=blueprint_prompt,
            profile_name=model_profile,
            allow_cloud_sharing=allow_cloud_sharing,
            response_format=blueprint_response_format,
            max_tokens=blueprint_max_tokens,
        )
        if completion is None:
            raise ValueError(
                "Configure a model with the code_generation capability to create a feature blueprint."
            )
        _reject_truncated_completion(completion, "feature-blueprint")
        return completion, requested_source_paths

    if approved_blueprint is not None:
        _, blueprint_source_paths, _, _ = build_blueprint_prompt(blueprint_prompt_parts)
        payload = approved_blueprint.get("blueprint")
        if not isinstance(payload, dict):
            raise ValueError("The approved feature blueprint is missing its validated payload.")
        try:
            blueprint = FeatureBlueprintResponse.model_validate(payload)
        except ValidationError as error:
            raise ValueError(
                "The approved feature blueprint no longer matches the expected schema."
            ) from error
        blueprint_profile = str(approved_blueprint.get("modelProfile") or model_profile or "")
        blueprint_model = str(approved_blueprint.get("model") or "")
    else:
        blueprint = None
        blueprint_schema_feedback = None
        blueprint_retries_used = 0
        while blueprint is None:
            prompt_parts = list(blueprint_prompt_parts)
            if blueprint_schema_feedback:
                prompt_parts.append(
                    "The previous response failed schema validation:\n"
                    f"{blueprint_schema_feedback}\n"
                    "Return the complete JSON object again, including every required field."
                )
            blueprint_completion, blueprint_source_paths = (
                await request_blueprint_completion(prompt_parts)
            )
            try:
                blueprint = _parse_feature_blueprint(blueprint_completion.content)
            except ValueError as error:
                if blueprint_retries_used >= MAX_BLUEPRINT_REPAIR_RETRIES:
                    raise ValueError(
                        f"{error} Automatic blueprint-repair attempts exhausted "
                        f"({MAX_BLUEPRINT_REPAIR_RETRIES})."
                    ) from error
                blueprint_schema_feedback = str(error)
                blueprint_retries_used += 1
                logger.warning(
                    "Feature blueprint response failed schema validation; retrying "
                    "attempt %d/%d: %s",
                    blueprint_retries_used,
                    MAX_BLUEPRINT_REPAIR_RETRIES,
                    error,
                )
                continue
            blueprint_profile = blueprint_completion.profile
            blueprint_model = blueprint_completion.model
            break
        if blueprint is None:
            raise RuntimeError("Feature blueprint generation ended without a validated response.")
    if blueprint.question:
        if (
            blueprint.feature_content
            or blueprint.evidence_paths
            or blueprint.criteria_covered
            or blueprint.artifact_blueprints
        ):
            raise ValueError("The feature blueprint returned both a question and feature content.")
        return json.dumps({
            "analysis": blueprint.analysis,
            "question": blueprint.question,
            "artifacts": [],
            "framework": metadata["frameworkType"],
            "modelProfile": blueprint_profile,
            "model": blueprint_model,
            "frameworkAnalysis": _framework_analysis_payload(metadata, inventory),
        })
    if not blueprint.feature_content:
        raise ValueError("The feature blueprint omitted feature content without asking a question.")

    valid_criteria = {item["id"] for item in criteria_catalog}
    covered_criteria = set(blueprint.criteria_covered)
    unknown_criteria = covered_criteria - valid_criteria
    missing_criteria = valid_criteria - covered_criteria
    if unknown_criteria or missing_criteria:
        raise ValueError(
            "The feature blueprint must cover every known acceptance criterion and no others. "
            f"Unknown: {', '.join(sorted(unknown_criteria)) or '(none)'}; "
            f"missing: {', '.join(sorted(missing_criteria)) or '(none)'}."
        )
    evidence_paths = {
        Path(path.replace("\\", "/")).as_posix()
        for path in blueprint.evidence_paths
    }
    if existing_feature is not None:
        evidence_paths.add(expected_feature_path)
    normalized_sources = {
        Path(path.replace("\\", "/")).as_posix()
        for path in blueprint_source_paths
    }
    unsupported_evidence = sorted(evidence_paths - normalized_sources)
    if not evidence_paths or unsupported_evidence:
        raise ValueError(
            "The feature blueprint cites framework evidence not retrieved for this request: "
            f"{', '.join(unsupported_evidence) or '(none)'}. "
            "Cite only exact paths from the retrieved framework source paths."
        )
    feature_content = model_feature_file(
        blueprint.feature_content,
        root,
        allow_undefined_steps=True,
        wrap_generated=existing_feature is None or has_generated_feature_block,
    )
    if (
        existing_feature is not None
        and not has_generated_feature_block
        and (
            FEATURE_START_MARKER in feature_content
            or FEATURE_END_MARKER in feature_content
        )
    ):
        raise ValueError(
            "The proposal cannot mark user-authored feature content as OASIS-generated."
        )
    if existing_feature is not None and has_generated_feature_block:
        feature_content = replace_generated_feature_block(
            existing_feature,
            feature_content,
        )
    if existing_feature is not None:
        _validate_preserved_content(
            expected_feature_path,
            existing_feature,
            feature_content,
        )
    feature_validation = validate_gherkin_and_typescript(
        framework_path=root,
        feature_content=feature_content,
        definitions=inventory["stepDefinitions"],
    )
    missing_steps: list[str] = []
    reusable_steps: list[dict[str, str]] = []
    for step, matches in zip(feature_validation["steps"], feature_validation["stepMatches"]):
        if len(matches) > 1:
            expressions = [
                inventory["stepDefinitions"][index]["expression"]
                for index in matches
            ]
            raise ValueError(
                f"Gherkin step {step!r} matches multiple existing definitions: "
                + ", ".join(expressions)
            )
        if matches:
            definition_index = matches[0]
            definition = inventory["stepDefinitions"][definition_index]
            reusable_steps.append({
                "step": step,
                "expression": definition["expression"],
                "path": definition["path"],
                "line": str(definition["line"]),
            })
        elif step not in missing_steps:
            missing_steps.append(step)

    def validate_artifact_plan(
        candidate: FeatureBlueprintResponse,
        candidate_source_paths: list[str],
    ) -> list[ArtifactBlueprintResponse]:
        return _validate_artifact_blueprints(
            root=root,
            blueprints=candidate.artifact_blueprints,
            missing_steps=missing_steps,
            allowed_directories=allowed_directories,
            complete_sources=complete_sources,
            source_paths={
                Path(path.replace("\\", "/")).as_posix()
                for path in candidate_source_paths
            },
            criteria_ids=valid_criteria,
            inventory=inventory,
        )

    try:
        artifact_blueprints = validate_artifact_plan(blueprint, blueprint_source_paths)
    except ValueError as error:
        if approved_blueprint is not None:
            raise

        plan_validation_error = error
        plan_repaired = False
        while blueprint_retries_used < MAX_BLUEPRINT_REPAIR_RETRIES:
            blueprint_retries_used += 1
            repair_prompt_parts = list(blueprint_prompt_parts)
            if blueprint_schema_feedback:
                repair_prompt_parts.append(
                    "Previous schema validation feedback:\n" + blueprint_schema_feedback
                )
            repair_prompt_parts.extend([
                "Blueprint planning validation feedback:",
                str(plan_validation_error),
                "Repair only artifact_blueprints. Preserve question, feature_content, "
                "evidence_paths, and criteria_covered exactly; do not change the validated "
                "feature or its citations.",
                "Validated fields to preserve exactly:",
                json.dumps({
                    "question": blueprint.question,
                    "feature_content": blueprint.feature_content,
                    "evidence_paths": blueprint.evidence_paths,
                    "criteria_covered": blueprint.criteria_covered,
                }, ensure_ascii=False, separators=(",", ":")),
                "For each step_definition blueprint, set planned_steps to the exact unmatched "
                "Gherkin step texts assigned to that file and planned_methods to []. For each "
                "page_object blueprint, set planned_steps to [] and planned_methods to only "
                "the new methods required by those unmatched steps. Cover every unmatched step "
                "exactly once and do not include reusable steps.",
            ])
            retry_completion, retry_source_paths = (
                await request_blueprint_completion(repair_prompt_parts)
            )
            try:
                repaired_blueprint = _parse_feature_blueprint(retry_completion.content)
            except ValueError as retry_error:
                plan_validation_error = retry_error
                logger.warning(
                    "Feature blueprint repair response failed validation; "
                    "attempt %d/%d: %s",
                    blueprint_retries_used,
                    MAX_BLUEPRINT_REPAIR_RETRIES,
                    retry_error,
                )
                continue

            if (
                repaired_blueprint.question != blueprint.question
                or repaired_blueprint.feature_content != blueprint.feature_content
                or repaired_blueprint.evidence_paths != blueprint.evidence_paths
                or repaired_blueprint.criteria_covered != blueprint.criteria_covered
            ):
                plan_validation_error = ValueError(
                    "Blueprint repair must preserve question, feature_content, "
                    "evidence_paths, and criteria_covered exactly."
                )
                logger.warning(
                    "Feature blueprint repair changed validated feature fields; "
                    "attempt %d/%d",
                    blueprint_retries_used,
                    MAX_BLUEPRINT_REPAIR_RETRIES,
                )
                continue

            normalized_retry_sources = {
                Path(path.replace("\\", "/")).as_posix()
                for path in retry_source_paths
            }
            unsupported_retry_evidence = sorted(
                evidence_paths - normalized_retry_sources
            )
            if unsupported_retry_evidence:
                plan_validation_error = ValueError(
                    "Blueprint repair no longer has the retrieved evidence paths "
                    "required by the validated feature: "
                    + ", ".join(unsupported_retry_evidence)
                )
                continue

            try:
                repaired_artifact_blueprints = validate_artifact_plan(
                    repaired_blueprint,
                    retry_source_paths,
                )
            except ValueError as retry_error:
                plan_validation_error = retry_error
                logger.warning(
                    "Feature blueprint plan failed validation; retrying "
                    "attempt %d/%d: %s",
                    blueprint_retries_used,
                    MAX_BLUEPRINT_REPAIR_RETRIES,
                    retry_error,
                )
                continue

            blueprint = repaired_blueprint
            blueprint.artifact_blueprints = repaired_artifact_blueprints
            blueprint_source_paths = retry_source_paths
            blueprint_profile = retry_completion.profile
            blueprint_model = retry_completion.model
            artifact_blueprints = repaired_artifact_blueprints
            plan_repaired = True
            break

        if not plan_repaired:
            raise ValueError(
                f"{plan_validation_error} Automatic blueprint-repair attempts exhausted "
                f"({MAX_BLUEPRINT_REPAIR_RETRIES})."
            ) from plan_validation_error
    blueprint.artifact_blueprints = artifact_blueprints

    linked_page_paths: set[str] = set()
    for item in reusable_steps:
        step_marker = f'[{item["path"]}:{item["line"]}]'
        for edge in inventory["callHierarchy"]:
            if edge["from"].endswith(step_marker) and "[" in edge["to"]:
                target_path = edge["to"].rsplit("[", 1)[-1].rstrip("]")
                if target_path.startswith("src/pages/"):
                    linked_page_paths.add(target_path)
    step_file_candidates = sorted({
        definition["path"]
        for definition in inventory["stepDefinitions"]
        if definition["path"] in complete_sources
    })
    page_file_candidates = sorted(linked_page_paths & complete_sources)
    existing_page_file_candidates = sorted({
        record["path"]
        for record in inventory["classes"]
        if record["path"].startswith("src/pages/")
        and record["path"] in complete_sources
    })
    if blueprint_only:
        return json.dumps({
            "analysis": blueprint.analysis,
            "question": None,
            "artifacts": [{
                "path": expected_feature_path,
                "purpose": "Validated Gherkin feature blueprint",
                "operation": "replace" if existing_feature is not None else "create",
                "evidencePaths": sorted(evidence_paths),
                "criteriaCovered": blueprint.criteria_covered,
                "content": feature_content,
                "diff": _diff(
                    expected_feature_path,
                    existing_feature or "",
                    feature_content,
                ),
            }],
            "implementationPlan": {
                "reusableSteps": reusable_steps,
                "missingSteps": missing_steps,
                "artifactBlueprints": [
                    item.model_dump() for item in artifact_blueprints
                ],
                "existingStepFileCandidates": step_file_candidates,
                "linkedPageObjectCandidates": page_file_candidates,
                "existingPageObjectCandidates": existing_page_file_candidates,
                "note": (
                    "Only unmatched steps will be implemented after approval. Existing code "
                    "files are eligible for updates only when their complete source is retrieved."
                ),
            },
            "approvedBlueprint": {
                "blueprint": blueprint.model_dump(),
                "modelProfile": blueprint_profile,
                "model": blueprint_model,
            },
            "framework": metadata["frameworkType"],
            "modelProfile": blueprint_profile,
            "model": blueprint_model,
            "frameworkAnalysis": _framework_analysis_payload(metadata, inventory),
        })

    code_artifacts: list[ProposedArtifact] = []
    implementation_analysis = "All feature steps match existing framework definitions."
    implementation_profile = blueprint_profile
    implementation_model = blueprint_model
    implementation_source_paths = blueprint_source_paths
    implementation_complete_source_paths: set[str] = set()
    if missing_steps:
        reusable_definition_locations = {
            f'{item["path"]}:{item["line"]}'
            for item in reusable_steps
        }
        similar_features: dict[str, set[str]] = {}
        for covered_step in inventory["featureCoverage"]:
            if covered_step["definition"] in reusable_definition_locations:
                feature_path = covered_step["feature"].rsplit(":", 1)[0]
                similar_features.setdefault(feature_path, set()).add(
                    covered_step["expression"]
                )
        implementation_system_prompt = (
                "Implement only the unmatched steps in the validated Gherkin blueprint for the "
                "existing TypeScript, Playwright, and Cucumber framework. Reuse all provided "
                "existing step definitions and page-object methods; do not generate replacements "
                "or duplicate definitions. Add only missing Cucumber step definitions and page "
                "object code required to implement them. Prefer adding to a suitable existing "
                "step-definition or page-object file when its complete source was retrieved; "
                "create a new file only when no suitable existing file is available. Preserve "
                "every existing declaration and "
                "unrelated behavior. Treat [framework_excerpt] and [shared_feature_steps] as "
                "read-only evidence. Only a complete source supplied under [framework_file] may "
                "be an existing-file destination. Reuse shared entry-point methods and create a "
                "new story-specific page object rather than replacing or extending a shared "
                "page object from a partial excerpt. Use only existing destination directories "
                "and exact retrieved source paths as evidence. Never update an existing source "
                "file unless its complete content was supplied. If a required existing source "
                "was not retrieved in full, add the missing implementation in a new step or page "
                "file under an existing src/steps or src/pages directory. Never alter "
                "configuration, dependencies, credentials, "
                "reports, or generated output. Never emit TODO or replace/update comments asking "
                "for an actual selector or locator. Derive UI locators and readiness assertions "
                "from retrieved framework source or supplied DOM/accessibility evidence when "
                "available. Matched user-provided application requirements are valid requested "
                "behavior: for clearly named controls or visible success signals, use the exact "
                "supplied label and matching framework locator patterns to propose a semantic "
                "role/name candidate, and mark its DOM mapping unverified in analysis when it "
                "is not directly evidenced. Do not invent CSS selectors, asset filenames, or "
                "alt text, and do not claim an unverified mapping is confirmed. Ask a concise "
                "question with an empty artifacts array only when required behavior or a named "
                "signal is absent, or no safe candidate can be proposed. Return JSON only."
            )
        implementation_max_tokens = 1400
        retrieved_source_paths = {
            path.replace("\\", "/")
            for path in source_paths
        }
        implementation_source_candidates = list(dict.fromkeys(
            path
            for path in (
                [item["path"] for item in reusable_steps]
                + sorted(similar_features)
                + sorted(linked_page_paths)
                + blueprint_source_paths
            )
            if path.replace("\\", "/") in retrieved_source_paths
        ))
        implementation_metadata = _compact_framework_metadata(
            metadata,
            inventory,
            allowed_directories,
        )
        (
            implementation_prompt,
            implementation_source_paths,
            implementation_response_format,
            implementation_complete_source_paths,
        ) = (
            _bounded_framework_prompt(
                prompt_parts=[
                "Jira story:",
                json.dumps(story, ensure_ascii=False, separators=(",", ":")),
                "Matched application context:",
                json.dumps(application_context or {}, ensure_ascii=False, separators=(",", ":")),
                "Validated feature blueprint:",
                feature_content,
                "Steps and definitions to reuse exactly; module filenames do not imply product ownership:",
                json.dumps(reusable_steps, ensure_ascii=False, separators=(",", ":")),
                "Existing features that reuse those exact definitions; compare only framework "
                "structure and step reuse, never copy their product behavior:",
                json.dumps([
                    {
                        "path": path,
                        "sharedStepExpressions": sorted(expressions),
                    }
                    for path, expressions in sorted(similar_features.items())
                ], ensure_ascii=False, separators=(",", ":")),
                "Only these unmatched step texts require implementation:",
                json.dumps(missing_steps, ensure_ascii=False, separators=(",", ":")),
                "Approved implementation blueprints. Return exactly one artifact for each "
                "planned target and do not add unplanned files:",
                json.dumps(
                    [item.model_dump() for item in artifact_blueprints],
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                "Acceptance-criterion IDs:",
                json.dumps(criteria_catalog, ensure_ascii=False, separators=(",", ":")),
                "Framework guidance:",
                (framework_guidance or "").strip() or "(none)",
                "Exact retrieved framework evidence path allowlist:",
                "__OASIS_RETRIEVED_SOURCE_PATHS__",
                "Existing artifact destination directories (folders only; not citeable):",
                json.dumps(sorted(allowed_directories), ensure_ascii=False, separators=(",", ":")),
                "Retrieved framework evidence excerpts. [framework_excerpt] and "
                "[shared_feature_steps] are read-only; only complete [framework_file] content "
                "may be edited. Excerpts may be abbreviated to fit the model context budget; "
                "cite only paths permitted by the response schema and retrieved-source allowlist:",
                "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__",
                "Compact framework conventions and relevant declarations (metadata summary, not "
                "additional evidence paths):",
                json.dumps(implementation_metadata, ensure_ascii=False, separators=(",", ":")),
                "Return every required field matching the structured response schema. The schema constrains "
                "evidence_paths and criteria_covered to values from this request. Only .ts files "
                "under an existing src/steps or src/pages directory are allowed. Do not select "
                "a destination outside the approved implementation blueprints. Return exactly "
                "one artifact at each approved target path and preserve its planned operation. Do "
                "not add source files, page methods, or step definitions that were not reviewed. "
                "Do not select "
                "an existing source file as an artifact destination unless that exact file is in "
                "the retrieved-source allowlist above and its source content was supplied. When "
                "an existing shared page object is represented only by an excerpt, reuse its "
                "existing methods and put new story-specific behavior in a new page object and "
                "step file. Never emit selector-placeholder comments or invent CSS selectors, "
                "asset filenames, or alt text. For clearly named controls or success signals in "
                "matched user-provided requirements, use the exact label and retrieved framework "
                "locator patterns to propose a semantic role/name candidate; mark the DOM mapping "
                "unverified in analysis if it is not directly evidenced. Ask a question with an "
                "empty artifacts array only when required behavior or a named signal is absent, "
                "or no safe candidate can be proposed. A question must be accompanied by an "
                "empty artifacts array.",
                (
                    "Previous quality-gate feedback; fix these issues and preserve unrelated "
                    "behavior:\n" + repair_feedback
                    if repair_feedback
                    else "No previous quality-gate feedback."
                ),
                ],
                system_prompt=implementation_system_prompt,
                framework_context=framework_context,
                source_paths=implementation_source_candidates,
                model_profile=model_profile,
                max_tokens=implementation_max_tokens,
                response_model=ArtifactProposalResponse,
                criteria_ids=[item["id"] for item in criteria_catalog],
            )
        )
        implementation_completion = await model_router.complete(
            "code_generation",
            system_prompt=implementation_system_prompt,
            user_prompt=implementation_prompt,
            profile_name=model_profile,
            allow_cloud_sharing=allow_cloud_sharing,
            response_format=implementation_response_format,
            max_tokens=implementation_max_tokens,
        )
        if implementation_completion is None:
            raise ValueError(
                "Configure a model with the code_generation capability to implement missing steps."
            )
        implementation_profile = implementation_completion.profile
        implementation_model = implementation_completion.model
        _reject_truncated_completion(implementation_completion, "implementation")
        implementation = _parse_artifact_proposals(implementation_completion.content)
        if implementation.question:
            if implementation.artifacts:
                raise ValueError(
                    "The implementation phase returned both a question and artifact changes."
                )
            if (
                _is_locator_evidence_question(implementation.question)
                and _has_named_user_interface_requirements(application_context)
            ):
                correction = (
                    "\n\nTargeted correction: the matched user-provided application context "
                    "already supplies navigation steps and an exact visible page title. Do not "
                    "ask the user to repeat those requirements. Use the exact supplied labels "
                    "and retrieved framework locator patterns to propose semantic role/name "
                    "candidates; mark any unverified DOM mapping in analysis. Do not invent CSS "
                    "selectors, asset filenames, or alt text. Return the complete JSON response "
                    "again, with planned artifacts when a candidate can be proposed."
                )
                prompt_budget = model_router.prompt_character_budget(
                    "code_generation",
                    profile_name=model_profile,
                    max_tokens=implementation_max_tokens,
                )
                corrected_prompt = implementation_prompt + correction
                if (
                    len(implementation_system_prompt) + len(corrected_prompt)
                    <= prompt_budget
                ):
                    corrected_completion = await model_router.complete(
                        "code_generation",
                        system_prompt=implementation_system_prompt,
                        user_prompt=corrected_prompt,
                        profile_name=model_profile,
                        allow_cloud_sharing=allow_cloud_sharing,
                        response_format=implementation_response_format,
                        max_tokens=implementation_max_tokens,
                    )
                    if corrected_completion is None:
                        raise ValueError(
                            "The configured code_generation model did not return a "
                            "corrected implementation response."
                        )
                    implementation_completion = corrected_completion
                    implementation_profile = corrected_completion.profile
                    implementation_model = corrected_completion.model
                    _reject_truncated_completion(
                        corrected_completion,
                        "corrected implementation",
                    )
                    implementation = _parse_artifact_proposals(
                        corrected_completion.content
                    )
                    if implementation.question and implementation.artifacts:
                        raise ValueError(
                            "The corrected implementation returned both a question and "
                            "artifact changes."
                        )
            if implementation.question:
                return json.dumps({
                    "analysis": f"{blueprint.analysis}\n{implementation.analysis}",
                    "question": implementation.question,
                    "artifacts": [],
                    "framework": metadata["frameworkType"],
                    "modelProfile": implementation_profile,
                    "model": implementation_model,
                    "frameworkAnalysis": _framework_analysis_payload(metadata, inventory),
                })
        if not implementation.artifacts:
            raise ValueError("The implementation phase omitted all unmatched step definitions.")
        expected_paths = [item.path for item in artifact_blueprints]
        proposed_paths = [
            Path(item.path.replace("\\", "/")).as_posix()
            for item in implementation.artifacts
        ]
        if (
            len(proposed_paths) != len(set(proposed_paths))
            or set(proposed_paths) != set(expected_paths)
        ):
            raise ValueError(
                "Implementation artifacts must match the approved blueprint target paths exactly."
            )
        implementation_analysis = implementation.analysis
        code_artifacts = implementation.artifacts

    generated_definitions: list[dict[str, str]] = []
    for artifact in code_artifacts:
        relative_path = Path(artifact.path.replace("\\", "/")).as_posix()
        target = resolve_framework_file(root, relative_path)
        parent = Path(relative_path).parent.as_posix()
        if (
            target.suffix.casefold() != ".ts"
            or parent not in allowed_directories
            or not any(
                parent == base or parent.startswith(base + "/")
                for base in ("src/steps", "src/pages")
            )
        ):
            raise ValueError(
                "Generated TypeScript must target an existing src/steps or src/pages "
                f"directory: {artifact.path}"
            )
        evidence = {
            Path(path.replace("\\", "/")).as_posix()
            for path in artifact.evidence_paths
        }
        available_implementation_sources = {
            Path(path.replace("\\", "/")).as_posix()
            for path in implementation_source_paths
        }
        complete_implementation_sources = {
            Path(path.replace("\\", "/")).as_posix()
            for path in implementation_complete_source_paths
        }
        unsupported = sorted(evidence - available_implementation_sources)
        if not evidence or unsupported:
            raise ValueError(
                f"Proposed artifact {artifact.path} cites framework evidence not retrieved "
                f"for this request: {', '.join(unsupported) or '(none)'}. "
                "Cite only exact paths from the retrieved framework source paths."
            )
        if target.exists() and relative_path not in complete_implementation_sources:
            raise ValueError(
                f"Existing source {relative_path} was not retrieved in full; "
                "refusing to update it."
            )
        existing_expressions = {
            definition["expression"]
            for definition in inventory["stepDefinitions"]
            if definition["path"] == relative_path
        }
        generated_definitions.extend(
            {
                "expression": expression,
                "path": relative_path,
            }
            for match in STEP_DEFINITION_PATTERN.finditer(artifact.content)
            if (expression := match.group("expression").strip()) not in existing_expressions
        )
    generated_expressions = {item["expression"] for item in generated_definitions}
    if len(generated_expressions) != len(generated_definitions):
        raise ValueError("Generated artifacts contain duplicate Cucumber step definitions.")

    combined_definitions = inventory["stepDefinitions"] + generated_definitions
    try:
        validation = validate_gherkin_and_typescript(
            framework_path=root,
            feature_content=feature_content,
            definitions=combined_definitions,
            typescript_artifacts=[
                {"path": artifact.path, "content": artifact.content}
                for artifact in code_artifacts
            ],
        )
    except UnresolvedSelectorPlaceholderError as error:
        if (
            repair_feedback
            and "unresolved selector placeholder" in repair_feedback.casefold()
        ):
            planned_steps = "; ".join(missing_steps)
            return json.dumps({
                "analysis": (
                    f"{blueprint.analysis}\n"
                    "Implementation paused because the candidate still contains an "
                    "unresolved selector placeholder."
                ),
                "question": (
                    f"The candidate still contains an unresolved selector placeholder at "
                    f"{error.path}:{error.line_number}. Retrieved framework evidence does "
                    "not establish the locator for the affected UI step(s): "
                    f"{planned_steps}. Add non-sensitive DOM/accessibility evidence (such "
                    "as the observed role and accessible name or a relevant HTML/ARIA "
                    "snippet) in Framework Guidance, then prepare context and review a "
                    "fresh blueprint. No framework files were changed."
                ),
                "artifacts": [],
                "framework": metadata["frameworkType"],
                "modelProfile": implementation_profile,
                "model": implementation_model,
                "frameworkAnalysis": _framework_analysis_payload(metadata, inventory),
            })
        raise
    generated_definition_indices: set[int] = set()
    for step, matches in zip(validation["steps"], validation["stepMatches"]):
        if len(matches) != 1:
            raise ValueError(
                f"Gherkin step {step!r} must resolve to exactly one existing or generated "
                f"definition; found {len(matches)}."
            )
        if step in missing_steps:
            generated_matches = [
                index
                for index in matches
                if index >= len(inventory["stepDefinitions"])
            ]
            if not generated_matches:
                raise ValueError(
                    f"Generated artifacts did not implement unmatched Gherkin step {step!r}."
                )
            generated_definition_indices.update(generated_matches)
    expected_generated_indices = set(range(
        len(inventory["stepDefinitions"]),
        len(combined_definitions),
    ))
    if generated_definition_indices != expected_generated_indices:
        raise ValueError(
            "Generated Cucumber definitions were unused or did not match the feature blueprint."
        )
    validate_proposed_artifacts(str(root), [
        {"path": artifact.path, "content": artifact.content}
        for artifact in code_artifacts
    ])

    valid_criteria = {item["id"] for item in criteria_catalog}
    implementation_criteria = {
        criterion
        for artifact in code_artifacts
        for criterion in artifact.criteria_covered
    }
    unknown_criteria = implementation_criteria - valid_criteria
    if unknown_criteria:
        raise ValueError(
            "The implementation phase cited unknown acceptance criteria: "
            + ", ".join(sorted(unknown_criteria))
        )

    artifacts: list[dict[str, object]] = [{
        "path": expected_feature_path,
        "purpose": "Validated Gherkin feature blueprint",
        "evidencePaths": sorted(evidence_paths),
        "criteriaCovered": blueprint.criteria_covered,
        "content": feature_content,
    }]
    for artifact in code_artifacts:
        artifacts.append({
            "path": Path(artifact.path.replace("\\", "/")).as_posix(),
            "purpose": artifact.purpose,
            "evidencePaths": [
                Path(path.replace("\\", "/")).as_posix()
                for path in artifact.evidence_paths
            ],
            "criteriaCovered": artifact.criteria_covered,
            "content": artifact.content,
        })
    return json.dumps({
        "analysis": f"{blueprint.analysis}\n{implementation_analysis}",
        "question": None,
        "artifacts": artifacts,
        "framework": metadata["frameworkType"],
        "modelProfile": implementation_profile,
        "model": implementation_model,
        "frameworkAnalysis": _framework_analysis_payload(metadata, inventory),
    })


@mcp.tool()
async def propose_test_artifacts(
    framework_path: str,
    story: dict[str, object],
    framework_context: str,
    source_paths: list[str],
    destination_paths: list[str],
    application_context: dict[str, Any] | None = None,
    include_framework_context: bool = False,
    allow_cloud_sharing: bool = False,
    framework_guidance: str | None = None,
    model_profile: str | None = None,
    indexed_framework_fingerprint: str | None = None,
    repair_feedback: str | None = None,
    blueprint_only: bool = False,
    approved_blueprint: dict[str, Any] | None = None,
) -> str:
    """Propose framework-specific test artifacts without writing to the framework."""
    root = resolve_framework_directory(framework_path)
    if not framework_context.strip() or not source_paths:
        raise ValueError(
            "No relevant framework source was retrieved. OASIS will not guess framework conventions."
        )
    if not include_framework_context:
        raise ValueError(
            "Framework context sharing must be enabled before source evidence is sent to a model."
        )
    if framework_guidance and len(framework_guidance) > 4000:
        raise ValueError("Framework guidance must be 4000 characters or fewer.")
    if repair_feedback and len(repair_feedback) > 4000:
        raise ValueError("Generation repair feedback must be 4000 characters or fewer.")
    metadata, inventory = _generation_metadata(
        root,
        indexed_framework_fingerprint,
    )
    artifact_type = metadata["frameworkType"]
    if (blueprint_only or approved_blueprint is not None) and artifact_type != "playwright-cucumber":
        raise ValueError(
            "The reviewed blueprint workflow is currently supported only for Playwright/Cucumber frameworks."
        )
    normalized_sources = {Path(path.replace("\\", "/")).as_posix() for path in source_paths}
    if not normalized_sources.issubset(set(inventory["files"])):
        raise ValueError(
            "Retrieved framework evidence contains paths not found in the selected framework."
        )
    validate_framework_context(
        framework_context,
        inventory,
        expected_paths=normalized_sources,
    )
    if (
        artifact_type == "playwright-cucumber"
        and not blueprint_only
        and approved_blueprint is None
    ):
        raise ValueError(
            "A reviewed feature blueprint is required before generating Cucumber "
            "implementation artifacts. Request blueprint_only first, then provide "
            "the approved_blueprint."
        )
    if artifact_type == "playwright-cucumber" and not blueprint_only:
        blueprint = approved_blueprint.get("blueprint")
        approval_token = approved_blueprint.get("approvalToken")
        if (
            not isinstance(blueprint, dict)
            or not isinstance(approval_token, str)
            or not verify_blueprint_approval(
                approval_token,
                str(story.get("id", "")),
                str(root),
                blueprint,
            )
        ):
            raise ValueError(
                "The feature blueprint approval could not be verified. "
                "Obtain user approval through the OASIS review workflow."
            )
    raw_criteria = story.get("acceptanceCriteria", [])
    if not isinstance(raw_criteria, list):
        raw_criteria = []
    acceptance_criteria = [
        item.strip()
        for item in raw_criteria
        if isinstance(item, str) and item.strip()
    ]
    criteria_catalog = [
        {"id": f"AC{index + 1}", "criterion": criterion}
        for index, criterion in enumerate(acceptance_criteria)
    ]
    normalized_destinations = {
        Path(path.replace("\\", "/")).as_posix()
        for path in destination_paths
    }
    allowed_directories: set[str] = set()
    for path in normalized_destinations:
        if path in inventory["files"]:
            allowed_directories.add(Path(path).parent.as_posix())
            continue
        directory = resolve_framework_file(root, path)
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError(
                f"Framework destination is neither an indexed file nor an existing directory: {path}"
            )
        allowed_directories.add(path)
    expected_feature_path = (
        default_artifact_path(root, story, application_context)
        if artifact_type == "playwright-cucumber"
        else None
    )
    if expected_feature_path:
        return await _propose_cucumber_artifacts(
            root=root,
            story=story,
            framework_context=framework_context,
            source_paths=source_paths,
            application_context=application_context,
            framework_guidance=framework_guidance,
            model_profile=model_profile,
            allow_cloud_sharing=allow_cloud_sharing,
            repair_feedback=repair_feedback,
            metadata=metadata,
            inventory=inventory,
            criteria_catalog=criteria_catalog,
            allowed_directories=allowed_directories,
            expected_feature_path=expected_feature_path,
            blueprint_only=blueprint_only,
            approved_blueprint=approved_blueprint,
        )

    generic_max_tokens = 1600
    generic_metadata = _compact_framework_metadata(
        metadata,
        inventory,
        allowed_directories,
    )
    (
        generic_prompt,
        generic_source_paths,
        generic_response_format,
        _,
    ) = (
        _bounded_framework_prompt(
            prompt_parts=[
                f"Detected framework type: {artifact_type}",
                "Mocked Jira story:",
                json.dumps(story, ensure_ascii=False, separators=(",", ":")),
                "Acceptance-criterion IDs. Cover every criterion in proposed scenarios or "
                "return a product question and no artifacts:",
                json.dumps(criteria_catalog, ensure_ascii=False, separators=(",", ":")),
                "Matched application context (authoritative user-provided product requirements; "
                "use it without asking the user to repeat known behavior):",
                json.dumps(application_context or {}, ensure_ascii=False, separators=(",", ":")),
                "User framework guidance (not a source of application facts):",
                (framework_guidance or "").strip() or "(none)",
                "Framework evidence path allowlist. This is the complete set of values permitted "
                "in evidence_paths; use exact relative paths only:",
                "__OASIS_RETRIEVED_SOURCE_PATHS__",
                "Allowed artifact destination directories (folders only; not evidence and never "
                "citeable):",
                json.dumps(sorted(allowed_directories), ensure_ascii=False, separators=(",", ":")),
                "Retrieved framework evidence excerpts. Excerpts may be abbreviated to fit the "
                "model context budget; cite only paths permitted by the response schema and "
                "retrieved-source allowlist:",
                "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__",
                "Mandatory persisted OASIS framework metadata, refreshed for this request "
                "and fingerprint-matched to the Graph RAG index. Follow its runner, feature, "
                "step-definition, page-object, hook, and call-hierarchy specifications. A "
                "missing story-specific feature, page object, or step is a coverage gap to "
                "implement, not a reason to block generation. Ask only for essential product "
                "behavior or navigation absent from both the story and matched application "
                "context:",
                json.dumps(generic_metadata, ensure_ascii=False, separators=(",", ":")),
                "Return every required field matching the structured response schema. The schema constrains "
                "evidence_paths and criteria_covered to values from this request. "
                "Propose only files directly supported by the evidence. Prefer an existing "
                "framework pattern; do not generate a runnable-looking artifact when it "
                "requires unknown application behavior. A question must be accompanied by "
                "an empty artifacts array.",
                (
                    "Previous candidate validation feedback. Correct only these issues and "
                    "preserve unrelated framework behavior:\n" + repair_feedback
                    if repair_feedback
                    else "No previous validation failure was supplied."
                ),
            ],
            system_prompt=SYSTEM_PROMPT,
            framework_context=framework_context,
            source_paths=source_paths,
            model_profile=model_profile,
            max_tokens=generic_max_tokens,
            response_model=ArtifactProposalResponse,
            criteria_ids=[item["id"] for item in criteria_catalog],
        )
    )
    completion = await model_router.complete(
        "code_generation",
        system_prompt=SYSTEM_PROMPT,
        user_prompt=generic_prompt,
        profile_name=model_profile,
        allow_cloud_sharing=allow_cloud_sharing,
        response_format=generic_response_format,
        max_tokens=generic_max_tokens,
    )
    if completion is None:
        raise ValueError("Configure a model with the code_generation capability to generate artifacts.")

    _reject_truncated_completion(completion, "artifact-proposal")
    normalized_sources = {
        Path(path.replace("\\", "/")).as_posix()
        for path in generic_source_paths
    }
    response = _parse_artifact_proposals(completion.content)
    if response.question and response.artifacts:
        raise ValueError("The generation model returned both a question and artifact changes.")
    valid_criteria = {item["id"] for item in criteria_catalog}
    covered_criteria = {
        criterion
        for artifact in response.artifacts
        for criterion in artifact.criteria_covered
    }
    unknown_criteria = covered_criteria - valid_criteria
    if unknown_criteria:
        raise ValueError(
            "The generation model cited unknown acceptance criteria: "
            + ", ".join(sorted(unknown_criteria))
        )
    missing_criteria = valid_criteria - covered_criteria
    if response.artifacts and missing_criteria:
        raise ValueError(
            "Generated artifacts do not explicitly cover all acceptance criteria: "
            + ", ".join(sorted(missing_criteria))
        )

    for artifact in response.artifacts:
        normalized_path = Path(artifact.path.replace("\\", "/")).as_posix()
        if (
            expected_feature_path
            and Path(normalized_path).suffix.casefold() == ".feature"
            and normalized_path != expected_feature_path
        ):
            raise ValueError(
                "Proposed feature path does not follow the selected framework's "
                f"story-specific naming convention; expected {expected_feature_path}."
            )

    validate_proposed_artifacts(str(root), [
        {
            "path": artifact.path,
            "content": artifact.content,
        }
        for artifact in response.artifacts
    ])
    for artifact in response.artifacts:
        evidence = {Path(path.replace("\\", "/")).as_posix() for path in artifact.evidence_paths}
        unsupported_evidence = sorted(evidence - normalized_sources)
        if not evidence or unsupported_evidence:
            raise ValueError(
                f"Proposed artifact {artifact.path} cites framework evidence not retrieved "
                f"for this request: {', '.join(unsupported_evidence) or '(none)'}. "
                "Cite only exact paths from the retrieved framework source paths."
            )
        target = resolve_framework_file(root, artifact.path)
        if Path(artifact.path.replace("\\", "/")).parent.as_posix() not in allowed_directories:
            raise ValueError(
                f"Proposed artifact destination is not an existing framework source directory: "
                f"{artifact.path}"
            )
        if target.suffix.casefold() not in {".feature", ".ts", ".js", ".mjs", ".cjs", ".py"}:
            raise ValueError(f"Proposed artifact has an unsupported source type: {artifact.path}")
        if len(artifact.content.encode("utf-8")) > 256 * 1024:
            raise ValueError(f"Proposed artifact exceeds the 256 KiB limit: {artifact.path}")

    definitions = set()
    for artifact in response.artifacts:
        if Path(artifact.path).suffix.casefold() in {".ts", ".js", ".mjs", ".cjs"}:
            definitions.update(
                match.group("expression").strip()
                for match in STEP_DEFINITION_PATTERN.finditer(artifact.content)
            )
    validated_artifacts: list[dict[str, object]] = []
    for artifact in response.artifacts:
        path = Path(artifact.path)
        content = artifact.content
        if path.suffix.casefold() == ".feature":
            content = model_feature_file(
                content,
                root,
                additional_definitions=definitions,
            )
        validated_artifacts.append({
            "path": path.as_posix(),
            "purpose": artifact.purpose,
            "evidencePaths": [Path(item.replace("\\", "/")).as_posix() for item in artifact.evidence_paths],
            "criteriaCovered": artifact.criteria_covered,
            "content": content,
        })

    return json.dumps({
        "analysis": response.analysis,
        "question": response.question,
        "artifacts": validated_artifacts,
        "framework": artifact_type,
        "modelProfile": completion.profile,
        "model": completion.model,
        "frameworkAnalysis": _framework_analysis_payload(metadata, inventory),
    })


@mcp.tool()
async def generate_test_artifact(
    framework_path: str,
    story: dict[str, object],
    output_path: str | None = None,
    framework_guidance: str | None = None,
    model_profile: str | None = None,
    framework_context: str | None = None,
    include_framework_context: bool = False,
    allow_cloud_sharing: bool = False,
    indexed_framework_fingerprint: str | None = None,
) -> str:
    """Prepare a test artifact preview without writing to the framework."""
    if not include_framework_context or not framework_context:
        raise ValueError(
            "Framework context sharing must be enabled and retrieved source evidence supplied "
            "before generation."
        )
    root = resolve_framework_directory(framework_path)
    metadata, inventory = _generation_metadata(
        root,
        indexed_framework_fingerprint,
    )
    artifact_type = metadata["frameworkType"]
    validate_framework_context(framework_context, inventory)
    if artifact_type == "playwright-cucumber":
        raise ValueError(
            "One-shot Cucumber generation is disabled. Use propose_test_artifacts "
            "to create a feature blueprint, obtain user approval, and then generate "
            "implementation artifacts."
        )
    application_context = application_context_for_story(story)
    expected_path = default_artifact_path(root, story, application_context)
    relative_path = output_path or expected_path
    if artifact_type == "playwright-cucumber" and relative_path != expected_path:
        raise ValueError(
            "The feature path must follow the selected framework's "
            f"story-specific naming convention: {expected_path}."
        )
    target = resolve_framework_file(root, relative_path)
    if target.exists():
        raise ValueError(f"Refusing to overwrite an existing artifact: {relative_path}")
    if artifact_type == "playwright-cucumber" and target.suffix.lower() != ".feature":
        raise ValueError("The detected Playwright/Cucumber framework requires a .feature artifact.")
    if artifact_type == "pytest" and target.suffix.lower() != ".py":
        raise ValueError("The detected pytest framework requires a .py artifact.")

    system_prompt = (
        CUCUMBER_SYSTEM_PROMPT
        if artifact_type == "playwright-cucumber"
        else SYSTEM_PROMPT
    )
    legacy_max_tokens = 1200
    source_paths = list(dict.fromkeys(
        section.source for section in framework_context_sections(framework_context)
    ))
    context_placeholder = "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__"
    prompt_template = build_test_prompt(
        story,
        action="Generate a new test artifact.",
        framework_guidance=framework_guidance,
        framework_context=context_placeholder,
    )
    metadata_summary = json.dumps({
        "frameworkType": artifact_type,
        "featureFileCount": len(inventory["features"]),
        "stepDefinitionCount": len(inventory["stepDefinitions"]),
        "pageObjectCount": len(metadata["pageObjects"]),
        "hookCount": len(metadata["hooks"]),
    }, ensure_ascii=False, separators=(",", ":"))
    prompt_budget = model_router.prompt_character_budget(
        "code_generation",
        profile_name=model_profile,
        max_tokens=legacy_max_tokens,
    )
    fixed_prompt = (
        prompt_template.replace(context_placeholder, "")
        + "\nCompact verified framework summary:\n"
        + metadata_summary
    )
    evidence_budget = prompt_budget - len(system_prompt) - len(fixed_prompt)
    bounded_context, _ = compact_framework_context(
        framework_context,
        source_paths,
        evidence_budget,
    )
    if not bounded_context:
        raise ValueError(
            "The required story and framework instructions leave no room for retrieved "
            "framework evidence within the selected model's context window."
        )
    user_prompt = (
        prompt_template.replace(context_placeholder, bounded_context)
        + "\nCompact verified framework summary:\n"
        + metadata_summary
    )
    completion = await model_router.complete(
        "code_generation",
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        profile_name=model_profile,
        allow_cloud_sharing=allow_cloud_sharing,
        max_tokens=legacy_max_tokens,
    )
    if artifact_type == "playwright-cucumber" and completion is None:
        raise ValueError(
            "The offline template supports pytest only. Configure a model to generate "
            "Playwright/Cucumber artifacts."
        )
    if completion and completion.finish_reason == "length":
        raise ValueError(
            "The generation model truncated the artifact at the output-token limit."
        )
    artifact_content = (
        model_feature_file(completion.content, root)
        if artifact_type == "playwright-cucumber" and completion
        else model_test_file(completion.content)
        if completion
        else new_test_file(story)
    )
    return json.dumps({
        "artifactPath": target.relative_to(root).as_posix(),
        "artifactContent": artifact_content,
        "framework": artifact_type,
        "modelProfile": completion.profile if completion else "offline-template",
        "model": completion.model if completion else None,
        "written": False,
        "requiresApproval": True,
        "frameworkAnalysis": {
            "fileCount": len(inventory["files"]),
            "classCount": len(inventory["classes"]),
            "methodCount": len(inventory["methods"]),
            "stepDefinitionCount": len(inventory["stepDefinitions"]),
            "callHierarchy": inventory["callHierarchy"],
            **framework_metadata_summary(metadata),
        },
    })


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
