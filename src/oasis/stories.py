from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def project_root() -> Path:
    configured = os.environ.get("OASIS_PROJECT_ROOT")
    if configured:
        return Path(configured).resolve()
    return Path(__file__).resolve().parents[2]


def load_stories() -> list[dict[str, Any]]:
    source = project_root() / "data" / "one-rpg-user-stories.json"
    with source.open(encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, list):
        raise ValueError(f"Expected a list of stories in {source}")
    for story in data:
        if not isinstance(story, dict) or not all(
            isinstance(story.get(key), str) for key in ("id", "title", "description", "status")
        ) or not isinstance(story.get("acceptanceCriteria"), list):
            raise ValueError(f"Invalid user story data in {source}")
    return data


def get_story(story_id: str) -> dict[str, Any]:
    for story in load_stories():
        if story["id"] == story_id:
            return story
    raise ValueError(f"No mocked Jira story found with ID {story_id}.")
