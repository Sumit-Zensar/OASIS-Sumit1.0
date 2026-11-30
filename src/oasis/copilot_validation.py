from __future__ import annotations

import asyncio
from typing import Any

from oasis.models import (
    ModelRouter,
    authenticate_github_copilot,
    get_model_router,
)

VALIDATION_SYSTEM_PROMPT = "Reply with the exact text: OASIS Copilot validation passed."
VALIDATION_USER_PROMPT = "Return the requested fixed validation phrase."


def validate_github_copilot(
    model_router: ModelRouter | None = None,
) -> dict[str, Any]:
    router = model_router or get_model_router()
    copilot_profiles = [
        profile
        for profile in router.profiles_for("story_analysis")
        if profile.model.casefold().startswith("github_copilot/")
    ]
    if not copilot_profiles:
        raise RuntimeError(
            "No GitHub Copilot profile is configured for story_analysis."
        )

    profile = copilot_profiles[0]
    authenticate_github_copilot()
    completion = asyncio.run(
        router.complete(
            "story_analysis",
            system_prompt=VALIDATION_SYSTEM_PROMPT,
            user_prompt=VALIDATION_USER_PROMPT,
            profile_name=profile.name,
            allow_cloud_sharing=True,
        )
    )
    if completion is None or not completion.content.strip():
        raise RuntimeError("GitHub Copilot returned no validation response.")

    return {
        "status": "ok",
        "profile": completion.profile,
        "model": completion.model,
        "finishReason": completion.finish_reason,
        "inputTokens": completion.input_tokens,
        "outputTokens": completion.output_tokens,
    }
