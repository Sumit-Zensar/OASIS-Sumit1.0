from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from oasis.cli import call_mcp
from oasis.blueprint_approval import sign_blueprint_approval
from oasis.framework_browser import list_framework_directories, list_framework_features
from oasis.failure_repair import (
    approve_repair,
    investigate_failure,
    latest_run_report,
    reject_repair,
)
from oasis.framework import resolve_framework_directory, resolve_framework_report
from oasis.feedback_store import (
    MAX_GENERATION_REPAIR_ATTEMPTS,
    feedback_summary,
    record_artifact_review,
    record_candidate_evaluation,
    record_case_failure,
    record_case_story,
    record_repair_attempt,
    record_run_outcome,
    record_staged_artifacts,
    search_verified_experiences,
    start_case,
)
from oasis.generation_review import (
    approve_generation_file,
    cancel_generation,
    skip_generation_file,
    stage_generation,
)
from oasis.generation_quality import evaluate_generation_quality
from oasis.knowledge import (
    application_context_for_story,
    index_framework,
    knowledge_status,
    list_application_notes,
    load_application_schema,
    save_application_note,
)
from oasis.models import MODEL_REQUEST_TIMEOUT_SECONDS, ModelRouter, get_model_router
from oasis.story_analysis import analyze_story
from oasis.workflow import (
    prepare_story_artifacts_context,
    propose_story_artifacts,
    run_story_workflow,
)
from oasis.framework_metadata import framework_metadata_summary, refresh_framework_metadata

PACKAGE_ROOT = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=PACKAGE_ROOT / "templates")
logger = logging.getLogger(__name__)
GENERATION_TIMEOUT_SECONDS = (
    MODEL_REQUEST_TIMEOUT_SECONDS * 2 * (MAX_GENERATION_REPAIR_ATTEMPTS + 1) + 60
)
GENERATION_CONTEXT_TTL_SECONDS = GENERATION_TIMEOUT_SECONDS + 600

app = FastAPI(
    title="OASIS",
    description="Local-first agentic test automation workspace",
    version="0.1.0",
)
model_router: ModelRouter = get_model_router()
generation_jobs: dict[str, dict[str, Any]] = {}
generation_contexts: dict[str, dict[str, Any]] = {}
app.mount(
    "/static",
    StaticFiles(directory=PACKAGE_ROOT / "static"),
    name="static",
)


class GenerateRequest(BaseModel):
    story_id: str = Field(min_length=1)
    framework_path: str = Field(min_length=1)
    output_path: str | None = None
    framework_guidance: str | None = Field(default=None, max_length=4000)
    model_profile: str | None = None
    include_framework_context: bool = False


class UpdateRequest(BaseModel):
    story_id: str = Field(min_length=1)
    framework_path: str = Field(min_length=1)
    artifact_path: str = Field(min_length=1)
    framework_guidance: str | None = Field(default=None, max_length=4000)
    model_profile: str | None = None
    include_framework_context: bool = False
    allow_cloud_sharing: bool = False


class KnowledgeIndexRequest(BaseModel):
    framework_path: str | None = None


class ApplicationNoteRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=8000)


class RunRequest(BaseModel):
    framework_path: str = Field(min_length=1)
    executable: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    feature_path: str | None = Field(default=None, min_length=1)
    tags: str | None = Field(default=None, max_length=500)
    timeout_seconds: int = Field(default=300, ge=1, le=900)


class FailureInvestigationRequest(BaseModel):
    framework_path: str = Field(min_length=1)
    report_path: str = Field(min_length=1)
    feature_path: str | None = Field(default=None, min_length=1)
    model_profile: str | None = None
    include_framework_context: bool = False
    allow_cloud_sharing: bool = False
    user_context: str | None = Field(default=None, max_length=4000)


class RepairProposalRequest(BaseModel):
    proposal_id: str = Field(min_length=1, max_length=64)


class RepairFileApprovalRequest(RepairProposalRequest):
    file_id: str = Field(min_length=1, max_length=64)


class JiraFetchRequest(BaseModel):
    story_id: str = Field(min_length=3, max_length=32)
    framework_path: str | None = None
    model_profile: str | None = None
    allow_cloud_sharing: bool = False


class GenerationProposalRequest(BaseModel):
    story_id: str = Field(min_length=3, max_length=32)
    framework_path: str = Field(min_length=1)
    framework_guidance: str | None = Field(default=None, max_length=4000)
    model_profile: str | None = None
    include_framework_context: bool = False
    allow_cloud_sharing: bool = False
    context_id: str | None = Field(default=None, max_length=64)
    phase: Literal["blueprint", "implementation"] = "implementation"
    blueprint_id: str | None = Field(default=None, max_length=64)
    repair_feedback: str | None = Field(default=None, max_length=4000)


class GenerationContextRequest(BaseModel):
    story_id: str = Field(min_length=3, max_length=32)
    framework_path: str = Field(min_length=1)


class GenerationFileActionRequest(BaseModel):
    proposal_id: str = Field(min_length=1, max_length=64)
    file_id: str = Field(min_length=1, max_length=64)


class GenerationCancelRequest(BaseModel):
    proposal_id: str = Field(min_length=1, max_length=64)


async def mcp_request(server: str, tool: str, arguments: dict[str, Any]) -> Any:
    try:
        return await call_mcp(server, tool, arguments)
    except (OSError, RuntimeError, ValueError) as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    asset_version = max(
        (PACKAGE_ROOT / "static" / asset).stat().st_mtime_ns
        for asset in ("app.css", "app.js", "oasis.svg", "oasis-logo.png")
    )
    return TEMPLATES.TemplateResponse(
        request=request,
        name="index.html",
        context={"version": app.version, "asset_version": asset_version},
    )


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "OASIS"}


