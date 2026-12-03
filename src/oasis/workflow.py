from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from oasis.cli import call_mcp
from oasis.knowledge import (
    MAX_SOURCE_BYTES,
    application_context_for_story,
    index_framework,
    retrieve_framework_context,
)
from oasis.framework import (
    default_artifact_path,
    resolve_framework_directory,
    resolve_framework_file,
)
from oasis.framework_metadata import load_framework_metadata
from oasis.framework_context import framework_context_for_sources


def _framework_context_for_sources(
    context: str,
    source_paths: list[str],
) -> str:
    return framework_context_for_sources(context, source_paths)


class OasisState(TypedDict, total=False):
    action: Literal["generate", "update"]
    story_id: str
    framework_path: str
    artifact_path: str
    output_path: str | None
    framework_guidance: str | None
    model_profile: str | None
    include_framework_context: bool
    allow_cloud_sharing: bool
    story: dict[str, Any]
    framework_context: str
    knowledge_summary: dict[str, Any]
    framework_metadata: dict[str, Any]
    result: Any


async def _load_story(state: OasisState) -> dict[str, Any]:
    stories = await call_mcp("jira", "list_user_stories", {})
    story = next((item for item in stories if item["id"] == state["story_id"]), None)
    if story is None:
        raise ValueError(f"No mocked Jira story found with ID {state['story_id']}.")
    return {"story": story}


async def _retrieve_framework(state: OasisState) -> dict[str, Any]:
    summary = await asyncio.to_thread(index_framework, state["framework_path"])
    metadata = summary.get("frameworkMetadata")
    if (
        not isinstance(metadata, dict)
        or metadata.get("metadataComplete") is not True
        or not isinstance(metadata.get("metadataFingerprint"), str)
    ):
        raise ValueError(
            "Framework metadata was missing or incomplete during Graph RAG indexing; "
            "the artifact pipeline cannot continue."
        )
    story = state["story"]
    question = "\n".join([
        str(story.get("id", "")),
        str(story.get("title", "")),
        str(story.get("description", "")),
        *(str(item) for item in story.get("acceptanceCriteria", [])),
    ])
    retrieved = await asyncio.to_thread(
        retrieve_framework_context,
        state["framework_path"],
        question,
    )
    return {
        "framework_context": retrieved["context"],
        "knowledge_summary": {
            **summary,
            "matches": retrieved["matches"],
            "frameworkContextSharingAuthorized": state.get(
                "include_framework_context",
                False,
            ),
        },
        "framework_metadata": metadata,
    }


async def _dispatch_action(state: OasisState) -> dict[str, Any]:
    action = state["action"]
    server, tool = (
        ("generate", "generate_test_artifact")
        if action == "generate"
        else ("update", "update_test_artifact")
    )
    arguments: dict[str, Any] = {
        "framework_path": state["framework_path"],
        "story": state["story"],
        "include_framework_context": state.get("include_framework_context", False),
    }
    metadata = state.get("framework_metadata")
    if not isinstance(metadata, dict) or not isinstance(
        metadata.get("metadataFingerprint"),
        str,
    ):
        raise ValueError(
            "Framework metadata was not created during Graph RAG indexing; "
            "the artifact pipeline cannot continue."
        )
    arguments["indexed_framework_fingerprint"] = metadata["metadataFingerprint"]
    if action == "generate" and state.get("output_path"):
        arguments["output_path"] = state["output_path"]
    if action == "update":
        arguments["artifact_path"] = state["artifact_path"]
    for key in ("framework_guidance", "model_profile"):
        if state.get(key):
            arguments[key] = state[key]
    if state.get("allow_cloud_sharing"):
        arguments["allow_cloud_sharing"] = True
    if state.get("include_framework_context"):
        arguments["framework_context"] = state["framework_context"]
    result = await call_mcp(server, tool, arguments)
    if isinstance(result, dict):
        result = {**result, "knowledge": state["knowledge_summary"]}
    return {"result": result}


@lru_cache(maxsize=1)
def _workflow_graph():
    graph = StateGraph(OasisState)
    graph.add_node("jira_story", _load_story)
    graph.add_node("framework_graph_rag", _retrieve_framework)
    graph.add_node("mcp_action", _dispatch_action)
    graph.add_edge(START, "jira_story")
    graph.add_edge("jira_story", "framework_graph_rag")
    graph.add_edge("framework_graph_rag", "mcp_action")
    graph.add_edge("mcp_action", END)
    return graph.compile()


