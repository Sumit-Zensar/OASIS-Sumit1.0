from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from oasis.web import (
    GenerationProposalRequest,
    _build_generation_proposal_with_repairs,
    _run_generation_job,
    generation_jobs,
)


class GenerationRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_partial_existing_source_error_is_retried_with_feedback(self) -> None:
        request = GenerationProposalRequest(
            story_id="ZS0001",
            framework_path="C:\\framework",
            include_framework_context=True,
        )
        error = (
            "Existing source src/pages/OneRpgPage.ts was not retrieved in full; "
            "refusing to update it."
        )
        result = {"artifacts": [{"path": "features/example.feature"}]}
        with (
            patch(
                "oasis.web._build_generation_proposal",
                new_callable=AsyncMock,
                side_effect=[ValueError(error), result],
            ) as build_proposal,
            patch("oasis.web.record_repair_attempt", return_value=1) as record_repair,
        ):
            actual = await _build_generation_proposal_with_repairs(
                request,
                feedback_case_id="generation-case",
            )

        self.assertEqual(result, actual)
        self.assertEqual(2, build_proposal.await_count)
        record_repair.assert_called_once_with(case_id="generation-case")
        self.assertEqual(error, build_proposal.await_args_list[1].args[0].repair_feedback)

    async def test_validation_feedback_is_retried_twice_then_returns_success(self) -> None:
        request = GenerationProposalRequest(
            story_id="ZS0001",
            framework_path="C:\\framework",
            include_framework_context=True,
        )
        result = {"artifacts": [{"path": "features/example.feature"}]}
        with (
            patch(
                "oasis.web._build_generation_proposal",
                new_callable=AsyncMock,
                side_effect=[
                    ValueError("Gherkin syntax validation failed."),
                    ValueError("Generated TypeScript has a syntax error."),
                    result,
                ],
            ) as build_proposal,
            patch(
                "oasis.web.record_repair_attempt",
                side_effect=[1, 2],
            ) as record_repair,
        ):
            actual = await _build_generation_proposal_with_repairs(
                request,
                feedback_case_id="generation-case",
            )

        self.assertEqual(result, actual)
        self.assertEqual(3, build_proposal.await_count)
        self.assertEqual(2, record_repair.call_count)
        self.assertEqual(
            [
                None,
                "Gherkin syntax validation failed.",
                "Generated TypeScript has a syntax error.",
            ],
            [
                item.args[0].repair_feedback
                for item in build_proposal.await_args_list
            ],
        )

    async def test_selector_placeholder_mcp_error_is_retried_with_feedback(self) -> None:
        request = GenerationProposalRequest(
            story_id="RPG-101",
            framework_path="C:\\framework",
            include_framework_context=True,
        )
        error = (
            "Error executing tool propose_test_artifacts: Generated TypeScript "
            "contains an unresolved selector placeholder in "
            "src/steps/eforms.steps.ts; no artifacts were staged."
        )
        result = {"artifacts": [{"path": "features/eforms.feature"}]}
        with (
            patch(
                "oasis.web._build_generation_proposal",
                new_callable=AsyncMock,
                side_effect=[RuntimeError(error), result],
            ) as build_proposal,
            patch("oasis.web.record_repair_attempt", return_value=1) as record_repair,
        ):
            actual = await _build_generation_proposal_with_repairs(
                request,
                feedback_case_id="generation-case",
            )

        self.assertEqual(result, actual)
        self.assertEqual(2, build_proposal.await_count)
        record_repair.assert_called_once_with(case_id="generation-case")
        self.assertEqual(
            error,
            build_proposal.await_args_list[1].args[0].repair_feedback.split(
                "\nDo not repeat",
                maxsplit=1,
            )[0],
        )
        self.assertIn(
            "return a concise question and an empty artifacts array",
            build_proposal.await_args_list[1].args[0].repair_feedback,
        )

    async def test_non_validation_errors_are_not_retried(self) -> None:
        request = GenerationProposalRequest(
            story_id="ZS0001",
            framework_path="C:\\framework",
            include_framework_context=True,
        )
        with (
            patch(
                "oasis.web._build_generation_proposal",
                new_callable=AsyncMock,
                side_effect=RuntimeError("Local model service is unavailable."),
            ) as build_proposal,
            patch("oasis.web.record_repair_attempt") as record_repair,
        ):
            with self.assertRaisesRegex(RuntimeError, "Local model service"):
                await _build_generation_proposal_with_repairs(
                    request,
                    feedback_case_id="generation-case",
                )

        build_proposal.assert_awaited_once()
        record_repair.assert_not_called()

    async def test_clarification_result_is_not_reported_as_ready_for_review(self) -> None:
        job_id = "clarification-result"
        generation_jobs[job_id] = {
            "progress": {"percentage": 0, "stage": "queued", "message": "Queued."},
            "events": [],
        }
        request = GenerationProposalRequest(
            story_id="ZS0001",
            framework_path="C:\\framework",
            include_framework_context=True,
        )
        try:
            with patch(
                "oasis.web._build_generation_proposal_with_repairs",
                new_callable=AsyncMock,
                return_value={
                    "question": "Does the OneRPG site have a title?",
                    "artifacts": [],
                },
            ):
                await _run_generation_job(job_id, request, "feedback-case")

            self.assertEqual("completed", generation_jobs[job_id]["status"])
            self.assertEqual(
                "Generation paused for clarification. No framework file was changed.",
                generation_jobs[job_id]["progress"]["message"],
            )
        finally:
            generation_jobs.pop(job_id, None)