@app.get("/api/models")
async def models() -> dict[str, Any]:
    return model_router.summary()


@app.get("/api/knowledge/schema")
async def application_schema() -> dict[str, Any]:
    try:
        return load_application_schema()
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.get("/api/knowledge/application-notes")
async def application_notes() -> list[dict[str, Any]]:
    try:
        return await asyncio.to_thread(list_application_notes)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.post("/api/knowledge/application-notes")
async def add_application_note(request: ApplicationNoteRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(save_application_note, request.title, request.content)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.get("/api/knowledge/status")
async def graph_status(framework_path: str | None = None) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(knowledge_status, framework_path)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.get("/api/flywheel/status")
async def flywheel_status(framework_path: str | None = None) -> dict[str, Any]:
    try:
        return feedback_summary(framework_path)
    except (OSError, sqlite3.Error) as error:
        raise HTTPException(
            status_code=503,
            detail=f"Local feedback analytics are unavailable: {error}",
        ) from error


@app.post("/api/knowledge/index")
async def index_knowledge(request: KnowledgeIndexRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(index_framework, request.framework_path)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.get("/api/frameworks/browse")
async def browse_framework_directories(path: str | None = None) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(list_framework_directories, path)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/api/frameworks/features")
async def framework_features(
    framework_path: str = Query(min_length=1),
) -> dict[str, Any]:
    try:
        result = await asyncio.to_thread(list_framework_features, framework_path)
        result["supportsTags"] = result["runner"] is not None
        return result
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/api/stories")
async def stories(status: str | None = None) -> list[dict[str, Any]]:
    arguments = {"status": status} if status else {}
    return await mcp_request("jira", "list_user_stories", arguments)


@app.post("/api/jira/fetch-analyze")
async def fetch_and_analyze_jira(request: JiraFetchRequest) -> dict[str, Any]:
    story_id = request.story_id.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]*(?:-\d+|\d+)", story_id):
        raise HTTPException(
            status_code=422,
            detail="Enter a Jira-style key such as RPG-101 or ZS0001.",
        )
    try:
        story = await call_mcp("jira", "get_user_story", {"story_id": story_id})
    except RuntimeError as error:
        if str(error).startswith("No mocked Jira story found with ID "):
            raise HTTPException(status_code=404, detail=str(error)) from error
        raise HTTPException(status_code=502, detail=str(error)) from error
    analysis_error = None
    try:
        application_context = application_context_for_story(story)
        analysis = await analyze_story(
            story,
            model_router=model_router,
            model_profile=request.model_profile,
            application_context=application_context,
            allow_cloud_sharing=request.allow_cloud_sharing,
        )
    except (ValueError, RuntimeError) as error:
        analysis = None
        analysis_error = str(error)
    response: dict[str, Any] = {"story": story}
    if analysis is not None:
        response["analysis"] = analysis
    if analysis_error:
        response["analysisError"] = analysis_error
    try:
        if request.framework_path:
            metadata = await asyncio.to_thread(
                refresh_framework_metadata,
                request.framework_path,
            )
            inventory = metadata["inventory"]
            response["frameworkEvidence"] = {
                **framework_metadata_summary(metadata),
                "frameworkPath": metadata["frameworkPath"],
                "frameworkType": metadata["frameworkType"],
                "analysisComplete": metadata["analysisComplete"],
                "navigation": [
                    {
                        "path": feature["path"],
                        "name": feature["name"],
                        "scenarios": feature["scenarios"],
                    }
                    for feature in inventory["features"]
                ],
                "pageObjects": [
                    page_object
                    for page_object in metadata["pageObjects"]
                    if page_object["path"].startswith("src/pages/")
                ],
                "callHierarchy": metadata["callHierarchy"][:100],
                "issues": metadata["issues"],
                "propertyInventorySupported": False,
                "propertyInventoryLimitation": (
                    "The static framework scanner records page-object method names and verified "
                    "calls, but does not extract selector/property definitions or expand "
                    "Scenario Outline example rows into executable case instances."
                ),
            }
        return response
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


def _generation_profile(request: GenerationProposalRequest) -> Any:
    if not request.include_framework_context:
        raise HTTPException(
            status_code=400,
            detail=(
                "Enable framework-context sharing in Automation tools first. "
                "Generation requires retrieved framework evidence and will not guess conventions."
            ),
        )
    candidates = model_router.profiles_for("code_generation")
    selected = (
        next((profile for profile in candidates if profile.name == request.model_profile), None)
        if request.model_profile
        else candidates[0] if candidates else None
    )
    if request.model_profile and selected is None:
        raise HTTPException(
            status_code=400,
            detail=f"Selected generation model is not configured for code_generation: {request.model_profile}",
        )
    if selected is None:
        raise HTTPException(
            status_code=400,
            detail="Configure a model with the code_generation capability to generate artifacts.",
        )
    return selected


async def _build_generation_proposal(
    request: GenerationProposalRequest,
    progress: Callable[[str, int, str], None] | None = None,
    feedback_case_id: str | None = None,
) -> dict[str, Any]:
    selected = _generation_profile(request)
    prepared_context = None
    approved_blueprint = None
    if request.context_id:
        record = _get_generation_context(request.context_id)
        prepared_context = record["context"]
        if prepared_context["story_id"] != request.story_id.strip().upper():
            raise ValueError("The prepared context belongs to a different Jira story.")
        requested_path = Path(request.framework_path).expanduser().resolve()
        if str(requested_path).casefold() != prepared_context["framework_path"].casefold():
            raise ValueError("The prepared context belongs to a different framework path.")
        if request.blueprint_id:
            blueprint_record = record.get("blueprint")
            if (
                not isinstance(blueprint_record, dict)
                or blueprint_record.get("id") != request.blueprint_id
                or not blueprint_record.get("approved")
                or not isinstance(blueprint_record.get("payload"), dict)
            ):
                raise ValueError(
                    "Approve the current feature blueprint before generating implementation code."
                )
            approved_blueprint = {
                **blueprint_record["payload"],
                "approvalToken": sign_blueprint_approval(
                    request.story_id,
                    request.framework_path,
                    blueprint_record["payload"]["blueprint"],
                ),
            }
    proposal_context = prepared_context
    if feedback_case_id is None:
        feedback_case_id = uuid.uuid4().hex
        _start_generation_feedback_case(request, feedback_case_id, selected)
    if progress:
        progress(
            "Checking local QA-verified examples and preparing the generation request.",
            5,
            "local-preparation",
        )
    feedback_memory: dict[str, Any] = {
        "status": "not_used",
        "examples": 0,
    }
    if prepared_context and request.include_framework_context:
        proposal_context = {
            **prepared_context,
            "retrieved": {
                **prepared_context["retrieved"],
                "context": prepared_context["retrieved"]["context"],
                "matches": list(prepared_context["retrieved"]["matches"]),
            },
            "source_paths": list(prepared_context["source_paths"]),
        }
        story = proposal_context.get("story", {})
        story_text = "\n".join(
            [
                str(story.get("id", "")),
                str(story.get("title", "")),
                str(story.get("description", "")),
                *(
                    str(item)
                    for item in story.get("acceptanceCriteria", [])
                    if isinstance(item, str)
                ),
            ]
        )
        try:
            experiences = search_verified_experiences(
                framework_path=request.framework_path,
                framework_fingerprint=proposal_context["metadata_summary"].get(
                    "metadataFingerprint"
                ),
                story_text=story_text,
            )
        except (sqlite3.Error, OSError, RuntimeError) as error:
            logger.warning("Verified local examples could not be retrieved: %s", error)
            feedback_memory = {
                "status": "unavailable",
                "examples": 0,
                "warning": "Prior QA-verified examples were unavailable; using current framework evidence only.",
            }
        else:
            examples = experiences
            if examples:
                context = proposal_context["retrieved"]["context"]
                context += "\n\n[Local QA-verified prior examples; use as patterns only, not as evidence of current application behavior.]\n"
                for example in examples:
                    context += (
                        f"\n[Prior artifact: {example['path']} | similarity: "
                        f"{example['similarity']:.3f} | exact approved artifact run passed]\n"
                        f"{example['content'][:3000]}\n"
                    )
                    proposal_context["retrieved"]["matches"].append({
                        "kind": "qa_verified_example",
                        "label": example["path"],
                        "source": example["path"],
                        "retriever": "local_feedback_memory",
                        "similarity": example["similarity"],
                    })
                proposal_context["retrieved"]["context"] = context
            feedback_memory = {
                "status": "ready" if examples else "no_matching_examples",
                "examples": len(examples),
            }
    result = await propose_story_artifacts(
        story_id=request.story_id.strip().upper(),
        framework_path=request.framework_path,
        include_framework_context=request.include_framework_context,
        framework_guidance=request.framework_guidance,
        model_profile=selected.name,
        allow_cloud_sharing=request.allow_cloud_sharing,
        progress=progress,
        prepared_context=proposal_context,
        repair_feedback=request.repair_feedback,
        approved_blueprint=approved_blueprint,
    )
    if progress:
        progress(
            "Saving story context to local QA memory before quality evaluation.",
            75,
            "feedback-memory",
        )
    try:
        story_memory = record_case_story(
            case_id=feedback_case_id,
            story=result.get("story", {}),
        )
    except sqlite3.Error as error:
        logger.exception("Generated story context could not be saved to local feedback memory.")
        story_memory = {
            "status": "unavailable",
            "warning": "The artifact proposal completed, but its local learning memory could not be saved.",
        }
    artifacts = result.get("artifacts", [])
    raw_criteria = result.get("story", {}).get("acceptanceCriteria", [])
    if not isinstance(raw_criteria, list):
        raw_criteria = []
    criteria = [
        item.strip()
        for item in raw_criteria
        if isinstance(item, str) and item.strip()
    ]
    if progress:
        if artifacts:
            progress(
                "Evaluating the proposal against story coverage and framework quality gates.",
                82,
                "quality-gates",
            )
        else:
            has_question = bool(result.get("question"))
            progress(
                (
                    "Generation paused for clarification; no artifacts are being staged."
                    if has_question
                    else "No artifacts were proposed; no framework files are being staged."
                ),
                82,
                "awaiting-clarification" if has_question else "no-artifacts",
            )
    if artifacts:
        try:
            result["qualityReport"] = evaluate_generation_quality(
                story=result["story"],
                artifacts=artifacts,
                source_paths=result["sourcePaths"],
                destination_paths=result["destinationPaths"],
                framework_analysis=result.get("frameworkAnalysis", {}),
            )
        except ValueError:
            record_candidate_evaluation(
                case_id=feedback_case_id,
                quality_status="failed",
                quality_report={"checks": []},
            )
            raise
    else:
        result["qualityReport"] = {
            "status": "not_applicable",
            "checks": [],
            "acceptanceCriteria": {
                "total": len(criteria),
                "covered": 0,
                "ids": [f"AC{index}" for index in range(1, len(criteria) + 1)],
            },
            "frameworkExamples": [],
        }
    record_candidate_evaluation(
        case_id=feedback_case_id,
        quality_status=result["qualityReport"]["status"],
        quality_report=result["qualityReport"],
    )
    if progress:
        progress(
            (
                "Quality gates passed; staging files for one-at-a-time review."
                if artifacts
                else "No artifacts are being staged; no framework files were changed."
            ),
            92,
            "review-staging" if artifacts else "no-artifacts",
        )
    review = stage_generation(
        framework_path=request.framework_path,
        artifacts=artifacts,
        source_paths=result.get("sourcePaths", []),
        destination_paths=result.get("destinationPaths", []),
    )
    try:
        record_staged_artifacts(
            case_id=feedback_case_id,
            proposal_id=review.get("proposalId"),
            candidates=artifacts,
            staged=review["artifacts"],
        )
    except (sqlite3.Error, ValueError):
        if review.get("proposalId"):
            await asyncio.to_thread(cancel_generation, review["proposalId"])
        raise
    return {
        **result,
        **review,
        "artifacts": review["artifacts"],
        "feedbackCaseId": feedback_case_id,
        "feedbackMemory": {
            **feedback_memory,
            "storyEmbedding": story_memory["status"],
            **(
                {"warning": story_memory["warning"]}
                if story_memory.get("warning")
                else {}
            ),
        },
    }


async def _build_generation_blueprint(
    request: GenerationProposalRequest,
    progress: Callable[[str, int, str], None] | None = None,
) -> dict[str, Any]:
    if not request.context_id:
        raise ValueError("Prepare and review framework context before requesting a blueprint.")
    if not request.include_framework_context:
        raise ValueError("Enable framework-context sharing before requesting a blueprint.")
    _generation_profile(request)
    record = _get_generation_context(request.context_id)
    context = record["context"]
    if context["story_id"] != request.story_id.strip().upper():
        raise ValueError("The prepared context belongs to a different Jira story.")
    requested_path = Path(request.framework_path).expanduser().resolve()
    if str(requested_path).casefold() != context["framework_path"].casefold():
        raise ValueError("The prepared context belongs to a different framework path.")
    result = await propose_story_artifacts(
        story_id=request.story_id.strip().upper(),
        framework_path=request.framework_path,
        include_framework_context=request.include_framework_context,
        framework_guidance=request.framework_guidance,
        model_profile=request.model_profile,
        allow_cloud_sharing=request.allow_cloud_sharing,
        progress=progress,
        prepared_context=context,
        blueprint_only=True,
    )
    return result


async def _build_generation_proposal_with_repairs(
    request: GenerationProposalRequest,
    progress: Callable[[str, int, str], None] | None = None,
    feedback_case_id: str | None = None,
) -> dict[str, Any]:
    repair_feedback = request.repair_feedback
    repair_attempts = 0
    context_record = None
    if request.context_id:
        context_record = _get_generation_context(request.context_id)
        repair_attempts = context_record.get("repair_attempts", 0)
        if repair_attempts >= MAX_GENERATION_REPAIR_ATTEMPTS:
            raise ValueError(
                "The two generation repair attempts are exhausted. Prepare the context again."
            )

    for generation_attempt in range(MAX_GENERATION_REPAIR_ATTEMPTS + 1):
        def attempt_progress(message: str, percentage: int, stage: str) -> None:
            if progress is None:
                return
            scaled_percentage = min(
                99,
                generation_attempt * 100 // (MAX_GENERATION_REPAIR_ATTEMPTS + 1)
                + percentage // (MAX_GENERATION_REPAIR_ATTEMPTS + 1),
            )
            progress(
                f"Attempt {generation_attempt + 1}/{MAX_GENERATION_REPAIR_ATTEMPTS + 1}: {message}",
                scaled_percentage,
                stage,
            )

        attempt_request = request.model_copy(
            update={"repair_feedback": repair_feedback}
        )
        try:
            return await _build_generation_proposal(
                attempt_request,
                attempt_progress if progress else None,
                feedback_case_id=feedback_case_id,
            )
        except Exception as error:
            if (
                not _is_repairable_generation_error(error)
                or generation_attempt >= MAX_GENERATION_REPAIR_ATTEMPTS
                or repair_attempts >= MAX_GENERATION_REPAIR_ATTEMPTS
            ):
                raise
            if feedback_case_id is None:
                raise ValueError(
                    "Generation validation failed, but no durable feedback record exists "
                    "for a repair attempt."
                ) from error
            repair_attempts = record_repair_attempt(case_id=feedback_case_id)
            if context_record is not None:
                context_record["repair_attempts"] = repair_attempts
            repair_feedback = _generation_repair_feedback(error)
            if progress:
                progress(
                    f"Quality validation failed. Starting self-correction attempt "
                    f"{repair_attempts}/{MAX_GENERATION_REPAIR_ATTEMPTS} with the validation feedback.",
                    min(
                        99,
                        (generation_attempt + 1) * 100
                        // (MAX_GENERATION_REPAIR_ATTEMPTS + 1),
                    ),
                    "self-repair",
                )
    raise RuntimeError("Generation ended without a result or a validation error.")


def _start_generation_feedback_case(
    request: GenerationProposalRequest,
    case_id: str,
    selected_profile: Any,
) -> None:
    fingerprint = None
    if request.context_id:
        context_record = _get_generation_context(request.context_id)
        fingerprint = context_record["context"]["metadata_summary"].get(
            "metadataFingerprint"
        )
    start_case(
        case_id=case_id,
        story_id=request.story_id,
        framework_path=request.framework_path,
        framework_fingerprint=fingerprint,
        candidate_engine="llm",
        model_name=selected_profile.model,
    )


def _generation_error_message(error: Exception) -> str:
    nested_errors = getattr(error, "exceptions", None)
    if isinstance(nested_errors, tuple):
        messages = [
            _generation_error_message(nested)
            for nested in nested_errors
            if isinstance(nested, Exception)
        ]
        if messages:
            return "; ".join(dict.fromkeys(messages))
    return str(error).strip() or type(error).__name__


def _generation_repair_feedback(error: Exception) -> str:
    message = _generation_error_message(error)
    if "unresolved selector placeholder" not in message.casefold():
        return message
    return (
        f"{message}\nDo not repeat or rename the placeholder, or guess a locator. "
        "Use only retrieved framework or supplied DOM/accessibility evidence. If that "
        "evidence does not establish the locator, return a concise question and an "
        "empty artifacts array."
    )


def _is_repairable_generation_error(error: Exception) -> bool:
    message = _generation_error_message(error).casefold()
    validation_markers = (
        "generation quality gate failed:",
        "proposal rejected",
        "proposed artifact",
        "proposed class",
        "proposed method",
        "proposed step",
        "proposed update",
        "cucumber step",
        "unable to validate proposed",
        "generated artifacts do not explicitly cover",
        "the generation model cited unknown acceptance criteria",
        "generation model returned invalid",
        "feature blueprint returned",
        "feature blueprint omitted",
        "feature blueprint must cover",
        "feature blueprint cites",
        "gherkin syntax validation failed",
        "generated typescript has a syntax error",
        "unresolved selector placeholder",
        "generation quality gate failed",
        "framework evidence not retrieved",
        "acceptance criterion",
        "cucumber definitions",
        "unmatched step definitions",
        "duplicate cucumber step definitions",
        "generated cucumber definitions were unused",
        "generated artifacts did not implement",
        "must resolve to exactly one",
        "feature path must follow",
        "story-specific naming convention",
        "generated typescript must target",
        "artifact destination is not an existing",
        "was not retrieved in full; refusing to update it",
    )
    return any(marker in message for marker in validation_markers)


def _get_generation_context(context_id: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    expired = [
        key
        for key, record in generation_contexts.items()
        if (now - record["created_at"]).total_seconds() > GENERATION_CONTEXT_TTL_SECONDS
    ]
    for key in expired:
        del generation_contexts[key]
    record = generation_contexts.get(context_id)
    if record is None:
        raise ValueError("The prepared generation context expired. Prepare it again.")
    return record


@app.post("/api/generate/context")
async def prepare_generation_context(
    request: GenerationContextRequest,
) -> dict[str, Any]:
    try:
        context = await prepare_story_artifacts_context(
            story_id=request.story_id.strip().upper(),
            framework_path=request.framework_path,
        )
    except (OSError, ValueError, RuntimeError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        logger.exception("Generation context preparation failed.")
        raise HTTPException(
            status_code=502,
            detail=_generation_error_message(error),
        ) from error

    context_id = uuid.uuid4().hex
    generation_contexts[context_id] = {
        "context": context,
        "created_at": datetime.now(timezone.utc),
        "repair_attempts": 0,
        "feedback_case_id": None,
    }
    if len(generation_contexts) > 32:
        oldest = min(
            generation_contexts,
            key=lambda key: generation_contexts[key]["created_at"],
        )
        del generation_contexts[oldest]

    raw_criteria = context["story"].get("acceptanceCriteria", [])
    if not isinstance(raw_criteria, list):
        raw_criteria = []
    criteria = [
        {"id": f"AC{index + 1}", "text": item.strip()}
        for index, item in enumerate(
            item for item in raw_criteria
            if isinstance(item, str) and item.strip()
        )
    ]
    metadata = context["metadata_summary"]
    framework_summary = context["summary"]
    return {
        "contextId": context_id,
        "story": context["story"],
        "acceptanceCriteria": criteria,
        "applicationContext": context["application_context"],
        "framework": {
            "path": context["framework_path"],
            "type": metadata.get("frameworkType"),
            "metadataFile": metadata.get("metadataFile"),
            "metadataFingerprint": metadata.get("metadataFingerprint"),
            "metadataComplete": metadata.get("metadataComplete"),
            "fileCount": metadata.get("frameworkFileCount"),
            "featureCount": metadata.get("featureFileCount"),
            "scenarioCount": metadata.get("testCaseCount"),
            "hookCount": metadata.get("hookCount"),
            "indexedFiles": framework_summary.get("filesIndexed"),
            "graphNodes": framework_summary.get("nodes"),
            "graphRelationships": framework_summary.get("relationships"),
            "vectorSearch": framework_summary.get("vectorSearch"),
        },
        "retrievalMode": context["retrieved"].get("retrievalMode", "lexical_graph"),
        "evidence": context["retrieved"]["matches"],
        "frameworkContext": context["retrieved"]["context"],
        "sourcePaths": context["source_paths"],
        "destinationPaths": context["destination_paths"],
        "destinationDirectories": context["destination_directories"],
    }


@app.post("/api/generate/proposals")
async def generate_proposals(request: GenerationProposalRequest) -> dict[str, Any]:
    selected = _generation_profile(request)
    if request.repair_feedback:
        raise HTTPException(
            status_code=400,
            detail="Generation repairs are applied automatically from quality-gate feedback.",
        )
    if not request.context_id or not request.blueprint_id:
        raise HTTPException(
            status_code=409,
            detail=(
                "Approve a feature blueprint through /api/generate/jobs before "
                "requesting implementation artifacts."
            ),
        )
    try:
        context_record = _get_generation_context(request.context_id)
    except ValueError as error:
        raise HTTPException(status_code=410, detail=str(error)) from error
    blueprint = context_record.get("blueprint")
    if (
        not isinstance(blueprint, dict)
        or blueprint.get("id") != request.blueprint_id
        or not blueprint.get("approved")
        or blueprint.get("consumed")
        or not isinstance(blueprint.get("payload"), dict)
    ):
        raise HTTPException(
            status_code=409,
            detail="Review and approve the current feature blueprint before generating code.",
        )
    blueprint["consumed"] = True
    case_id = uuid.uuid4().hex
    try:
        _start_generation_feedback_case(request, case_id, selected)
        return await _build_generation_proposal_with_repairs(
            request,
            feedback_case_id=case_id,
        )
    except ValueError as error:
        feedback_warning = _record_generation_failure(
            case_id,
            "generation_validation_failed",
        )
        raise HTTPException(
            status_code=400,
            detail=f"{error}{feedback_warning}",
        ) from error
    except (OSError, RuntimeError) as error:
        feedback_warning = _record_generation_failure(
            case_id,
            "generation_workflow_failed",
        )
        raise HTTPException(
            status_code=502,
            detail=f"{error}{feedback_warning}",
        ) from error
    except Exception as error:
        logger.exception(
            "Generation proposal request %s failed unexpectedly.",
            case_id,
        )
        feedback_warning = _record_generation_failure(
            case_id,
            "generation_unexpected_error",
        )
        raise HTTPException(
            status_code=500,
            detail=(
                "Generation failed unexpectedly. Check the OASIS server log for "
                f"request {case_id}.{feedback_warning}"
            ),
        ) from error


def _record_generation_failure(case_id: str, failure_code: str) -> str:
    try:
        record_case_failure(case_id=case_id, failure_code=failure_code)
    except (sqlite3.Error, ValueError):
        logger.exception("Generation failed and its feedback could not be persisted.")
        return " Local feedback could not be saved."
    return ""


async def _run_generation_job(
    job_id: str,
    request: GenerationProposalRequest,
    feedback_case_id: str | None,
) -> None:
    job = generation_jobs[job_id]

    def progress(message: str, percentage: int, stage: str) -> None:
        current_percentage = job["progress"]["percentage"]
        if not 0 <= percentage <= 100 or percentage < current_percentage:
            raise ValueError("Generation progress must be monotonic and between 0 and 100.")
        job["progress"] = {
            "percentage": percentage,
            "stage": stage,
            "message": message,
        }
        job["events"].append({
            "sequence": len(job["events"]) + 1,
            "message": message,
            "percentage": percentage,
            "stage": stage,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })

    try:
        if request.phase == "blueprint":
            result = await asyncio.wait_for(
                _build_generation_blueprint(request, progress),
                timeout=GENERATION_TIMEOUT_SECONDS,
            )
            approved_blueprint = result.pop("approvedBlueprint", None)
            if not result.get("question") and not isinstance(approved_blueprint, dict):
                raise ValueError("Generate MCP returned no reviewable feature blueprint.")
            if approved_blueprint is not None:
                context_record = _get_generation_context(request.context_id or "")
                blueprint_id = uuid.uuid4().hex
                context_record["blueprint"] = {
                    "id": blueprint_id,
                    "payload": approved_blueprint,
                    "approved": False,
                    "consumed": False,
                    "created_at": datetime.now(timezone.utc),
                    "model_profile": request.model_profile,
                    "allow_cloud_sharing": request.allow_cloud_sharing,
                }
                result["blueprintId"] = blueprint_id
        else:
            result = await asyncio.wait_for(
                _build_generation_proposal_with_repairs(
                    request,
                    progress,
                    feedback_case_id=feedback_case_id,
                ),
                timeout=GENERATION_TIMEOUT_SECONDS,
            )
        job["result"] = result
        job["status"] = "completed"
        if request.phase == "blueprint" and result.get("blueprintId"):
            completion_message = (
                "Feature blueprint is ready for review. Implementation code has not been generated."
            )
        elif result.get("question"):
            completion_message = (
                "Generation paused for clarification. No framework file was changed."
            )
        elif result.get("artifacts"):
            completion_message = (
                "Proposal is ready. No framework file was changed; review each file individually."
            )
        else:
            completion_message = "No artifacts were proposed. No framework file was changed."
        progress(
            completion_message,
            100,
            "awaiting-clarification" if result.get("question") else "complete",
        )
    except Exception as error:
        logger.exception("Generation job %s failed.", job_id)
        job["error"] = (
            error.detail
            if isinstance(error, HTTPException)
            else (
                f"Generation timed out after {GENERATION_TIMEOUT_SECONDS} seconds. "
                "No files were staged."
                if isinstance(error, TimeoutError)
                else _generation_error_message(error)
            )
        )
        job["repairable"] = _is_repairable_generation_error(error)
        if feedback_case_id:
            try:
                record_case_failure(
                    case_id=feedback_case_id,
                    failure_code=(
                        "candidate_validation_failed"
                        if job["repairable"]
                        else "generation_workflow_failed"
                    ),
                )
            except (sqlite3.Error, ValueError):
                logger.exception("Unable to persist generation failure feedback for job %s.", job_id)
                job["feedbackError"] = "Failure details could not be saved to the local feedback ledger."
        job["status"] = "failed"
        progress(
            f"Generation stopped: {job['error']}",
            job["progress"]["percentage"],
            "failed",
        )


@app.post("/api/generate/jobs", status_code=202)
async def start_generation_job(request: GenerationProposalRequest) -> dict[str, str]:
    selected = _generation_profile(request)
    context_record = None
    blueprint_to_approve = None
    if request.repair_feedback:
        raise HTTPException(
            status_code=400,
            detail="Generation repairs are applied automatically from quality-gate feedback.",
        )
    if request.context_id:
        try:
            context_record = _get_generation_context(request.context_id)
        except ValueError as error:
            raise HTTPException(status_code=410, detail=str(error)) from error
    if request.phase == "blueprint":
        if context_record is None:
            raise HTTPException(
                status_code=400,
                detail="Prepare and review framework context before requesting a blueprint.",
            )
        context = context_record["context"]
        if (
            context["story_id"] != request.story_id.strip().upper()
            or context["framework_path"].casefold()
            != str(Path(request.framework_path).expanduser().resolve()).casefold()
        ):
            raise HTTPException(
                status_code=400,
                detail="The prepared context belongs to a different story or framework.",
            )
        context_record.pop("blueprint", None)
    elif context_record is None:
        raise HTTPException(
            status_code=400,
            detail="Prepare and review framework context before generating implementation code.",
        )
    else:
        blueprint = context_record.get("blueprint")
        if (
            not isinstance(blueprint, dict)
            or blueprint.get("id") != request.blueprint_id
            or blueprint.get("approved")
            or blueprint.get("consumed")
        ):
            raise HTTPException(
                status_code=409,
                detail="Review and approve the current feature blueprint before generating code.",
            )
        blueprint_to_approve = blueprint
    for existing_id in list(generation_jobs):
        if len(generation_jobs) <= 24:
            break
        if generation_jobs[existing_id]["status"] != "running":
            del generation_jobs[existing_id]
    job_id = uuid.uuid4().hex
    feedback_case_id = None
    if request.phase == "implementation":
        feedback_case_id = job_id
        try:
            _start_generation_feedback_case(request, feedback_case_id, selected)
        except (sqlite3.Error, ValueError) as error:
            raise HTTPException(
                status_code=503,
                detail=f"Could not start durable feedback tracking: {error}",
            ) from error
        if context_record is not None:
            context_record["feedback_case_id"] = feedback_case_id
    if blueprint_to_approve is not None:
        blueprint_to_approve["approved"] = True
        blueprint_to_approve["consumed"] = True
    generation_jobs[job_id] = {
        "status": "running",
        "progress": {
            "percentage": 0,
            "stage": "queued",
            "message": "Generation job accepted; starting the evidence pipeline.",
        },
        "events": [{
            "sequence": 1,
            "message": "Generation job accepted; starting the evidence pipeline.",
            "percentage": 0,
            "stage": "queued",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }],
    }
    asyncio.create_task(
        _run_generation_job(job_id, request, feedback_case_id)
    )
    return {"jobId": job_id, "status": "running"}


@app.get("/api/generate/jobs/{job_id}")
async def generation_job(job_id: str) -> dict[str, Any]:
    job = generation_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Generation job not found.")
    return {
        "status": job["status"],
        "progress": job["progress"],
        "events": job["events"],
        "repairable": job.get("repairable", False),
        **({"result": job["result"]} if "result" in job else {}),
        **({"error": job["error"]} if "error" in job else {}),
        **({"feedbackError": job["feedbackError"]} if "feedbackError" in job else {}),
    }


@app.post("/api/generate/approve-file")
async def approve_generation_artifact(request: GenerationFileActionRequest) -> Any:
    try:
        result = await asyncio.to_thread(
            approve_generation_file,
            request.proposal_id,
            request.file_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    approved_content = result.pop("approvedContent")
    result["feedback"] = _record_artifact_feedback(
        request.proposal_id,
        request.file_id,
        "approved",
        approved_content=approved_content,
    )
    return result


@app.post("/api/generate/skip-file")
async def skip_generation_artifact(request: GenerationFileActionRequest) -> Any:
    try:
        result = await asyncio.to_thread(
            skip_generation_file,
            request.proposal_id,
            request.file_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    result["feedback"] = _record_artifact_feedback(
        request.proposal_id,
        request.file_id,
        "skipped",
    )
    return result


def _record_artifact_feedback(
    proposal_id: str,
    file_id: str,
    decision: str,
    approved_content: str | None = None,
) -> dict[str, Any]:
    try:
        recorded = record_artifact_review(
            proposal_id=proposal_id,
            file_id=file_id,
            decision=decision,
            approved_content=approved_content,
        )
    except (sqlite3.Error, ValueError):
        logger.exception("Artifact review completed, but its feedback could not be persisted.")
        return {
            "recorded": False,
            "warning": (
                "The file review decision was applied, but could not be saved to the local "
                "feedback ledger and will not be learned."
            ),
        }
    return {"recorded": True, **recorded}


@app.post("/api/generate/cancel")
async def cancel_generation_review(request: GenerationCancelRequest) -> Any:
    try:
        return await asyncio.to_thread(cancel_generation, request.proposal_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/update/proposals")
async def update_proposal(request: UpdateRequest) -> dict[str, Any]:
    if not request.include_framework_context:
        raise HTTPException(
            status_code=400,
            detail=(
                "Enable framework-context sharing in Framework actions first. "
                "Updates require retrieved framework evidence."
            ),
        )
    candidates = model_router.profiles_for("code_update")
    selected = (
        next((profile for profile in candidates if profile.name == request.model_profile), None)
        if request.model_profile
        else candidates[0] if candidates else None
    )
    if request.model_profile and selected is None:
        raise HTTPException(
            status_code=400,
            detail=f"Selected update model is not configured for code_update: {request.model_profile}",
        )
    if selected is None:
        raise HTTPException(
            status_code=400,
            detail="Configure a model with the code_update capability to update artifacts.",
        )
    try:
        result = await run_story_workflow(
            action="update",
            story_id=request.story_id.strip().upper(),
            framework_path=request.framework_path,
            artifact_path=request.artifact_path,
            framework_guidance=request.framework_guidance,
            model_profile=selected.name,
            include_framework_context=request.include_framework_context,
            allow_cloud_sharing=request.allow_cloud_sharing,
        )
        artifact_path = result.get("artifactPath")
        artifact_content = result.get("artifactContent")
        if not isinstance(artifact_path, str) or not isinstance(artifact_content, str):
            raise ValueError("Update MCP returned no complete artifact preview.")
        review = stage_generation(
            framework_path=request.framework_path,
            artifacts=[{
                "path": artifact_path,
                "purpose": f"Update the selected feature for {request.story_id.upper()}.",
                "evidencePaths": [artifact_path],
                "content": artifact_content,
            }],
            source_paths=[artifact_path],
            destination_paths=[artifact_path],
        )
        return {
            **result,
            **review,
            "analysis": (
                f"Update MCP prepared a preview for {artifact_path}. "
                "Existing user-authored lines are protected by a preservation check."
            ),
            "artifacts": review["artifacts"],
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except (OSError, RuntimeError) as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/generate")
async def generate(request: GenerateRequest) -> Any:
    raise HTTPException(
        status_code=410,
        detail=(
            "Direct generation is disabled. Use /api/generate/proposals to review each "
            "file and approve changes individually."
        ),
    )


@app.post("/api/update")
async def update(request: UpdateRequest) -> Any:
    raise HTTPException(
        status_code=410,
        detail=(
            "Direct updates are disabled. Use /api/generate/proposals to review proposed "
            "files and approve changes individually."
        ),
    )


@app.post("/api/run")
async def run_framework(request: RunRequest) -> Any:
    if request.tags and not re.fullmatch(r"[\w@().\-\s]+", request.tags.strip()):
        raise HTTPException(
            status_code=422,
            detail="Tags may contain tag names, parentheses, dots, hyphens, and boolean operators only.",
        )
    arguments: dict[str, Any] = {
        "framework_path": request.framework_path,
        "executable": request.executable,
        "args": request.args,
        "timeout_seconds": request.timeout_seconds,
    }
    if request.feature_path:
        arguments["feature_path"] = request.feature_path
    if request.tags:
        arguments["tags"] = request.tags.strip()
    result = await mcp_request(
        "run",
        "run_test_framework",
        arguments,
    )
    try:
        result["feedback"] = record_run_outcome(
            framework_path=request.framework_path,
            report=result,
        )
    except (sqlite3.Error, ValueError):
        logger.exception("Test run completed, but its outcome could not be persisted.")
        result["feedback"] = {
            "recorded": False,
            "warning": (
                "The run completed, but its outcome could not be saved to the local feedback "
                "ledger and will not be learned."
            ),
        }
    return result


@app.get("/api/run/latest")
async def latest_run(framework_path: str = Query(min_length=1)) -> JSONResponse:
    try:
        report = await asyncio.to_thread(latest_run_report, framework_path)
        return JSONResponse(
            {"report": report},
            headers={"Cache-Control": "no-store"},
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/api/run/report")
async def framework_run_report(
    framework_path: str = Query(min_length=1),
    report_path: str = Query(min_length=1),
    download: bool = False,
) -> FileResponse:
    try:
        report = await asyncio.to_thread(latest_run_report, framework_path)
        framework_reports = report.get("frameworkReports", []) if report else []
        if not isinstance(framework_reports, list) or not any(
            item.get("path") == report_path and item.get("format") == "html"
            for item in framework_reports
            if isinstance(item, dict)
        ):
            raise HTTPException(status_code=404, detail="No HTML report is available for the latest run.")
        root = resolve_framework_directory(framework_path)
        path = resolve_framework_report(root, report_path)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error

    return FileResponse(
        path,
        media_type="text/html",
        filename=path.name if download else None,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "sandbox allow-scripts; default-src 'self' data: blob:; "
                "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "font-src 'self' data: blob:; connect-src 'self' data: blob:; "
                "object-src 'none'; base-uri 'none'"
            ),
        },
    )


@app.post("/api/run/investigate")
async def investigate_run(request: FailureInvestigationRequest) -> Any:
    candidates = model_router.profiles_for("code_update")
    selected = next(
        (profile for profile in candidates if profile.name == request.model_profile),
        candidates[0] if candidates else None,
    )
    if selected is None:
        raise HTTPException(
            status_code=400,
            detail="Configure a model with the code_update capability to investigate failures.",
        )
    try:
        return await investigate_failure(
            framework_path=request.framework_path,
            report_path=request.report_path,
            feature_path=request.feature_path,
            model_profile=request.model_profile,
            include_framework_context=request.include_framework_context,
            allow_cloud_sharing=request.allow_cloud_sharing,
            user_context=request.user_context,
            model_router=model_router,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except (OSError, RuntimeError) as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/run/approve-fix")
async def approve_run_fix(request: RepairFileApprovalRequest) -> Any:
    try:
        return await asyncio.to_thread(
            approve_repair,
            request.proposal_id,
            request.file_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.post("/api/run/reject-fix")
async def reject_run_fix(request: RepairProposalRequest) -> Any:
    try:
        return reject_repair(request.proposal_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def run() -> None:
    host = os.environ.get("OASIS_HOST", "127.0.0.1")
    port = int(os.environ.get("OASIS_PORT", "8000"))
    uvicorn.run("oasis.web:app", host=host, port=port)
