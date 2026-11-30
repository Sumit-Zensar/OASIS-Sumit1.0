from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from oasis.stories import project_root

_lock = threading.Lock()


def _audit_path() -> Path:
    configured = os.environ.get("OASIS_MODEL_CONTEXT_AUDIT_LOG")
    if configured:
        return Path(configured).expanduser().resolve()
    return project_root() / "data" / "logs" / "model-context-audit.jsonl"


def record_model_context_audit(
    *,
    profile: str,
    model: str,
    capability: str,
    local_model: bool,
    source_bearing: bool,
    sharing_requested: bool,
    decision: str,
    payloads: dict[str, tuple[str, str, dict[str, int]]],
) -> str:
    request_id = uuid4().hex
    fields: dict[str, Any] = {}
    totals: dict[str, int] = {}
    for name, (original, redacted, category_counts) in payloads.items():
        fields[name] = {
            "charactersBeforeRedaction": len(original),
            "charactersAfterRedaction": len(redacted),
            "redactedSensitiveValueCounts": category_counts,
        }
        for category, count in category_counts.items():
            totals[category] = totals.get(category, 0) + count

    event = {
        "schemaVersion": 1,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "requestId": request_id,
        "profile": profile,
        "model": model,
        "capability": capability,
        "sourceBearingContextIncluded": source_bearing,
        "route": "local" if local_model else "external",
        "decision": decision,
        "sharingRequested": sharing_requested,
        "payloadFields": fields,
        "redactedSensitiveValueCounts": totals,
        "detectedValuesSent": 0,
        "rawValuesLogged": False,
        "evaluation": (
            "Pattern-based detection only; absence of matches does not prove a payload "
            "contains no sensitive information."
        ),
    }
    path = _audit_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock, path.open("a", encoding="utf-8", newline="\n") as audit_file:
            audit_file.write(json.dumps(event, ensure_ascii=True, separators=(",", ":")))
            audit_file.write("\n")
            audit_file.flush()
    except OSError as error:
        raise RuntimeError(
            "Model-context audit could not be written; the model request was aborted."
        ) from error
    return request_id