async def run_story_workflow(
    *,
    action: Literal["generate", "update"],
    story_id: str,
    framework_path: str,
    artifact_path: str | None = None,
    output_path: str | None = None,
    framework_guidance: str | None = None,
    model_profile: str | None = None,
    include_framework_context: bool = False,
    allow_cloud_sharing: bool = False,
) -> Any:
    if not include_framework_context:
        raise ValueError(
            "Framework-context sharing must be enabled before generation or update. "
            "OASIS will not call a model without retrieved framework evidence."
        )
    state: OasisState = {
        "action": action,
        "story_id": story_id,
        "framework_path": framework_path,
        "include_framework_context": include_framework_context,
        "allow_cloud_sharing": allow_cloud_sharing,
    }
    if artifact_path:
        state["artifact_path"] = artifact_path
    if output_path:
        state["output_path"] = output_path
    if framework_guidance:
        state["framework_guidance"] = framework_guidance
    if model_profile:
        state["model_profile"] = model_profile
    result = await _workflow_graph().ainvoke(state)
    return result["result"]


async def propose_story_artifacts(
    *,
    story_id: str,
    framework_path: str,
    include_framework_context: bool = False,
    framework_guidance: str | None = None,
    model_profile: str | None = None,
    allow_cloud_sharing: bool = False,
    progress: Callable[[str, int, str], None] | None = None,
    prepared_context: dict[str, Any] | None = None,
    repair_feedback: str | None = None,
    blueprint_only: bool = False,
    approved_blueprint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    context = prepared_context or await prepare_story_artifacts_context(
        story_id=story_id,
        framework_path=framework_path,
        progress=progress,
    )
    story = context["story"]
    application_context = context["application_context"]
    retrieved = context["retrieved"]
    summary = context["summary"]
    metadata_summary = context["metadata_summary"]
    root = Path(context["framework_path"])
    source_paths = context["source_paths"]
    destination_paths = context["destination_paths"]

    if progress:
        progress(
            "Requesting a framework-validated artifact proposal from Generate MCP.",
            45,
            "model-proposal",
        )
    arguments: dict[str, Any] = {
        "framework_path": str(root),
        "story": story,
        "application_context": application_context,
        "framework_context": retrieved["context"],
        "source_paths": source_paths,
        "destination_paths": destination_paths,
        "include_framework_context": include_framework_context,
        "allow_cloud_sharing": allow_cloud_sharing,
        "blueprint_only": blueprint_only,
        "indexed_framework_fingerprint": metadata_summary["metadataFingerprint"],
    }
    if approved_blueprint is not None:
        arguments["approved_blueprint"] = approved_blueprint
    if framework_guidance:
        arguments["framework_guidance"] = framework_guidance
    if model_profile:
        arguments["model_profile"] = model_profile
    if repair_feedback:
        arguments["repair_feedback"] = repair_feedback
    generated = await call_mcp("generate", "propose_test_artifacts", arguments)
    if progress:
        progress(
            "Generate MCP returned; validating the candidate and preparing it for review.",
            70,
            "candidate-validation",
        )
    return {
        **generated,
        "story": story,
        "knowledge": {
            **summary,
            "matches": retrieved["matches"],
        },
        "sourcePaths": source_paths,
        "destinationPaths": destination_paths,
    }


async def prepare_story_artifacts_context(
    *,
    story_id: str,
    framework_path: str,
    progress: Callable[[str, int, str], None] | None = None,
) -> dict[str, Any]:
    if progress:
        progress(
            "Fetching the selected story from the mocked Jira MCP.",
            10,
            "fetch-story",
        )
    story = await call_mcp(
        "jira",
        "get_user_story",
        {"story_id": story_id.strip().upper()},
    )
    application_context = application_context_for_story(story)
    root = await asyncio.to_thread(resolve_framework_directory, framework_path)
    if progress:
        progress(
            "Refreshing framework metadata and indexing allowlisted source into local Graph RAG.",
            22,
            "index-framework",
        )
    summary = await asyncio.to_thread(index_framework, str(root))
    metadata_summary = summary.get("frameworkMetadata")
    if (
        not isinstance(metadata_summary, dict)
        or metadata_summary.get("metadataComplete") is not True
        or not isinstance(metadata_summary.get("metadataFingerprint"), str)
    ):
        raise ValueError(
            "Framework metadata was missing or incomplete during Graph RAG indexing; "
            "the artifact pipeline cannot continue."
        )
    question = "\n".join(
        [
            str(story.get("id", "")),
            str(story.get("title", "")),
            *(
                str(requirement.get("description", ""))
                for requirement in application_context["userProvidedRequirements"]
            ),
            *(
                str(note.get("content", ""))
                for note in application_context["savedApplicationNotes"]
            ),
            str(story.get("description", "")),
            *(str(item) for item in story.get("acceptanceCriteria", [])),
        ]
    )
    if progress:
        progress(
            "Retrieving story-relevant framework evidence from the local graph index.",
            35,
            "retrieve-evidence",
        )
    retrieved = await asyncio.to_thread(
        retrieve_framework_context,
        str(root),
        question,
        limit=8,
        story_id=story_id.strip().upper(),
    )
    source_paths = sorted({
        item["source"].replace("\\", "/")
        for item in retrieved["matches"]
        if item.get("source")
        and Path(item["source"]).suffix.casefold()
        in {".feature", ".ts", ".js", ".mjs", ".cjs", ".py"}
        and not Path(item["source"]).is_absolute()
    })
    existing_feature_context = ""
    if metadata_summary.get("frameworkType") == "playwright-cucumber":
        feature_path = default_artifact_path(root, story, application_context)
        feature_target = root / feature_path
        cursor = root
        for part in Path(feature_path).parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ValueError(
                    f"The selected feature destination traverses a symbolic link: {feature_path}"
                )
        if feature_target.exists():
            feature_target = resolve_framework_file(root, feature_path, must_exist=True)
            if not feature_target.is_file():
                raise ValueError(
                    f"The selected feature destination is not a regular file: {feature_path}"
                )
            if feature_target.stat().st_size > MAX_SOURCE_BYTES:
                raise ValueError(
                    f"Existing feature exceeds the 256 KiB source limit: {feature_path}"
                )
            try:
                existing_feature = feature_target.read_text(encoding="utf-8")
            except UnicodeDecodeError as error:
                raise ValueError(
                    f"Existing feature is not UTF-8 text: {feature_path}"
                ) from error
            source_paths = [feature_path, *(
                path for path in source_paths if path != feature_path
            )]
            existing_feature_context = (
                f"[framework_file: Existing feature destination | source: {feature_path}]\n"
                f"{existing_feature}"
            )
    framework_context = _framework_context_for_sources(
        retrieved["context"],
        source_paths,
    )
    if existing_feature_context:
        framework_context = "\n\n".join(
            item for item in (framework_context, existing_feature_context) if item
        )
    if not source_paths or not framework_context:
        raise ValueError(
            "No relevant framework source was found for this story. OASIS will not invent "
            "framework conventions or application behavior."
        )
    retrieved = {**retrieved, "context": framework_context}
    framework_metadata = await asyncio.to_thread(load_framework_metadata, root)
    destination_files = {
        path
        for role in ("features", "stepDefinitions", "pageObjects")
        for path in framework_metadata["filesByRole"][role]
    }
    destination_directories = {
        Path(path).parent.as_posix()
        for path in destination_files
    }
    destination_directories.update(
        directory
        for directory in ("features", "src/steps", "src/pages")
        if (root / directory).is_dir() and not (root / directory).is_symlink()
    )
    destination_paths = sorted(destination_files | destination_directories)
    if not destination_directories:
        raise ValueError(
            "The selected framework has no existing feature, step-definition, or page-object "
            "directories; OASIS will not create framework directories."
        )
    return {
        "story_id": story_id.strip().upper(),
        "framework_path": str(root),
        "story": story,
        "application_context": application_context,
        "retrieved": retrieved,
        "summary": summary,
        "metadata_summary": metadata_summary,
        "source_paths": source_paths,
        "destination_paths": destination_paths,
        "destination_directories": sorted(destination_directories),
    }
