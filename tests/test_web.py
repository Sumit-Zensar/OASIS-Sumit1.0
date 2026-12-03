from __future__ import annotations

import asyncio
import hashlib
import tempfile
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import ANY, AsyncMock, patch

from fastapi.testclient import TestClient

from oasis.web import (
    GenerationProposalRequest,
    _run_generation_job,
    app,
    generation_contexts,
    generation_jobs,
)


class WebTests(unittest.TestCase):
    def setUp(self) -> None:
        feedback_directory = tempfile.TemporaryDirectory()
        self.addCleanup(feedback_directory.cleanup)
        feedback_environment = patch.dict(
            "os.environ",
            {
                "OASIS_FEEDBACK_DB": str(
                    Path(feedback_directory.name) / "feedback.sqlite3"
                ),
                "OASIS_BLUEPRINT_APPROVAL_SECRET": (
                    "test-web-blueprint-approval-secret-value-32-bytes"
                ),
                "OASIS_VECTOR_SEARCH": "disabled",
                "OASIS_EMBEDDING_PROVIDER": "disabled",
            },
        )
        feedback_environment.start()
        self.addCleanup(feedback_environment.stop)
        self.client = TestClient(app)

    def test_dashboard_and_health_routes(self) -> None:
        page = self.client.get("/")
        health = self.client.get("/api/health")

        self.assertEqual(200, page.status_code)
        self.assertIn("One RPG user stories", page.text)
        self.assertIn("FRAMEWORK GRAPH RAG", page.text)
        self.assertIn("QA FEEDBACK FLYWHEEL", page.text)
        self.assertIn("includeFrameworkContext", page.text)
        self.assertIn('alt="OASIS - Quality, on autopilot"', page.text)
        self.assertIn("OASIS - Ocean teal and amber", page.text)
        self.assertIn('id="allowHostedUpdate"', page.text)
        self.assertIn('id="failureModel"', page.text)
        self.assertIn('id="allowHostedFailureInvestigation"', page.text)
        self.assertIn('id="startInvestigation"', page.text)
        self.assertIn('id="generationBlueprintDialog"', page.text)
        self.assertIn('id="generationArtifactBlueprints"', page.text)
        self.assertIn("Step-definition and page-object changes", page.text)
        self.assertIn('id="generationProgress"', page.text)
        self.assertIn('role="progressbar"', page.text)
        self.assertIn('class="generation-wheel"', page.text)
        self.assertIn('data-view-target="run"', page.text)
        self.assertLess(page.text.index('id="activity"'), page.text.index('id="runFramework"'))
        self.assertIn("TEST AUTOMATION FRAMEWORK", page.text)
        self.assertIn("FEATURE FILE TO RUN", page.text)
        self.assertIn("Browse framework", page.text)
        self.assertIn("RPGAutomation requires Node.js 20+", page.text)
        self.assertIn("?v=", page.text)
        self.assertIn('id="executionReport"', page.text)
        self.assertIn('id="refreshRunReport"', page.text)
        self.assertIn('id="reportStartedAt"', page.text)
        self.assertIn('id="frameworkReportFrame"', page.text)
        self.assertIn('id="downloadFrameworkReport"', page.text)
        self.assertIn("EXECUTION REPORT", page.text)
        self.assertIn('id="investigateFailure"', page.text)
        self.assertIn("approve that specific file", page.text)
        self.assertIn("Reject remaining files", page.text)
        self.assertIn('data-view-target="jira"', page.text)
        self.assertIn('id="fetchAnalyzeJira"', page.text)
        self.assertIn('placeholder="ZS0001"', page.text)
        self.assertIn('value="Unspecified">Unspecified</option>', page.text)
        self.assertIn("ZS0001, ZS0002, or ZS003", page.text)
        self.assertIn("Prepare context for generation", page.text)
        self.assertIn("Review context before model request", page.text)
        self.assertIn("Story Teller", page.text)
        self.assertIn("generationConsole", page.text)
        self.assertIn('id="themeSelect"', page.text)
        self.assertEqual({"status": "ok", "service": "OASIS"}, health.json())
        logo = self.client.get("/static/oasis-logo.png")
        self.assertEqual(200, logo.status_code)
        self.assertEqual("image/png", logo.headers["content-type"].split(";")[0])

    def test_clarification_job_status_is_not_rendered_as_complete(self) -> None:
        job_id = "clarification-status-test"
        generation_jobs[job_id] = {
            "status": "running",
            "progress": {
                "percentage": 0,
                "stage": "queued",
                "message": "Generation job accepted.",
            },
            "events": [],
        }
        self.addCleanup(generation_jobs.pop, job_id, None)
        result = {
            "question": "Please provide the missing application detail.",
            "artifacts": [],
        }
        with patch(
            "oasis.web._build_generation_proposal_with_repairs",
            new_callable=AsyncMock,
            return_value=result,
        ):
            asyncio.run(_run_generation_job(
                job_id,
                GenerationProposalRequest(
                    story_id="RPG-101",
                    framework_path="C:\\framework",
                ),
                None,
            ))

        state = generation_jobs[job_id]
        self.assertEqual("completed", state["status"])
        self.assertEqual("awaiting-clarification", state["progress"]["stage"])
        self.assertEqual(100, state["progress"]["percentage"])
        script = self.client.get("/static/app.js")
        self.assertEqual(200, script.status_code)
        self.assertIn('"awaiting-clarification": "Needs clarification"', script.text)

    def test_models_route_exposes_enabled_copilot_default_and_capability_routes(self) -> None:
        response = self.client.get("/api/models")

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["configured"])
        self.assertEqual("copilot-gpt-4.1", response.json()["profiles"][0]["name"])
        self.assertEqual(
            "github_copilot/gpt-4.1",
            response.json()["routes"]["code_generation"][0]["model"],
        )

    @patch("oasis.web.application_context_for_story")
    @patch("oasis.web.analyze_story", new_callable=AsyncMock)
    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_jira_route_fetches_one_mocked_story_and_returns_grounded_analysis(
        self,
        call_mcp: AsyncMock,
        analyze_story: AsyncMock,
        application_context_for_story,
    ) -> None:
        story = {
            "id": "ZS0001",
            "title": "Open eForms",
            "description": "As a One RPG User I should be able to open eforms.",
            "acceptanceCriteria": ["eforms Home page successfully loaded"],
            "status": "Unspecified",
        }
        application_context = {
            "application": {"name": "One RPG"},
            "userProvidedRequirements": [],
            "savedApplicationNotes": [],
        }
        call_mcp.return_value = story
        application_context_for_story.return_value = application_context
        analyze_story.return_value = {"summary": "Story summary.", "criteria": [], "questions": []}

        response = self.client.post(
            "/api/jira/fetch-analyze",
            json={"story_id": "zs0001"},
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(story, response.json()["story"])
        call_mcp.assert_awaited_once_with(
            "jira",
            "get_user_story",
            {"story_id": "ZS0001"},
        )
        analyze_story.assert_awaited_once_with(
            story,
            model_router=ANY,
            model_profile=None,
            application_context=application_context,
            allow_cloud_sharing=False,
        )

    @patch("oasis.web.application_context_for_story")
    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_jira_analysis_blocks_cloud_without_per_request_consent(
        self,
        call_mcp: AsyncMock,
        application_context_for_story,
    ) -> None:
        from oasis.models import ModelProfile
        from oasis.web import model_router

        story = {
            "id": "ZS0001",
            "title": "Open eForms",
            "description": "Open eForms from One RPG.",
            "acceptanceCriteria": ["The eForms page loads."],
        }
        call_mcp.return_value = story
        application_context_for_story.return_value = {
            "application": {"name": "One RPG"},
            "userProvidedRequirements": [],
            "savedApplicationNotes": [],
        }

        with patch.object(
            model_router,
            "profiles",
            [ModelProfile(
                name="cloud-analysis",
                model="openai/example",
                capabilities=["story_analysis"],
            )],
        ):
            response = self.client.post(
                "/api/jira/fetch-analyze",
                json={"story_id": "ZS0001", "model_profile": "cloud-analysis"},
            )

        self.assertEqual(200, response.status_code)
        self.assertNotIn("analysis", response.json())
        self.assertIn(
            "External model requests are disabled",
            response.json()["analysisError"],
        )

    @patch("oasis.web.analyze_story", new_callable=AsyncMock)
    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_jira_story_remains_visible_when_model_analysis_is_unavailable(
        self,
        call_mcp: AsyncMock,
        analyze_story: AsyncMock,
    ) -> None:
        story = {
            "id": "RPG-101",
            "title": "Create character",
            "description": "As a player, I want a character.",
            "acceptanceCriteria": ["A name can be entered."],
            "status": "Ready",
        }
        call_mcp.return_value = story
        analyze_story.side_effect = RuntimeError(
            "Model profile 'copilot-gpt-4.1' failed: HTTP 402: provider monthly "
            "quota exceeded; check your Copilot plan or quota reset."
        )

        response = self.client.post(
            "/api/jira/fetch-analyze",
            json={"story_id": "RPG-101"},
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(story, response.json()["story"])
        self.assertIn("HTTP 402", response.json()["analysisError"])
        self.assertIn("monthly quota exceeded", response.json()["analysisError"])
        self.assertNotIn("analysis", response.json())

    @patch("oasis.web.framework_metadata_summary")
    @patch("oasis.web.refresh_framework_metadata")
    @patch("oasis.web.analyze_story", new_callable=AsyncMock)
    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_jira_fetch_includes_framework_evidence_when_selected(
        self,
        call_mcp: AsyncMock,
        analyze_story: AsyncMock,
        refresh_metadata,
        metadata_summary,
    ) -> None:
        call_mcp.return_value = {
            "id": "RPG-101",
            "title": "Create character",
            "description": "As a player, I want a character.",
            "acceptanceCriteria": ["A name can be entered."],
            "status": "Ready",
        }
        analyze_story.return_value = {"summary": "Story summary.", "criteria": [], "questions": []}
        refresh_metadata.return_value = {
            "frameworkPath": "C:\\framework",
            "frameworkType": "playwright-cucumber",
            "analysisComplete": True,
            "pageObjects": [{"name": "CharacterPage", "path": "src/pages/character.ts", "methods": ["open"]}],
            "callHierarchy": [],
            "issues": {},
            "inventory": {
                "features": [{
                    "path": "features/character.feature",
                    "name": "Character",
                    "scenarios": [{"name": "Create character", "steps": []}],
                }],
            },
        }
        metadata_summary.return_value = {"metadataFingerprint": "fingerprint"}

        response = self.client.post(
            "/api/jira/fetch-analyze",
            json={"story_id": "RPG-101", "framework_path": "C:\\framework"},
        )

        self.assertEqual(200, response.status_code, response.text)
        evidence = response.json()["frameworkEvidence"]
        self.assertEqual("features/character.feature", evidence["navigation"][0]["path"])
        self.assertEqual(["open"], evidence["pageObjects"][0]["methods"])
        self.assertFalse(evidence["propertyInventorySupported"])
        refresh_metadata.assert_called_once_with("C:\\framework")

    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_unknown_jira_key_returns_not_found(
        self,
        call_mcp: AsyncMock,
    ) -> None:
        call_mcp.side_effect = RuntimeError(
            "No mocked Jira story found with ID RPG-999."
        )

        response = self.client.post(
            "/api/jira/fetch-analyze",
            json={"story_id": "RPG-999"},
        )

        self.assertEqual(404, response.status_code)
        self.assertIn("RPG-999", response.json()["detail"])

    @patch("oasis.web.propose_story_artifacts", new_callable=AsyncMock)
    def test_generation_requires_explicit_framework_context_consent(
        self,
        propose_story_artifacts: AsyncMock,
    ) -> None:
        response = self.client.post(
            "/api/generate/proposals",
            json={
                "story_id": "RPG-101",
                "framework_path": "C:\\framework",
            },
        )

        self.assertEqual(400, response.status_code)
        self.assertIn("Enable framework-context sharing", response.json()["detail"])
        propose_story_artifacts.assert_not_awaited()

    @patch("oasis.web._record_generation_failure", return_value="")
    @patch("oasis.web._build_generation_proposal_with_repairs", new_callable=AsyncMock)
    @patch("oasis.web._start_generation_feedback_case")
    @patch("oasis.web._generation_profile")
    def test_generation_route_requires_an_approved_blueprint(
        self,
        generation_profile,
        start_case,
        build_proposal: AsyncMock,
        record_failure,
    ) -> None:
        generation_profile.return_value = SimpleNamespace(
            name="cloud-coder",
            model="openai/example-model",
        )
        build_proposal.side_effect = RuntimeError(
            "External models are disabled for source-bearing requests."
        )
        response = self.client.post(
            "/api/generate/proposals",
            json={
                "story_id": "RPG-101",
                "framework_path": "C:\\framework",
                "include_framework_context": True,
            },
        )

        self.assertEqual(409, response.status_code)
        self.assertIn("Approve a feature blueprint", response.json()["detail"])
        build_proposal.assert_not_awaited()
        start_case.assert_not_called()

    def test_unexpected_generation_error_is_logged_and_feedback_is_failed(self) -> None:
        profile = SimpleNamespace(
            name="copilot-gpt-4.1",
            model="github_copilot/gpt-4.1",
        )
        context_id = "unexpected-generation-error-context"
        generation_contexts[context_id] = {
            "context": {
                "story_id": "ZS0001",
                "framework_path": str(Path("C:\\framework").resolve()),
            },
            "created_at": datetime.now(timezone.utc),
            "blueprint": {
                "id": "approved-blueprint",
                "payload": {
                    "blueprint": {
                        "analysis": "Approved feature blueprint.",
                        "question": None,
                        "feature_content": "Feature: Example",
                        "evidence_paths": ["features/smoke.feature"],
                        "criteria_covered": ["AC1"],
                    },
                    "modelProfile": "copilot-gpt-4.1",
                    "model": "github_copilot/gpt-4.1",
                },
                "approved": True,
                "consumed": False,
            },
        }
        self.addCleanup(generation_contexts.pop, context_id, None)
        with (
            patch("oasis.web._generation_profile", return_value=profile),
            patch("oasis.web._start_generation_feedback_case") as start_case,
            patch(
                "oasis.web._build_generation_proposal_with_repairs",
                new_callable=AsyncMock,
                side_effect=TypeError("unexpected proposal failure"),
            ),
            patch("oasis.web._record_generation_failure", return_value="") as record_failure,
            patch("oasis.web.logger.exception") as log_exception,
        ):
            response = self.client.post(
                "/api/generate/proposals",
                json={
                    "story_id": "ZS0001",
                    "framework_path": "C:\\framework",
                    "include_framework_context": True,
                    "allow_cloud_sharing": True,
                    "context_id": context_id,
                    "blueprint_id": "approved-blueprint",
                },
            )

        self.assertEqual(500, response.status_code)
        self.assertIn("Check the OASIS server log", response.json()["detail"])
        start_case.assert_called_once()
        case_id = start_case.call_args.args[1]
        self.assertIn(case_id, response.json()["detail"])
        record_failure.assert_called_once_with(case_id, "generation_unexpected_error")
        log_exception.assert_called_once_with(
            "Generation proposal request %s failed unexpectedly.",
            case_id,
        )

    @patch("oasis.web.propose_story_artifacts", new_callable=AsyncMock)
    @patch("oasis.web.prepare_story_artifacts_context", new_callable=AsyncMock)
    def test_generation_context_is_prepared_and_returned_before_model_request(
        self,
        prepare_context: AsyncMock,
        propose_story_artifacts: AsyncMock,
    ) -> None:
        prepare_context.return_value = {
            "story_id": "ZS0001",
            "framework_path": "C:\\framework",
            "story": {
                "id": "ZS0001",
                "title": "Open eForms",
                "description": "Open eForms through My Applications.",
                "acceptanceCriteria": [
                    "The eForms page loads.",
                    "",
                    None,
                    "The Zensar eForm image is visible.",
                ],
            },
            "application_context": {
                "userProvidedRequirements": [{
                    "name": "User-provided eForms navigation",
                    "provenance": "user-provided",
                }],
                "savedApplicationNotes": [],
            },
            "retrieved": {
                "context": "[page_object: OneRpgPage | source: src/pages/OneRpgPage.ts]",
                "matches": [{
                    "kind": "page_object",
                    "label": "OneRpgPage",
                    "source": "src/pages/OneRpgPage.ts",
                }],
            },
            "summary": {"filesIndexed": 17, "nodes": 117, "relationships": 153},
            "metadata_summary": {
                "frameworkType": "playwright-cucumber",
                "metadataFile": "framework.json",
                "metadataFingerprint": "fingerprint",
                "metadataComplete": True,
                "frameworkFileCount": 17,
                "featureFileCount": 3,
                "testCaseCount": 3,
                "hookCount": 2,
            },
            "source_paths": ["src/pages/OneRpgPage.ts"],
            "destination_paths": ["features/smoke.feature", "src/pages/OneRpgPage.ts"],
            "destination_directories": ["features", "src/pages"],
        }

        response = self.client.post(
            "/api/generate/context",
            json={"story_id": "ZS0001", "framework_path": "C:\\framework"},
        )

        self.assertEqual(200, response.status_code, response.text)
        self.assertTrue(response.json()["contextId"])
        self.assertEqual("playwright-cucumber", response.json()["framework"]["type"])
        self.assertEqual(
            ["AC1", "AC2"],
            [item["id"] for item in response.json()["acceptanceCriteria"]],
        )
        self.assertEqual(
            "user-provided",
            response.json()["applicationContext"]["userProvidedRequirements"][0]["provenance"],
        )
        self.assertIn("OneRpgPage", response.json()["frameworkContext"])
        prepare_context.assert_awaited_once()
        propose_story_artifacts.assert_not_awaited()

    @patch("oasis.web._build_generation_proposal_with_repairs", new_callable=AsyncMock)
    @patch("oasis.web._generation_profile")
    def test_generation_repairs_are_automatic_not_user_triggered(
        self,
        generation_profile,
        build_proposal: AsyncMock,
    ) -> None:
        from oasis.feedback_store import start_case

        context_id = "single-repair-attempt"
        case_id = "feedback-case-for-repair"
        start_case(
            case_id=case_id,
            story_id="ZS0001",
            framework_path="C:\\framework",
            framework_fingerprint="fingerprint",
            candidate_engine="llm",
            model_name="ollama-local",
        )
        generation_contexts[context_id] = {
            "context": {},
            "created_at": datetime.now(timezone.utc),
            "repair_attempts": 0,
            "feedback_case_id": case_id,
        }
        generation_profile.return_value = SimpleNamespace(
            name="ollama-local",
            model="ollama_chat/qwen:latest",
        )
        build_proposal.return_value = {"artifacts": []}
        request = {
            "story_id": "ZS0001",
            "framework_path": "C:\\framework",
            "context_id": context_id,
            "repair_feedback": "Correct the uncovered criterion.",
            "include_framework_context": True,
        }
        try:
            response = self.client.post("/api/generate/jobs", json=request)

            self.assertEqual(400, response.status_code, response.text)
            self.assertIn("applied automatically", response.json()["detail"])
            build_proposal.assert_not_awaited()
        finally:
            generation_contexts.pop(context_id, None)

    @patch("oasis.web.search_verified_experiences")
    @patch("oasis.web.propose_story_artifacts", new_callable=AsyncMock)
    def test_generation_proposal_is_staged_until_individual_file_approval(
        self,
        propose_story_artifacts: AsyncMock,
        search_verified_experiences,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            framework = Path(temporary_directory)
            (framework / "features").mkdir()
            steps = framework / "src" / "steps"
            steps.mkdir(parents=True)
            (steps / "existing.steps.ts").write_text("Given('known step', () => {});", encoding="utf-8")
            proposal_path = framework / "features" / "rpg-101.feature"
            second_proposal_path = framework / "features" / "rpg-102.feature"
            propose_story_artifacts.return_value = {
                "analysis": "Uses framework evidence.",
                "question": None,
                "story": {"id": "RPG-101", "acceptanceCriteria": []},
                "frameworkAnalysis": {
                    "metadataComplete": True,
                    "duplicateClasses": [],
                    "duplicateMethods": [],
                    "duplicateFunctions": [],
                    "duplicateSteps": [],
                    "unresolvedCalls": [],
                },
                "artifacts": [
                    {
                        "path": "features/rpg-101.feature",
                        "purpose": "Test the supplied story using existing framework conventions.",
                        "evidencePaths": ["src/steps/existing.steps.ts"],
                        "criteriaCovered": [],
                        "content": "Feature: Example one\n",
                    },
                    {
                        "path": "features/rpg-102.feature",
                        "purpose": "Test another supplied scenario using existing conventions.",
                        "evidencePaths": ["src/steps/existing.steps.ts"],
                        "criteriaCovered": [],
                        "content": "Feature: Example two\n",
                    },
                ],
                "sourcePaths": ["src/steps/existing.steps.ts"],
                "destinationPaths": [
                    "features/smoke.feature",
                    "src/steps/existing.steps.ts",
                ],
            }
            prior_example_content = "Feature: Verified local pattern\n"
            search_verified_experiences.return_value = [{
                "storyId": "RPG-100",
                "path": "features/rpg-100.feature",
                "content": prior_example_content,
                "similarity": 0.91,
            }]
            context_id = "verified-example-test-context"
            generation_contexts[context_id] = {
                "context": {
                    "story_id": "RPG-101",
                    "framework_path": str(framework.resolve()),
                    "story": {
                        "id": "RPG-101",
                        "title": "Open character selection",
                        "description": "Open the character selection screen.",
                        "acceptanceCriteria": ["The character screen is visible."],
                    },
                    "metadata_summary": {"metadataFingerprint": "framework-test-fingerprint"},
                    "retrieved": {"context": "Existing framework source.", "matches": []},
                    "source_paths": ["src/steps/existing.steps.ts"],
                    "destination_paths": ["features/rpg-101.feature"],
                },
                "created_at": datetime.now(timezone.utc),
                "repair_attempts": 0,
                "feedback_case_id": None,
                "blueprint": {
                    "id": "approved-blueprint",
                    "payload": {
                        "blueprint": {
                            "analysis": "Approved feature blueprint.",
                            "question": None,
                            "feature_content": "Feature: Example",
                            "evidence_paths": ["features/smoke.feature"],
                            "criteria_covered": ["AC1"],
                        },
                        "modelProfile": "ollama-local",
                        "model": "ollama/model",
                    },
                    "approved": True,
                    "consumed": False,
                },
            }
            self.addCleanup(generation_contexts.pop, context_id, None)

            response = self.client.post(
                "/api/generate/proposals",
                json={
                    "story_id": "RPG-101",
                    "framework_path": str(framework),
                    "include_framework_context": True,
                    "allow_cloud_sharing": True,
                    "context_id": context_id,
                    "blueprint_id": "approved-blueprint",
                },
            )

            self.assertEqual(200, response.status_code, response.text)
            search_verified_experiences.assert_called_once()
            prepared_context = propose_story_artifacts.await_args.kwargs[
                "prepared_context"
            ]
            approval_payload = propose_story_artifacts.await_args.kwargs[
                "approved_blueprint"
            ]
            self.assertTrue(approval_payload["approvalToken"])
            self.assertTrue(generation_contexts[context_id]["blueprint"]["consumed"])
            self.assertIn(
                prior_example_content,
                prepared_context["retrieved"]["context"],
            )
            self.assertEqual(
                "qa_verified_example",
                prepared_context["retrieved"]["matches"][-1]["kind"],
            )
            self.assertNotIn(prior_example_content, response.text)
            self.assertFalse(proposal_path.exists())
            self.assertFalse(second_proposal_path.exists())
            artifacts = response.json()["artifacts"]
            self.assertEqual(2, len(artifacts))
            approved = self.client.post(
                "/api/generate/approve-file",
                json={
                    "proposal_id": response.json()["proposalId"],
                    "file_id": artifacts[0]["fileId"],
                },
            )

            self.assertEqual(200, approved.status_code, approved.text)
            self.assertEqual("approved", approved.json()["status"])
            self.assertTrue(approved.json()["feedback"]["recorded"])
            self.assertTrue(proposal_path.is_file())
            self.assertFalse(second_proposal_path.exists())
            feature_content = proposal_path.read_text(encoding="utf-8")
            with patch("oasis.web.call_mcp", new_callable=AsyncMock) as call_mcp:
                call_mcp.return_value = {
                    "passed": True,
                    "timedOut": False,
                    "exitCode": 0,
                    "durationSeconds": 1.0,
                    "reportPath": "oasis-reports/run-1.json",
                    "featurePath": "features/rpg-101.feature",
                    "featureSha256": hashlib.sha256(
                        feature_content.encode("utf-8")
                    ).hexdigest(),
                }
                run_response = self.client.post(
                    "/api/run",
                    json={
                        "framework_path": str(framework),
                        "executable": "npx",
                        "args": ["cucumber-js"],
                        "feature_path": "features/rpg-101.feature",
                    },
                )
            self.assertEqual(200, run_response.status_code, run_response.text)
            self.assertEqual(
                "verified_positive",
                run_response.json()["feedback"]["labelStrength"],
            )
            summary = self.client.get(
                "/api/flywheel/status",
                params={"framework_path": str(framework)},
            )
            self.assertEqual(200, summary.status_code, summary.text)
            self.assertEqual(1, summary.json()["artifacts"]["approved"])
            self.assertEqual(1, summary.json()["runs"]["linked"])
            self.assertEqual(1, summary.json()["verifiedPositiveArtifacts"])
            self.assertEqual(0, summary.json()["embeddedVerifiedExamples"])

            approved_second = self.client.post(
                "/api/generate/approve-file",
                json={
                    "proposal_id": response.json()["proposalId"],
                    "file_id": artifacts[1]["fileId"],
                },
            )

            self.assertEqual(200, approved_second.status_code, approved_second.text)
            self.assertEqual("approved", approved_second.json()["status"])
            self.assertTrue(second_proposal_path.is_file())

    @patch("oasis.web.stage_generation")
    @patch("oasis.web.propose_story_artifacts", new_callable=AsyncMock)
    def test_generation_job_previews_blueprint_before_code_generation(
        self,
        propose_story_artifacts: AsyncMock,
        stage_generation,
    ) -> None:
        from oasis.web import model_router

        async def emit_progress(**kwargs):
            kwargs["progress"]("Fetching the selected story from Jira MCP.", 10, "fetch-story")
            kwargs["progress"](
                "Refreshing framework metadata and Graph RAG index.",
                22,
                "index-framework",
            )
            kwargs["progress"](
                "Requesting a framework-validated proposal from Generate MCP.",
                45,
                "model-proposal",
            )
            return {
                "analysis": "No changes justified.",
                "question": None,
                "artifacts": [{
                    "path": "features/rpg-101.feature",
                    "operation": "create",
                    "content": "Feature: Example\n",
                    "diff": "+Feature: Example\n",
                }],
                "implementationPlan": {
                    "reusableSteps": [],
                    "missingSteps": ["I open the example"],
                },
                "approvedBlueprint": {
                    "blueprint": {
                        "analysis": "Blueprint approved by server after user review.",
                        "question": None,
                        "feature_content": "Feature: Example",
                        "evidence_paths": ["features/smoke.feature"],
                        "criteria_covered": ["AC1"],
                    },
                    "modelProfile": "ollama-local",
                    "model": "ollama/model",
                },
                "sourcePaths": [],
                "destinationPaths": [],
            }

        propose_story_artifacts.side_effect = emit_progress
        stage_generation.return_value = {"proposalId": "proposal", "artifacts": []}
        context_id = "generation-blueprint-stage-test"
        framework_path = str(Path("C:\\framework").resolve())
        generation_contexts[context_id] = {
            "context": {
                "story_id": "RPG-101",
                "framework_path": framework_path,
            },
            "created_at": datetime.now(timezone.utc),
        }
        self.addCleanup(generation_contexts.pop, context_id, None)
        with patch.object(
            model_router,
            "profiles_for",
            return_value=[SimpleNamespace(name="ollama-local", model="ollama/model")],
        ):
            start = self.client.post(
                "/api/generate/jobs",
                json={
                    "story_id": "RPG-101",
                    "framework_path": framework_path,
                    "context_id": context_id,
                    "phase": "blueprint",
                    "include_framework_context": True,
                },
            )
            self.assertEqual(202, start.status_code, start.text)
            job_id = start.json()["jobId"]
            state = None
            for _ in range(100):
                state = self.client.get(f"/api/generate/jobs/{job_id}").json()
                if state["status"] != "running":
                    break
                time.sleep(0.01)

        self.assertEqual("completed", state["status"])
        messages = [event["message"] for event in state["events"]]
        self.assertTrue(any("Fetching the selected story" in message for message in messages))
        self.assertTrue(any("Graph RAG" in message for message in messages))
        self.assertTrue(any("Generate MCP" in message for message in messages))
        percentages = [event["percentage"] for event in state["events"]]
        self.assertEqual(sorted(percentages), percentages)
        self.assertEqual(100, state["progress"]["percentage"])
        self.assertEqual("complete", state["progress"]["stage"])
        self.assertIn("result", state)
        self.assertIn("blueprintId", state["result"])
        propose_story_artifacts.assert_awaited_once()
        self.assertTrue(propose_story_artifacts.await_args.kwargs["blueprint_only"])
        stage_generation.assert_not_called()
        implementation = self.client.post(
            "/api/generate/jobs",
            json={
                "story_id": "RPG-101",
                "framework_path": framework_path,
                "context_id": context_id,
                "phase": "implementation",
                "include_framework_context": True,
            },
        )
        self.assertEqual(409, implementation.status_code)
        self.assertIn("approve", implementation.json()["detail"].lower())

    @patch("oasis.web.propose_story_artifacts", new_callable=AsyncMock)
    def test_generation_job_surfaces_nested_tool_failure(
        self,
        propose_story_artifacts: AsyncMock,
    ) -> None:
        from oasis.web import model_router

        failure = ExceptionGroup(
            "unhandled errors in a TaskGroup",
            [
                ExceptionGroup(
                    "tool execution failed",
                    [RuntimeError("Proposal rejected because existing methods were removed.")],
                )
            ],
        )

        async def fail_during_model_proposal(**kwargs):
            kwargs["progress"](
                "Requesting a framework-validated artifact proposal from Generate MCP.",
                45,
                "model-proposal",
            )
            raise failure

        propose_story_artifacts.side_effect = fail_during_model_proposal
        context_id = "generation-implementation-stage-test"
        framework_path = str(Path("C:\\framework").resolve())
        generation_contexts[context_id] = {
            "context": {
                "story_id": "RPG-101",
                "framework_path": framework_path,
                "story": {
                    "id": "RPG-101",
                    "title": "Open character selection",
                    "description": "Open the character selection screen.",
                    "acceptanceCriteria": ["The character screen is visible."],
                },
                "metadata_summary": {"metadataFingerprint": "fingerprint"},
                "retrieved": {"context": "Existing framework source.", "matches": []},
                "source_paths": ["features/smoke.feature"],
                "destination_paths": ["features"],
            },
            "created_at": datetime.now(timezone.utc),
            "blueprint": {
                "id": "approved-blueprint",
                "payload": {
                    "blueprint": {
                        "analysis": "Approved feature blueprint.",
                        "question": None,
                        "feature_content": "Feature: Example",
                        "evidence_paths": ["features/smoke.feature"],
                        "criteria_covered": ["AC1"],
                    },
                    "modelProfile": "ollama-local",
                    "model": "ollama/model",
                },
                "approved": False,
                "consumed": False,
            },
        }
        self.addCleanup(generation_contexts.pop, context_id, None)
        with patch.object(
            model_router,
            "profiles_for",
            return_value=[SimpleNamespace(name="ollama-local", model="ollama/model")],
        ):
            start = self.client.post(
                "/api/generate/jobs",
                json={
                    "story_id": "RPG-101",
                    "framework_path": framework_path,
                    "context_id": context_id,
                    "blueprint_id": "approved-blueprint",
                    "include_framework_context": True,
                },
            )
            self.assertEqual(202, start.status_code, start.text)
            job_id = start.json()["jobId"]
            state = None
            for _ in range(100):
                state = self.client.get(f"/api/generate/jobs/{job_id}").json()
                if state["status"] != "running":
                    break
                time.sleep(0.01)

        self.assertEqual("failed", state["status"])
        self.assertIn("Proposal rejected because existing methods were removed.", state["error"])
        self.assertEqual("failed", state["progress"]["stage"])
        self.assertEqual(81, state["progress"]["percentage"])
        self.assertTrue(state["repairable"])
        self.assertIn("Generation stopped:", state["events"][-1]["message"])
        self.assertEqual(3, propose_story_artifacts.await_count)
        repair_events = [
            event for event in state["events"]
            if "self-correction attempt" in event["message"]
        ]
        self.assertEqual(2, len(repair_events))

    def test_only_candidate_validation_errors_allow_repair(self) -> None:
        from oasis.web import _is_repairable_generation_error

        self.assertTrue(
            _is_repairable_generation_error(
                ValueError("Generation quality gate failed: uncovered criteria.")
            )
        )
        self.assertTrue(
            _is_repairable_generation_error(
                ValueError(
                    "Proposed artifact features/eforms.feature cites framework "
                    "evidence not retrieved for this request."
                )
            )
        )
        self.assertFalse(
            _is_repairable_generation_error(TimeoutError("Generation timed out."))
        )

    @patch("oasis.web.run_story_workflow", new_callable=AsyncMock)
    def test_update_proposal_is_staged_until_file_approval(self, run_story_workflow) -> None:
        from oasis.web import model_router

        with tempfile.TemporaryDirectory() as temporary_directory:
            framework = Path(temporary_directory)
            (framework / "features").mkdir()
            feature_path = framework / "features" / "existing.feature"
            original = (
                "Feature: Character\n"
                "  # <oasis-generated>\n"
                "  Scenario: Old behavior\n"
                "  # </oasis-generated>\n"
            )
            updated = original.replace("Old behavior", "Updated behavior")
            feature_path.write_text(original, encoding="utf-8")
            run_story_workflow.return_value = {
                "artifactPath": "features/existing.feature",
                "artifactContent": updated,
                "updated": True,
            }
            with patch.object(
                model_router,
                "profiles_for",
                return_value=[SimpleNamespace(name="update-model", model="openai/example")],
            ):
                response = self.client.post(
                    "/api/update/proposals",
                    json={
                        "story_id": "RPG-101",
                        "framework_path": str(framework),
                        "artifact_path": "features/existing.feature",
                        "model_profile": "update-model",
                        "include_framework_context": True,
                        "allow_cloud_sharing": True,
                    },
                )

            self.assertEqual(200, response.status_code, response.text)
            self.assertEqual(original, feature_path.read_text(encoding="utf-8"))
            artifact = response.json()["artifacts"][0]
            approved = self.client.post(
                "/api/generate/approve-file",
                json={
                    "proposal_id": response.json()["proposalId"],
                    "file_id": artifact["fileId"],
                },
            )

            self.assertEqual(200, approved.status_code, approved.text)
            self.assertEqual("approved", approved.json()["status"])
            self.assertEqual(updated, feature_path.read_text(encoding="utf-8"))
            run_story_workflow.assert_awaited_once()
            self.assertTrue(run_story_workflow.await_args.kwargs["allow_cloud_sharing"])

    def test_update_proposal_requires_framework_context_consent(self) -> None:
        response = self.client.post(
            "/api/update/proposals",
            json={
                "story_id": "RPG-101",
                "framework_path": "C:\\framework",
                "artifact_path": "features/existing.feature",
            },
        )

        self.assertEqual(400, response.status_code)
        self.assertIn("framework-context sharing", response.json()["detail"])

    @patch("oasis.web.run_story_workflow", new_callable=AsyncMock)
    def test_cloud_update_no_longer_shows_model_consent_prompt(
        self,
        run_story_workflow: AsyncMock,
    ) -> None:
        run_story_workflow.side_effect = RuntimeError(
            "External models are disabled for source-bearing requests."
        )
        with patch(
            "oasis.web.model_router.profiles_for",
            return_value=[SimpleNamespace(name="cloud", model="openai/example")],
        ):
            response = self.client.post(
                "/api/update/proposals",
                json={
                    "story_id": "RPG-101",
                    "framework_path": "C:\\framework",
                    "artifact_path": "features/existing.feature",
                    "include_framework_context": True,
                },
            )

        self.assertEqual(502, response.status_code)
        self.assertIn("External models are disabled", response.json()["detail"])
        run_story_workflow.assert_awaited_once()

    @patch("oasis.web.knowledge_status")
    def test_graph_status_exposes_index_for_requested_framework(self, knowledge_status) -> None:
        knowledge_status.return_value = {
            "indexed": True,
            "frameworkPath": "C:\\RPGAutomation",
            "filesIndexed": 13,
            "nodes": 64,
            "relationships": 81,
        }

        response = self.client.get(
            "/api/knowledge/status?framework_path=C%3A%5CRPGAutomation"
        )

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["indexed"])
        self.assertEqual(13, response.json()["filesIndexed"])

    @patch("oasis.web.index_framework")
    def test_graph_index_route_indexes_the_selected_framework(self, index_framework) -> None:
        index_framework.return_value = {
            "indexed": True,
            "frameworkPath": "C:\\RPGAutomation",
            "filesIndexed": 13,
            "nodes": 64,
            "relationships": 81,
        }

        response = self.client.post(
            "/api/knowledge/index",
            json={"framework_path": "C:\\RPGAutomation"},
        )

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["indexed"])
        index_framework.assert_called_once_with("C:\\RPGAutomation")

    @patch("oasis.web.save_application_note")
    def test_story_teller_saves_application_details_with_provenance(self, save_note) -> None:
        save_note.return_value = {
            "id": "note-id",
            "title": "Inventory",
            "content": "Potion quantities are shown.",
            "provenance": "user-provided",
        }

        response = self.client.post(
            "/api/knowledge/application-notes",
            json={"title": "Inventory", "content": "Potion quantities are shown."},
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("user-provided", response.json()["provenance"])
        save_note.assert_called_once_with("Inventory", "Potion quantities are shown.")

    @patch("oasis.web.list_framework_directories")
    def test_framework_browser_lists_local_folders(self, list_directories) -> None:
        list_directories.return_value = {
            "rootPath": "C:\\Users\\rs75516",
            "currentPath": "C:\\Users\\rs75516",
            "parentPath": None,
            "isFramework": False,
            "directories": [{"name": "RPGAutomation", "path": "C:\\Users\\rs75516\\RPGAutomation"}],
        }

        response = self.client.get("/api/frameworks/browse")

        self.assertEqual(200, response.status_code)
        self.assertEqual("RPGAutomation", response.json()["directories"][0]["name"])
        list_directories.assert_called_once_with(None)

    @patch("oasis.web.list_framework_features")
    def test_framework_features_route_returns_files_and_runner(self, list_features) -> None:
        list_features.return_value = {
            "frameworkPath": "C:\\Users\\rs75516\\RPGAutomation",
            "runner": {"executable": "node", "args": ["--import", "tsx"]},
            "features": ["features/smoke.feature"],
        }

        response = self.client.get(
            "/api/frameworks/features?framework_path=C%3A%5CUsers%5Crs75516%5CRPGAutomation"
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(["features/smoke.feature"], response.json()["features"])
        self.assertEqual("node", response.json()["runner"]["executable"])

    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_stories_route_uses_jira_mcp(self, call_mcp: AsyncMock) -> None:
        call_mcp.return_value = [{"id": "RPG-101", "status": "Ready"}]

        response = self.client.get("/api/stories?status=Ready")

        self.assertEqual(200, response.status_code)
        self.assertEqual("RPG-101", response.json()[0]["id"])
        call_mcp.assert_awaited_once_with("jira", "list_user_stories", {"status": "Ready"})

    def test_legacy_generate_route_refuses_direct_framework_writes(
        self,
    ) -> None:
        response = self.client.post(
            "/api/generate",
            json={
                "story_id": "RPG-101",
                "framework_path": "C:\\framework",
                "framework_guidance": "Use the RPG page fixtures.",
                "model_profile": "ollama-local",
                "include_framework_context": True,
            },
        )

        self.assertEqual(410, response.status_code)
        self.assertIn("approve changes individually", response.json()["detail"])

    def test_legacy_update_route_refuses_direct_framework_writes(self) -> None:
        response = self.client.post(
            "/api/update",
            json={
                "story_id": "RPG-101",
                "framework_path": "C:\\framework",
                "artifact_path": "features\\existing.feature",
                "include_framework_context": True,
            },
        )

        self.assertEqual(410, response.status_code)
        self.assertIn("approve changes individually", response.json()["detail"])

    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_run_route_returns_report_even_for_failed_test_command(self, call_mcp: AsyncMock) -> None:
        call_mcp.return_value = {"passed": False, "exitCode": 2, "reportPath": "oasis-reports/run.json"}

        response = self.client.post(
            "/api/run",
            json={
                "framework_path": "C:\\framework",
                "executable": "python",
                "args": ["-m", "pytest"],
                "feature_path": "features/smoke.feature",
                "timeout_seconds": 30,
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertFalse(response.json()["passed"])
        call_mcp.assert_awaited_once_with(
            "run",
            "run_test_framework",
            {
                "framework_path": "C:\\framework",
                "executable": "python",
                "args": ["-m", "pytest"],
                "feature_path": "features/smoke.feature",
                "timeout_seconds": 30,
            },
        )

    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_run_route_forwards_validated_tags(self, call_mcp: AsyncMock) -> None:
        call_mcp.return_value = {"passed": True, "exitCode": 0}

        response = self.client.post(
            "/api/run",
            json={
                "framework_path": "C:\\framework",
                "executable": "node",
                "args": ["cucumber.js"],
                "tags": "@smoke and not @slow",
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(
            "@smoke and not @slow",
            call_mcp.await_args.args[2]["tags"],
        )

    def test_run_route_rejects_invalid_tag_expression(self) -> None:
        response = self.client.post(
            "/api/run",
            json={
                "framework_path": "C:\\framework",
                "executable": "node",
                "args": ["cucumber.js"],
                "tags": "@smoke; whoami",
            },
        )

        self.assertEqual(422, response.status_code)

    @patch("oasis.web.call_mcp", new_callable=AsyncMock)
    def test_run_route_allows_framework_waits_with_default_timeout(
        self,
        call_mcp: AsyncMock,
    ) -> None:
        call_mcp.return_value = {"passed": True, "exitCode": 0}

        response = self.client.post(
            "/api/run",
            json={
                "framework_path": "C:\\RPGAutomation",
                "executable": "node",
                "args": ["cucumber.js"],
                "feature_path": "features/tsc-portal.feature",
            },
        )

        self.assertEqual(200, response.status_code)
        call_mcp.assert_awaited_once_with(
            "run",
            "run_test_framework",
            {
                "framework_path": "C:\\RPGAutomation",
                "executable": "node",
                "args": ["cucumber.js"],
                "feature_path": "features/tsc-portal.feature",
                "timeout_seconds": 300,
            },
        )

    @patch("oasis.web.latest_run_report")
    def test_latest_run_route_returns_report_for_selected_framework(
        self,
        latest_run_report,
    ) -> None:
        latest_run_report.return_value = {
            "passed": False,
            "reportPath": "oasis-reports/run-1.json",
            "featurePath": "features/tsc-portal.feature",
        }

        response = self.client.get(
            "/api/run/latest?framework_path=C%3A%5CRPGAutomation"
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("features/tsc-portal.feature", response.json()["report"]["featurePath"])
        self.assertEqual("no-store", response.headers["cache-control"])
        latest_run_report.assert_called_once_with("C:\\RPGAutomation")

    def test_framework_report_route_opens_and_downloads_latest_html_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            reports = root / "reports"
            reports.mkdir()
            html_report = reports / "cucumber-report.html"
            html_report.write_text("<html><body>Run details</body></html>", encoding="utf-8")
            latest = {
                "frameworkReports": [
                    {"path": "reports/cucumber-report.html", "format": "html"},
                ],
            }
            with patch("oasis.web.latest_run_report", return_value=latest):
                opened = self.client.get(
                    "/api/run/report",
                    params={
                        "framework_path": str(root),
                        "report_path": "reports/cucumber-report.html",
                    },
                )
                downloaded = self.client.get(
                    "/api/run/report",
                    params={
                        "framework_path": str(root),
                        "report_path": "reports/cucumber-report.html",
                        "download": "true",
                    },
                )

        self.assertEqual(200, opened.status_code)
        self.assertIn("Run details", opened.text)
        self.assertIn("sandbox allow-scripts", opened.headers["content-security-policy"])
        self.assertNotIn("attachment", opened.headers.get("content-disposition", ""))
        self.assertEqual(200, downloaded.status_code)
        self.assertIn("attachment", downloaded.headers["content-disposition"])

    @patch("oasis.web.latest_run_report")
    def test_framework_report_route_rejects_artifacts_not_in_latest_run(
        self,
        latest_run_report,
    ) -> None:
        latest_run_report.return_value = {"frameworkReports": []}

        response = self.client.get(
            "/api/run/report",
            params={
                "framework_path": "C:\\RPGAutomation",
                "report_path": "reports/../../outside.html",
            },
        )

        self.assertEqual(404, response.status_code)

    @patch("oasis.web.investigate_failure", new_callable=AsyncMock)
    def test_failure_investigation_route_forwards_report_and_context_consent(
        self,
        investigate_failure: AsyncMock,
    ) -> None:
        investigate_failure.return_value = {
            "diagnosis": "The assertion did not match the page heading.",
            "fixPlan": ["Confirm the intended heading."],
            "question": "What text should appear?",
            "changes": [],
        }

        response = self.client.post(
            "/api/run/investigate",
            json={
                "framework_path": "C:\\RPGAutomation",
                "report_path": "oasis-reports\\run.json",
                "feature_path": "features\\tsc-portal.feature",
                "model_profile": "ollama-local",
                "include_framework_context": True,
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual("What text should appear?", response.json()["question"])
        investigate_failure.assert_awaited_once_with(
            framework_path="C:\\RPGAutomation",
            report_path="oasis-reports\\run.json",
            feature_path="features\\tsc-portal.feature",
            model_profile="ollama-local",
            include_framework_context=True,
            allow_cloud_sharing=False,
            user_context=None,
            model_router=ANY,
        )

    @patch("oasis.web.investigate_failure", new_callable=AsyncMock)
    def test_failure_investigation_without_hosted_consent_is_blocked(
        self,
        investigate_failure: AsyncMock,
    ) -> None:
        investigate_failure.side_effect = RuntimeError(
            "External models are disabled for source-bearing requests."
        )
        with patch(
            "oasis.web.model_router.profiles_for",
            return_value=[SimpleNamespace(name="cloud", model="openai/example")],
        ):
            response = self.client.post(
                "/api/run/investigate",
                json={
                    "framework_path": "C:\\RPGAutomation",
                    "report_path": "oasis-reports\\run.json",
                    "model_profile": "cloud",
                    "include_framework_context": False,
                },
            )

        self.assertEqual(502, response.status_code)
        self.assertIn("External models are disabled", response.json()["detail"])
        investigate_failure.assert_awaited_once()

    @patch("oasis.web.investigate_failure", new_callable=AsyncMock)
    def test_failure_investigation_forwards_explicit_hosted_consent(
        self,
        investigate_failure: AsyncMock,
    ) -> None:
        investigate_failure.return_value = {
            "diagnosis": "The run failed on the selected page.",
            "fixPlan": [],
            "question": None,
            "changes": [],
        }
        with patch(
            "oasis.web.model_router.profiles_for",
            return_value=[
                SimpleNamespace(
                    name="copilot-gpt-4.1",
                    model="github_copilot/gpt-4.1",
                )
            ],
        ):
            response = self.client.post(
                "/api/run/investigate",
                json={
                    "framework_path": "C:\\RPGAutomation",
                    "report_path": "oasis-reports\\run.json",
                    "model_profile": "copilot-gpt-4.1",
                    "include_framework_context": True,
                    "allow_cloud_sharing": True,
                },
            )

        self.assertEqual(200, response.status_code)
        investigate_failure.assert_awaited_once_with(
            framework_path="C:\\RPGAutomation",
            report_path="oasis-reports\\run.json",
            feature_path=None,
            model_profile="copilot-gpt-4.1",
            include_framework_context=True,
            allow_cloud_sharing=True,
            user_context=None,
            model_router=ANY,
        )

    def test_failure_repair_approval_requires_a_file_id(self) -> None:
        response = self.client.post(
            "/api/run/approve-fix",
            json={"proposal_id": "proposal-1"},
        )

        self.assertEqual(422, response.status_code)

    @patch("oasis.web.approve_repair")
    def test_approval_route_applies_only_the_named_file(self, approve_repair) -> None:
        approve_repair.return_value = {
            "applied": ["src/pages/TscPortalPage.ts"],
            "readyForRerun": True,
        }

        response = self.client.post(
            "/api/run/approve-fix",
            json={"proposal_id": "proposal-1", "file_id": "file-1"},
        )

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["readyForRerun"])
        approve_repair.assert_called_once_with("proposal-1", "file-1")

    @patch("oasis.web.reject_repair")
    def test_reject_route_discards_the_named_proposal(self, reject_repair) -> None:
        reject_repair.return_value = {"rejected": True}

        response = self.client.post(
            "/api/run/reject-fix",
            json={"proposal_id": "proposal-1"},
        )

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["rejected"])
        reject_repair.assert_called_once_with("proposal-1")


if __name__ == "__main__":
    unittest.main()
