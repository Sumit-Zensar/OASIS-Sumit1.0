from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from oasis.framework import (
    default_artifact_path,
    model_test_file,
    model_feature_file,
    new_test_file,
    resolve_framework_directory,
    resolve_framework_file,
    STEP_DEFINITION_PATTERN,
)
from oasis.framework_analysis import (
    validate_framework_context,
    validate_proposed_artifacts,
)
from oasis.framework_context import (
    compact_framework_context,
    framework_context_sections,
)
from oasis.framework_metadata import (
    framework_metadata_summary,
    refresh_framework_metadata,
)
from oasis.generation_validation import validate_gherkin_and_typescript
from oasis.knowledge import application_context_for_story
from oasis.models import (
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


class FeatureBlueprintResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis: str = Field(min_length=1, max_length=1000)
    question: str | None = Field(max_length=1000)
    feature_content: str | None = Field(max_length=16 * 1024)
    evidence_paths: list[str] = Field(max_length=8)
    criteria_covered: list[str] = Field(max_length=32)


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
) -> tuple[str, list[str], dict[str, Any]]:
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
    return user_prompt, bounded_sources, response_format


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
) -> str:
    if (
        Path(expected_feature_path).suffix.casefold() != ".feature"
        or Path(expected_feature_path).parent.as_posix() not in allowed_directories
    ):
        raise ValueError(
            "The feature blueprint destination is not an existing framework feature directory."
        )
    feature_target = resolve_framework_file(root, expected_feature_path)
    if feature_target.exists():
        raise ValueError(
            f"Refusing to overwrite an existing feature file: {expected_feature_path}"
        )

    blueprint_system_prompt = (
        "Write one concise Gherkin feature for the Jira story and cover every acceptance "
        "criterion. Treat user-provided requirements as requested behavior; use framework "
        "evidence only for existing conventions and steps. Do not add optional checks or invent "
        "selectors, routes, or readiness signals. Ask only if essential requested behavior is "
        "missing. Return JSON only."
    )
    blueprint_max_tokens = 1400
    blueprint_evidence = _blueprint_framework_evidence(framework_context, source_paths)
    compact_application_context = _blueprint_application_context(application_context)
    blueprint_story = {
        "id": story.get("id"),
        "title": story.get("title"),
        "description": story.get("description"),
        "acceptanceCriteria": criteria_catalog,
    }
    blueprint_prompt, blueprint_source_paths, blueprint_response_format = (
        _bounded_framework_prompt(
            prompt_parts=[
                f"Framework: {metadata['frameworkType']}; feature destination: {expected_feature_path}",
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
                "Relevant existing Gherkin example and reusable step expressions:",
                "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__",
                "Exact retrieved source paths you may cite:",
                "__OASIS_RETRIEVED_SOURCE_PATHS__",
                "Return exactly one outcome. Success: question=null, feature_content is the "
                "complete Gherkin feature, and both lists contain the exact required values. "
                "Clarification: question explains missing essential behavior, feature_content=null, "
                "and both lists are empty. Never return both a question and feature_content. "
                "Do not add optional title, URL, branding, or metadata checks. Return JSON only.",
                (
                    "Repair feedback:\n" + repair_feedback
                    if repair_feedback
                    else "No prior repair feedback."
                ),
            ],
            system_prompt=blueprint_system_prompt,
            framework_context=blueprint_evidence,
            source_paths=source_paths,
            model_profile=model_profile,
            max_tokens=blueprint_max_tokens,
            response_model=FeatureBlueprintResponse,
            criteria_ids=[item["id"] for item in criteria_catalog],
        )
    )
    blueprint_completion = await model_router.complete(
        "code_generation",
        system_prompt=blueprint_system_prompt,
        user_prompt=blueprint_prompt,
        profile_name=model_profile,
        allow_cloud_sharing=allow_cloud_sharing,
        response_format=blueprint_response_format,
        max_tokens=blueprint_max_tokens,
    )
    if blueprint_completion is None:
        raise ValueError(
            "Configure a model with the code_generation capability to create a feature blueprint."
        )
    _reject_truncated_completion(blueprint_completion, "feature-blueprint")
    blueprint = _parse_feature_blueprint(blueprint_completion.content)
    if blueprint.question:
        if blueprint.feature_content or blueprint.evidence_paths or blueprint.criteria_covered:
            raise ValueError("The feature blueprint returned both a question and feature content.")
        return json.dumps({
            "analysis": blueprint.analysis,
            "question": blueprint.question,
            "artifacts": [],
            "framework": metadata["frameworkType"],
            "modelProfile": blueprint_completion.profile,
            "model": blueprint_completion.model,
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

    code_artifacts: list[ProposedArtifact] = []
    implementation_analysis = "All feature steps match existing framework definitions."
    implementation_profile = blueprint_completion.profile
    implementation_model = blueprint_completion.model
    implementation_source_paths = blueprint_source_paths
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
                "object code required to implement them. Preserve every existing declaration and "
                "unrelated behavior. Use only existing destination directories and exact retrieved "
                "source paths as evidence. Never alter configuration, dependencies, credentials, "
                "reports, or generated output. Ask a concise question only if essential product "
                "behavior remains unknown; then return no artifacts. Return JSON only."
            )
        implementation_max_tokens = 1400
        retrieved_source_paths = {
            path.replace("\\", "/")
            for path in source_paths
        }
        implementation_source_candidates = list(dict.fromkeys(
            path
            for path in [item["path"] for item in reusable_steps] + blueprint_source_paths
            if path.replace("\\", "/") in retrieved_source_paths
        ))
        implementation_metadata = _compact_framework_metadata(
            metadata,
            inventory,
            allowed_directories,
        )
        implementation_prompt, implementation_source_paths, implementation_response_format = (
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
                "Acceptance-criterion IDs:",
                json.dumps(criteria_catalog, ensure_ascii=False, separators=(",", ":")),
                "Framework guidance:",
                (framework_guidance or "").strip() or "(none)",
                "Exact retrieved framework evidence path allowlist:",
                "__OASIS_RETRIEVED_SOURCE_PATHS__",
                "Existing artifact destination directories (folders only; not citeable):",
                json.dumps(sorted(allowed_directories), ensure_ascii=False, separators=(",", ":")),
                "Retrieved framework evidence excerpts. Excerpts may be abbreviated to fit the "
                "model context budget; cite only paths permitted by the response schema and "
                "retrieved-source allowlist:",
                "__OASIS_RETRIEVED_FRAMEWORK_CONTEXT__",
                "Compact framework conventions and relevant declarations (metadata summary, not "
                "additional evidence paths):",
                json.dumps(implementation_metadata, ensure_ascii=False, separators=(",", ":")),
                "Return every required field matching the structured response schema. The schema constrains "
                "evidence_paths and criteria_covered to values from this request. Only .ts files "
                "under an existing src/steps or src/pages directory are allowed. A question "
                "must be accompanied by an empty artifacts array.",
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
        unsupported = sorted(evidence - available_implementation_sources)
        if not evidence or unsupported:
            raise ValueError(
                f"Proposed artifact {artifact.path} cites framework evidence not retrieved "
                f"for this request: {', '.join(unsupported) or '(none)'}. "
                "Cite only exact paths from the retrieved framework source paths."
            )
        if target.exists() and relative_path not in available_implementation_sources:
            raise ValueError(
                f"Existing source {relative_path} was not retrieved; refusing to update it."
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
    validation = validate_gherkin_and_typescript(
        framework_path=root,
        feature_content=feature_content,
        definitions=combined_definitions,
        typescript_artifacts=[
            {"path": artifact.path, "content": artifact.content}
            for artifact in code_artifacts
        ],
    )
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
        )

    generic_max_tokens = 1600
    generic_metadata = _compact_framework_metadata(
        metadata,
        inventory,
        allowed_directories,
    )
    generic_prompt, generic_source_paths, generic_response_format = (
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
