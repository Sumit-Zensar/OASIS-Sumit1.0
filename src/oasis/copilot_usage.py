from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

GITHUB_API_VERSION = "2026-03-10"
GITHUB_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


def fetch_user_premium_request_usage(
    username: str,
    *,
    year: int | None = None,
    month: int | None = None,
) -> dict[str, Any]:
    if not GITHUB_USERNAME_PATTERN.fullmatch(username):
        raise ValueError("Provide a valid GitHub username.")
    if year is not None and not 2008 <= year <= 9999:
        raise ValueError("Year must be between 2008 and 9999.")
    if month is not None and not 1 <= month <= 12:
        raise ValueError("Month must be between 1 and 12.")

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError(
            "Set GH_TOKEN or GITHUB_TOKEN to a GitHub token with access to "
            "the user's billing usage report."
        )

    query: dict[str, int] = {}
    if year is not None:
        query["year"] = year
    if month is not None:
        query["month"] = month
    url = (
        "https://api.github.com/users/"
        f"{quote(username, safe='')}/settings/billing/premium_request/usage"
    )
    if query:
        url = f"{url}?{urlencode(query)}"

    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "OASIS-Copilot-Usage-Check",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.loads(response.read())
    except HTTPError as error:
        detail = error.read(2048).decode("utf-8", errors="replace")
        try:
            message = json.loads(detail).get("message", "GitHub returned an error.")
        except (json.JSONDecodeError, AttributeError):
            message = "GitHub returned an error."
        if error.code == 403:
            raise RuntimeError(
                "GitHub denied access to the billing usage report. Check token "
                "permissions and whether this account is eligible for the "
                "personal billing endpoint. This endpoint does not report "
                "remaining included Copilot credits."
            ) from error
        raise RuntimeError(f"GitHub API returned HTTP {error.code}: {message}") from error
    except URLError as error:
        raise RuntimeError(f"Could not reach the GitHub API: {error.reason}") from error
    except json.JSONDecodeError as error:
        raise RuntimeError("GitHub returned an invalid JSON usage report.") from error

    if not isinstance(payload, dict) or not isinstance(payload.get("usageItems"), list):
        raise RuntimeError("GitHub returned an unexpected billing usage report shape.")
    return payload
