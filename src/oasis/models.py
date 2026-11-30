from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from litellm import acompletion
from pydantic import BaseModel, ConfigDict, Field

from oasis.security import redact_sensitive_text_with_report
from oasis.model_context_audit import record_model_context_audit
from oasis.stories import project_root

logger = logging.getLogger(__name__)
logging.getLogger("LiteLLM").setLevel(logging.WARNING)

CAPABILITIES = ("story_analysis", "test_design", "code_generation", "code_update")
COPILOT_POLL_WINDOWS = 10
MODEL_REQUEST_TIMEOUT_SECONDS = 300
PROMPT_TOKEN_ESTIMATE_CHARS = 3
CONTEXT_WINDOW_SAFETY_TOKENS = 384


def default_ollama_profile() -> "ModelProfile":
    configured_model = os.environ.get("OASIS_OLLAMA_MODEL", "qwen:latest")
    model = configured_model if "/" in configured_model else f"ollama_chat/{configured_model}"
    return ModelProfile(
        name="ollama-local",
        model=model,
        capabilities=list(CAPABILITIES),
        priority=0,
        is_default=True,
        context_window_tokens=4096,
    )


class ModelProfile(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    name: str = Field(min_length=1)
    model: str = Field(min_length=1)
    capabilities: list[str] = Field(min_length=1)
    priority: int = 0
    is_default: bool = Field(default=False, alias="default")
    temperature: float = Field(default=0.1, ge=0, le=2)
    max_tokens: int = Field(default=3000, ge=1, le=32000)
    context_window_tokens: int | None = Field(default=None, ge=512, le=1_000_000)


class ModelCompletion(BaseModel):
    content: str
    profile: str
    model: str
    redacted_categories: list[str] = Field(default_factory=list)
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


def json_schema_response_format(
    name: str,
    response_model: type[BaseModel],
) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "schema": response_model.model_json_schema(),
            "strict": False,
        },
    }


def _poll_for_copilot_access_token(
    poll: Callable[[str], str],
    device_code: str,
) -> str:
    from litellm.llms.github_copilot.common_utils import GetAccessTokenError

    timeout_error: GetAccessTokenError | None = None
    for _ in range(COPILOT_POLL_WINDOWS):
        try:
            return poll(device_code)
        except GetAccessTokenError as error:
            if str(error) != "Timed out waiting for user to authorize the device":
                raise
            timeout_error = error

    if timeout_error is None:
        raise RuntimeError("Copilot authorization polling stopped unexpectedly.")
    raise timeout_error


def _provider_failure_detail(error: Exception) -> str:
    status_code = getattr(error, "status_code", None)
    if status_code == 402:
        return "HTTP 402: provider monthly quota exceeded; check your Copilot plan or quota reset."
    if status_code == 401:
        return "HTTP 401: provider rejected authentication; sign in to Copilot again."
    if status_code == 403:
        return "HTTP 403: provider denied access; check model availability and organization policy."
    if status_code == 429:
        return "HTTP 429: provider rate limit reached; retry later."
    if isinstance(status_code, int):
        return f"HTTP {status_code}."
    return f"{type(error).__name__}."


def load_model_profiles() -> list[ModelProfile]:
    configured_path = os.environ.get("OASIS_MODEL_CONFIG")
    config_path = (
        Path(configured_path).expanduser().resolve()
        if configured_path
        else project_root() / "config" / "models.json"
    )
    profiles: list[ModelProfile] = []
    if config_path.exists():
        with config_path.open(encoding="utf-8") as file:
            configured: Any = json.load(file)
        if not isinstance(configured, list):
            raise ValueError(f"Model configuration must be a JSON list: {config_path}")
        profiles = [ModelProfile.model_validate(profile) for profile in configured]
        names = [profile.name for profile in profiles]
        if len(names) != len(set(names)):
            raise ValueError(f"Model profile names must be unique: {config_path}")

    if os.environ.get("OASIS_DISABLE_DEFAULT_OLLAMA") != "1":
        has_default = any(profile.is_default for profile in profiles)
        ollama_index = next(
            (index for index, profile in enumerate(profiles) if profile.model.startswith("ollama")),
            None,
        )
        if ollama_index is None and not has_default:
            profiles.append(default_ollama_profile())
        elif ollama_index is not None and not has_default:
            profiles[ollama_index] = profiles[ollama_index].model_copy(
                update={"is_default": True}
            )
    names = [profile.name for profile in profiles]
    if len(names) != len(set(names)):
        raise ValueError(f"Model profile names must be unique: {config_path}")
    return profiles


