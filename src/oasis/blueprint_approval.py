from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from oasis.stories import project_root


def _secret_key() -> bytes:
    configured = os.environ.get("OASIS_BLUEPRINT_APPROVAL_SECRET")
    if configured:
        key = configured.encode("utf-8")
        if len(key) < 32:
            raise RuntimeError("OASIS_BLUEPRINT_APPROVAL_SECRET must be at least 32 bytes.")
        return key

    secret_path = project_root() / "data" / "feedback" / "blueprint-approval.key"
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with secret_path.open("xb") as secret_file:
            secret_file.write(secrets.token_bytes(32))
    except FileExistsError:
        pass
    key = b""
    for _ in range(100):
        key = secret_path.read_bytes()
        if len(key) == 32:
            break
        time.sleep(0.01)
    if len(key) != 32:
        raise RuntimeError("The stored blueprint approval secret is invalid.")
    return key


def _approval_payload(
    story_id: str,
    framework_path: str,
    blueprint: dict[str, Any],
) -> bytes:
    payload = {
        "story_id": story_id.strip().upper(),
        "framework_path": str(Path(framework_path).expanduser().resolve()),
        "blueprint": blueprint,
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sign_blueprint_approval(
    story_id: str,
    framework_path: str,
    blueprint: dict[str, Any],
) -> str:
    return hmac.new(
        _secret_key(),
        _approval_payload(story_id, framework_path, blueprint),
        hashlib.sha256,
    ).hexdigest()


def verify_blueprint_approval(
    token: str,
    story_id: str,
    framework_path: str,
    blueprint: dict[str, Any],
) -> bool:
    if len(token) != 64 or any(character not in "0123456789abcdef" for character in token):
        return False
    expected = sign_blueprint_approval(story_id, framework_path, blueprint)
    return hmac.compare_digest(token, expected)
