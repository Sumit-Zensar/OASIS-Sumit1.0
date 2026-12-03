from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from litellm.llms.github_copilot.common_utils import GetAccessTokenError
from oasis.models import (
    ModelProfile,
    ModelRouter,
    authenticate_github_copilot,
    default_ollama_profile,
    json_schema_response_format,
    load_model_profiles,
    _poll_for_copilot_access_token,
)


class ModelRouterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.audit_directory = tempfile.TemporaryDirectory()
        self.audit_path = Path(self.audit_directory.name) / "audit.jsonl"
        self.audit_environment = patch.dict(os.environ, {
            "OASIS_MODEL_CONTEXT_AUDIT_LOG": str(self.audit_path),
        })
        self.audit_environment.start()
        self.addCleanup(self.audit_environment.stop)
        self.addCleanup(self.audit_directory.cleanup)

    def test_default_profile_uses_local_ollama(self) -> None:
        profile = default_ollama_profile()

        self.assertEqual("ollama-local", profile.name)
        self.assertEqual("ollama_chat/qwen:latest", profile.model)
        self.assertTrue(profile.is_default)
        self.assertIn("code_generation", profile.capabilities)
        self.assertEqual(4096, profile.context_window_tokens)

    def test_json_schema_response_format_uses_pydantic_schema(self) -> None:
        from pydantic import BaseModel

        class Output(BaseModel):
            answer: str

        response_format = json_schema_response_format("answer", Output)

        self.assertEqual("json_schema", response_format["type"])
        self.assertEqual("answer", response_format["json_schema"]["name"])
        self.assertIn("answer", response_format["json_schema"]["schema"]["properties"])

    def test_prompt_character_budget_reserves_completion_and_safety_tokens(self) -> None:
        router = ModelRouter([ModelProfile(
            name="local",
            model="ollama_chat/qwen:latest",
            capabilities=["code_generation"],
            context_window_tokens=4096,
        )])

        budget = router.prompt_character_budget(
            "code_generation",
            profile_name="local",
            max_tokens=1000,
        )

        self.assertEqual((4096 - 1000 - 384) * 3, budget)

    async def test_complete_forwards_requested_json_response_format(self) -> None:
        router = ModelRouter([default_ollama_profile()])
        response_format = {"type": "json_object"}
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok":true}'))],
        )
        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.return_value = response
            result = await router.complete(
                "code_generation",
                system_prompt="Return a JSON object.",
                user_prompt="{}",
                response_format=response_format,
            )

        self.assertEqual('{"ok":true}', result.content)
        self.assertEqual(response_format, completion.await_args.kwargs["response_format"])

    async def test_complete_blocks_prompt_over_configured_context_budget(self) -> None:
        router = ModelRouter([ModelProfile(
            name="small-local",
            model="ollama_chat/qwen:latest",
            capabilities=["code_generation"],
            context_window_tokens=1024,
            max_tokens=100,
        )])
        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            with self.assertRaisesRegex(RuntimeError, "exceeds the configured context budget"):
                await router.complete(
                    "code_generation",
                    system_prompt="",
                    user_prompt="x" * 2000,
                )

        completion.assert_not_awaited()

    def test_explicit_copilot_default_is_not_shadowed_by_implicit_ollama(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_path = Path(temporary_directory) / "models.json"
            config_path.write_text(
                json.dumps([{
                    "name": "copilot-gpt-4.1",
                    "model": "github_copilot/gpt-4.1",
                    "capabilities": [
                        "story_analysis",
                        "test_design",
                        "code_generation",
                        "code_update",
                    ],
                    "priority": 100,
                    "default": True,
                }]),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {
                "OASIS_MODEL_CONFIG": str(config_path),
                "OASIS_DISABLE_DEFAULT_OLLAMA": "0",
            }):
                profiles = load_model_profiles()

        self.assertEqual(["copilot-gpt-4.1"], [profile.name for profile in profiles])
        self.assertEqual("github_copilot/gpt-4.1", profiles[0].model)
        self.assertTrue(profiles[0].is_default)

    @patch("litellm.llms.github_copilot.authenticator.Authenticator")
    def test_copilot_login_stores_auth_without_returning_the_token(
        self,
        authenticator: unittest.mock.MagicMock,
    ) -> None:
        authenticator.return_value.get_access_token.return_value = "private-token"

        result = authenticate_github_copilot()

        self.assertIsNone(result)
        authenticator.return_value.get_access_token.assert_called_once_with()

    def test_copilot_poll_reuses_device_code_after_short_poll_timeout(self) -> None:
        poll = Mock(side_effect=[
            GetAccessTokenError(
                status_code=400,
                message="Timed out waiting for user to authorize the device",
            ),
            "private-token",
        ])

        token = _poll_for_copilot_access_token(poll, "device-code")

        self.assertEqual("private-token", token)
        self.assertEqual(
            [call("device-code"), call("device-code")],
            poll.call_args_list,
        )

    async def test_external_source_bearing_generation_is_allowed_with_opt_in(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
                capabilities=["code_generation"],
                priority=0,
                is_default=True,
            ),
            ModelProfile(
                name="cloud-coder",
                model="openai/example-model",
                capabilities=["code_generation"],
                priority=20,
            ),
        ])
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="proposal"))]
        )
        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.return_value = response
            result = await router.complete(
                "code_generation",
                system_prompt="system",
                user_prompt="story",
                profile_name="cloud-coder",
                allow_cloud_sharing=True,
            )

        self.assertEqual("cloud-coder", result.profile)
        completion.assert_awaited_once()
        audit = json.loads(self.audit_path.read_text(encoding="utf-8"))
        self.assertEqual("sent_to_external_model_with_redaction", audit["decision"])
        self.assertTrue(audit["sourceBearingContextIncluded"])

    async def test_external_code_updates_are_allowed_with_cloud_opt_in(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="cloud-coder",
                model="openai/example-model",
                capabilities=["code_update"],
                is_default=True,
            ),
        ])
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="updated source"))]
        )

        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.return_value = response
            result = await router.complete(
                "code_update",
                system_prompt="system",
                user_prompt="source update",
                allow_cloud_sharing=True,
            )

        self.assertEqual("updated source", result.content)
        completion.assert_awaited_once()
        audit = json.loads(self.audit_path.read_text(encoding="utf-8"))
        self.assertEqual("sent_to_external_model_with_redaction", audit["decision"])
        self.assertTrue(audit["sourceBearingContextIncluded"])

    async def test_external_code_updates_require_cloud_opt_in(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="cloud-coder",
                model="openai/example-model",
                capabilities=["code_update"],
                is_default=True,
            ),
        ])

        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            with self.assertRaisesRegex(RuntimeError, "External model requests are disabled"):
                await router.complete(
                    "code_update",
                    system_prompt="system",
                    user_prompt="source update",
                )

        completion.assert_not_awaited()
        audit = json.loads(self.audit_path.read_text(encoding="utf-8"))
        self.assertEqual("blocked_external_source_bearing", audit["decision"])

    async def test_external_model_request_without_opt_in_is_audited_and_blocked(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="cloud-analyst",
                model="openai/example-model",
                capabilities=["story_analysis"],
                is_default=True,
            ),
        ])

        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            with self.assertRaisesRegex(
                RuntimeError,
                "External model requests are disabled",
            ):
                await router.complete(
                    "story_analysis",
                    system_prompt="system",
                    user_prompt="sensitive story",
                )

        completion.assert_not_awaited()
        audit = json.loads(self.audit_path.read_text(encoding="utf-8"))
        self.assertEqual("blocked_external_without_sharing_opt_in", audit["decision"])

    async def test_local_ollama_request_does_not_require_cloud_consent(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="ollama-local",
                model="ollama_chat/qwen:latest",
                capabilities=["code_generation"],
                is_default=True,
            ),
        ])
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="proposal"))]
        )

        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.return_value = response
            result = await router.complete(
                "code_generation",
                system_prompt="system",
                user_prompt="story",
            )

        self.assertEqual("ollama-local", result.profile)
        completion.assert_awaited_once()

    async def test_sensitive_prompt_values_are_redacted_before_provider_request(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="ollama-local",
                model="ollama_chat/qwen:latest",
                capabilities=["code_generation"],
                is_default=True,
            ),
        ])
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="proposal"))]
        )

        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.return_value = response
            result = await router.complete(
                "code_generation",
                system_prompt="Use the supplied framework.",
                user_prompt=(
                    'config: {"client_secret":"super-secret", '
                    '"email":"person@example.com"}'
                ),
                allow_cloud_sharing=True,
            )

        sent_prompt = completion.await_args.kwargs["messages"][1]["content"]
        self.assertNotIn("super-secret", sent_prompt)
        self.assertNotIn("person@example.com", sent_prompt)
        self.assertIn("[REDACTED]", sent_prompt)
        self.assertIn("[REDACTED EMAIL]", sent_prompt)
        self.assertEqual(["credential", "email_address"], result.redacted_categories)
        audit = json.loads(self.audit_path.read_text(encoding="utf-8"))
        self.assertEqual("sent_to_local_model", audit["decision"])
        self.assertEqual(
            {"credential": 1, "email_address": 1},
            audit["redactedSensitiveValueCounts"],
        )
        self.assertNotIn("super-secret", self.audit_path.read_text(encoding="utf-8"))
        self.assertNotIn("person@example.com", self.audit_path.read_text(encoding="utf-8"))

    async def test_selected_model_failure_is_visible_without_cross_provider_fallback(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="ollama-local",
                model="ollama_chat/qwen2.5-coder:7b",
                capabilities=["story_analysis"],
                is_default=True,
            ),
            ModelProfile(
                name="cloud-coder",
                model="openai/example-model",
                capabilities=["story_analysis"],
            ),
        ])

        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.side_effect = RuntimeError("provider unavailable")
            with self.assertRaisesRegex(
                RuntimeError,
                "cloud-coder.*RuntimeError",
            ):
                await router.complete(
                    "story_analysis",
                    system_prompt="system",
                    user_prompt="story",
                    profile_name="cloud-coder",
                    allow_cloud_sharing=True,
                )
        completion.assert_awaited_once()

    async def test_copilot_quota_error_is_actionable_without_provider_fallback(self) -> None:
        router = ModelRouter([
            ModelProfile(
                name="ollama-local",
                model="ollama_chat/qwen:latest",
                capabilities=["story_analysis"],
            ),
            ModelProfile(
                name="copilot-gpt-4.1",
                model="github_copilot/gpt-4.1",
                capabilities=["story_analysis"],
                is_default=True,
            ),
        ])

        provider_error = RuntimeError("private provider response")
        provider_error.status_code = 402
        with patch("oasis.models.acompletion", new_callable=AsyncMock) as completion:
            completion.side_effect = provider_error
            with self.assertRaisesRegex(
                RuntimeError,
                "HTTP 402: provider monthly quota exceeded",
            ):
                await router.complete(
                    "story_analysis",
                    system_prompt="system",
                    user_prompt="non-sensitive diagnostic",
                    profile_name="copilot-gpt-4.1",
                    allow_cloud_sharing=True,
                )

        completion.assert_awaited_once()

    async def test_missing_capability_profile_returns_template_mode_signal(self) -> None:
        router = ModelRouter([])

        result = await router.complete(
            "code_generation",
            system_prompt="system",
            user_prompt="story",
        )

        self.assertIsNone(result)

    async def test_unavailable_selected_profile_is_rejected(self) -> None:
        router = ModelRouter([])

        with self.assertRaisesRegex(ValueError, "not configured"):
            await router.complete(
                "code_generation",
                system_prompt="system",
                user_prompt="story",
                profile_name="missing",
            )


if __name__ == "__main__":
    unittest.main()