def authenticate_github_copilot() -> None:
    from litellm.llms.github_copilot.authenticator import Authenticator
    from litellm.llms.github_copilot.common_utils import (
        GetAccessTokenError,
        GetDeviceCodeError,
    )

    try:
        authenticator = Authenticator()
        original_poll = authenticator._poll_for_access_token
        authenticator._poll_for_access_token = (
            lambda device_code: _poll_for_copilot_access_token(
                original_poll,
                device_code,
            )
        )
        authenticator.get_access_token()
    except (GetAccessTokenError, GetDeviceCodeError) as error:
        raise RuntimeError(f"GitHub Copilot sign-in failed: {error}") from error


class ModelRouter:
    def __init__(self, profiles: list[ModelProfile] | None = None) -> None:
        self.profiles = profiles if profiles is not None else load_model_profiles()

    def profiles_for(self, capability: str) -> list[ModelProfile]:
        return sorted(
            (profile for profile in self.profiles if capability in profile.capabilities),
            key=lambda profile: (profile.is_default, profile.priority),
            reverse=True,
        )

    def prompt_character_budget(
        self,
        capability: str,
        *,
        profile_name: str | None,
        max_tokens: int,
    ) -> int:
        candidates = self.profiles_for(capability)
        if profile_name:
            profile = next(
                (item for item in self.profiles if item.name == profile_name),
                None,
            )
            if profile is None or capability not in profile.capabilities:
                raise ValueError(
                    f"Model profile '{profile_name}' does not support '{capability}'."
                )
        elif candidates:
            profile = candidates[0]
        else:
            return 12_000
        if profile.context_window_tokens is None:
            return 12_000
        available_tokens = (
            profile.context_window_tokens
            - max_tokens
            - CONTEXT_WINDOW_SAFETY_TOKENS
        )
        return max(0, available_tokens * PROMPT_TOKEN_ESTIMATE_CHARS)

    def summary(self) -> dict[str, Any]:
        return {
            "configured": bool(self.profiles),
            "profiles": [
                {
                    "name": profile.name,
                    "model": profile.model,
                    "capabilities": profile.capabilities,
                    "priority": profile.priority,
                    "default": profile.is_default,
                }
                for profile in self.profiles
            ],
            "routes": {
                capability: [
                    {"profile": profile.name, "model": profile.model}
                    for profile in self.profiles_for(capability)
                ]
                for capability in CAPABILITIES
            },
        }

    async def complete(
        self,
        capability: str,
        *,
        system_prompt: str,
        user_prompt: str,
        profile_name: str | None = None,
        allow_cloud_sharing: bool = False,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ModelCompletion | None:
        candidates = self.profiles_for(capability)
        if profile_name:
            selected = next(
                (profile for profile in self.profiles if profile.name == profile_name),
                None,
            )
            if selected is None:
                raise ValueError(f"Model profile '{profile_name}' is not configured.")
            if capability not in selected.capabilities:
                raise ValueError(
                    f"Model profile '{profile_name}' does not support '{capability}'."
                )
            candidates = [selected, *(profile for profile in candidates if profile != selected)]
        if not candidates:
            return None

        profile = candidates[0]
        completion_token_limit = max_tokens if max_tokens is not None else profile.max_tokens
        if completion_token_limit < 1:
            raise ValueError("The model completion token limit must be positive.")
        local_model = profile.model.casefold().startswith("ollama")
        original_system_prompt = system_prompt
        original_user_prompt = user_prompt
        system_prompt, system_redactions = redact_sensitive_text_with_report(
            original_system_prompt
        )
        user_prompt, user_redactions = redact_sensitive_text_with_report(
            original_user_prompt
        )
        source_bearing = capability in {"code_generation", "code_update"}
        external_source_blocked = not local_model and (
            capability == "code_update"
            or (source_bearing and not allow_cloud_sharing)
        )
        context_overflow = bool(
            profile.context_window_tokens
            and math.ceil(
                (len(system_prompt) + len(user_prompt)) / PROMPT_TOKEN_ESTIMATE_CHARS
            )
            + completion_token_limit
            + CONTEXT_WINDOW_SAFETY_TOKENS
            > profile.context_window_tokens
        )
        decision = (
            "blocked_context_budget"
            if context_overflow
            else "sent_to_local_model"
            if local_model
            else "blocked_external_source_bearing"
            if external_source_blocked
            else "sent_to_external_model_with_redaction"
            if allow_cloud_sharing
            else "blocked_external_without_sharing_opt_in"
        )
        record_model_context_audit(
            profile=profile.name,
            model=profile.model,
            capability=capability,
            local_model=local_model,
            source_bearing=source_bearing,
            sharing_requested=allow_cloud_sharing,
            decision=decision,
            payloads={
                "system": (
                    original_system_prompt,
                    system_prompt,
                    system_redactions,
                ),
                "user": (
                    original_user_prompt,
                    user_prompt,
                    user_redactions,
                ),
            },
        )
        if not local_model and capability == "code_update":
            raise RuntimeError(
                "External models are disabled for code update requests. "
                "Select a local Ollama model."
            )
        if not local_model and not allow_cloud_sharing:
            raise RuntimeError(
                "External model requests are disabled. Select a local Ollama model."
            )
        if context_overflow:
            estimated_tokens = math.ceil(
                (len(system_prompt) + len(user_prompt)) / PROMPT_TOKEN_ESTIMATE_CHARS
            )
            logger.warning(
                "Blocked model request exceeding configured context window "
                "(estimated_input_tokens=%s, completion_tokens=%s, context_window_tokens=%s).",
                estimated_tokens,
                completion_token_limit,
                profile.context_window_tokens,
            )
            raise RuntimeError(
                f"Model prompt exceeds the configured context budget for profile "
                f"'{profile.name}' (approximately {estimated_tokens} input tokens plus "
                f"{completion_token_limit} output tokens; context window "
                f"{profile.context_window_tokens}). Reduce retrieved evidence or use a "
                "model with a larger context window."
            )
        redacted_categories = sorted(set(system_redactions) | set(user_redactions))
        if redacted_categories:
            logger.warning(
                "Redacted sensitive prompt content before model request (categories: %s).",
                ", ".join(redacted_categories),
            )
        try:
            response_options = (
                {"response_format": response_format}
                if response_format is not None
                else {}
            )
            response = await acompletion(
                model=profile.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=profile.temperature,
                max_tokens=completion_token_limit,
                timeout=MODEL_REQUEST_TIMEOUT_SECONDS,
                **response_options,
            )
            content = response.choices[0].message.content
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Model returned an empty or non-text response.")
            choice = response.choices[0]
            usage = getattr(response, "usage", None)
            completion = ModelCompletion(
                content=content,
                profile=profile.name,
                model=profile.model,
                redacted_categories=redacted_categories,
                finish_reason=getattr(choice, "finish_reason", None),
                input_tokens=getattr(usage, "prompt_tokens", None),
                output_tokens=getattr(usage, "completion_tokens", None),
            )
            logger.info(
                "Model completion profile=%s capability=%s finish_reason=%s "
                "input_tokens=%s output_tokens=%s max_output_tokens=%s",
                profile.name,
                capability,
                completion.finish_reason or "unreported",
                completion.input_tokens if completion.input_tokens is not None else "unreported",
                completion.output_tokens if completion.output_tokens is not None else "unreported",
                completion_token_limit,
            )
            return completion
        except Exception as error:
            detail = _provider_failure_detail(error)
            logger.warning(
                "Model profile %s failed: %s",
                profile.name,
                detail,
            )
            raise RuntimeError(
                f"Model profile '{profile.name}' failed: {detail}"
            ) from error


@lru_cache(maxsize=1)
def get_model_router() -> ModelRouter:
    return ModelRouter()
