from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from oasis.copilot_validation import (
    VALIDATION_SYSTEM_PROMPT,
    VALIDATION_USER_PROMPT,
    validate_github_copilot,
)
from oasis.models import ModelCompletion, ModelProfile, ModelRouter


class CopilotValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = ModelProfile(
            name="copilot-gpt-4.1",
            model="github_copilot/gpt-4.1",
            capabilities=["story_analysis"],
            is_default=True,
        )
        self.router = ModelRouter([self.profile])

    @patch("oasis.copilot_validation.authenticate_github_copilot")
    def test_validation_authenticates_and_sends_only_fixed_prompt(
        self,
        authenticate,
    ) -> None:
        completion = ModelCompletion(
            content="OASIS Copilot validation passed.",
            profile=self.profile.name,
            model=self.profile.model,
            finish_reason="stop",
            input_tokens=24,
            output_tokens=8,
        )
        with patch.object(
            self.router,
            "complete",
            new_callable=AsyncMock,
            return_value=completion,
        ) as complete:
            result = validate_github_copilot(self.router)

        authenticate.assert_called_once_with()
        complete.assert_awaited_once_with(
            "story_analysis",
            system_prompt=VALIDATION_SYSTEM_PROMPT,
            user_prompt=VALIDATION_USER_PROMPT,
            profile_name=self.profile.name,
            allow_cloud_sharing=True,
        )
        self.assertEqual({
            "status": "ok",
            "profile": self.profile.name,
            "model": self.profile.model,
            "finishReason": "stop",
            "inputTokens": 24,
            "outputTokens": 8,
        }, result)
        self.assertNotIn("content", result)

    @patch("oasis.copilot_validation.authenticate_github_copilot")
    def test_missing_copilot_profile_fails_before_authentication(
        self,
        authenticate,
    ) -> None:
        router = ModelRouter([
            ModelProfile(
                name="ollama-local",
                model="ollama_chat/qwen:latest",
                capabilities=["story_analysis"],
            ),
        ])

        with self.assertRaisesRegex(RuntimeError, "No GitHub Copilot profile"):
            validate_github_copilot(router)

        authenticate.assert_not_called()

    @patch("oasis.copilot_validation.authenticate_github_copilot")
    def test_quota_errors_are_reported_without_provider_fallback(
        self,
        authenticate,
    ) -> None:
        error = RuntimeError("HTTP 402: provider monthly quota exceeded.")
        with patch.object(
            self.router,
            "complete",
            new_callable=AsyncMock,
            side_effect=error,
        ) as complete:
            with self.assertRaisesRegex(RuntimeError, "monthly quota exceeded"):
                validate_github_copilot(self.router)

        authenticate.assert_called_once_with()
        complete.assert_awaited_once()
