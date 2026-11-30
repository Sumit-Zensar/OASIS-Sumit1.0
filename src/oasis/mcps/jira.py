from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from oasis.stories import get_story, load_stories

mcp = FastMCP("oasis-jira-mcp")


@mcp.tool()
def list_user_stories(status: str | None = None) -> str:
    """Read mocked One RPG user stories from the local Jira fixture."""
    stories = load_stories()
    if status:
        stories = [story for story in stories if story["status"] == status]
    return json.dumps(stories, ensure_ascii=False)


@mcp.tool()
def get_user_story(story_id: str) -> str:
    """Fetch one mocked One RPG user story by its Jira key."""
    return json.dumps(get_story(story_id.strip().upper()), ensure_ascii=False)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
