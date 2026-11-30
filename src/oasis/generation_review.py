from __future__ import annotations

import difflib
import hashlib
import os
import re
import stat
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from oasis.framework import (
    END_MARKER,
    START_MARKER,
    resolve_framework_directory,
    resolve_framework_file,
)

PROPOSAL_TTL_SECONDS = 3600
MAX_ARTIFACT_BYTES = 256 * 1024
ALLOWED_SUFFIXES = {".feature", ".ts", ".js", ".mjs", ".cjs", ".py"}
BLOCKED_PARTS = {".auth", ".git", "node_modules", "oasis-reports", "reports"}
SOURCE_ROOTS = {"features", "src/pages", "src/steps", "src/support"}
SENSITIVE_VALUE = re.compile(
    r"""(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|cookie)\b\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)"""
)
BEARER_VALUE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")


@dataclass
class PendingArtifact:
    file_id: str
    path: str
    purpose: str
    operation: str
    original_hash: str | None
    original_content: str | None
    content: str
    diff: str
    status: str = "pending"


@dataclass
class PendingGeneration:
    root: Path
    artifacts: dict[str, PendingArtifact]
    created_at: float


_pending: dict[str, PendingGeneration] = {}
_lock = threading.Lock()


def _normalize_path(value: str, *, allow_directory: bool = False) -> str:
    normalized = value.replace("\\", "/")
    candidate = PurePosixPath(normalized)
    if (
        candidate.is_absolute()
        or not normalized
        or any(part in {"", ".", ".."} for part in candidate.parts)
        or any(part.startswith(".") or part.casefold() in BLOCKED_PARTS for part in candidate.parts)
        or (
            candidate.suffix.casefold() not in ALLOWED_SUFFIXES
            and not (allow_directory and not candidate.suffix)
        )
    ):
        raise ValueError(f"Proposed artifact path is not allowed: {value}")
    return candidate.as_posix()


def _read_existing(root: Path, relative_path: str) -> tuple[Path, bytes, str]:
    target = resolve_framework_file(root, relative_path, must_exist=True)
    cursor = root
    for part in PurePosixPath(relative_path).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Proposed artifact cannot traverse symbolic links: {relative_path}")
    if not target.is_file():
        raise ValueError(f"Proposed artifact is not a regular file: {relative_path}")
    content_bytes = target.read_bytes()
    if len(content_bytes) > MAX_ARTIFACT_BYTES:
        raise ValueError(f"Existing artifact exceeds the 256 KiB review limit: {relative_path}")
    try:
        content = content_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"Existing artifact is not UTF-8 text: {relative_path}") from error
    return target, content_bytes, content


def _diff(path: str, original: str, proposed: str) -> str:
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            proposed.splitlines(keepends=True),
            fromfile=f"a/{path}" if original else "/dev/null",
            tofile=f"b/{path}",
        )
    )


def _generated_section(content: str) -> tuple[str, str] | None:
    start_marker = content.find(START_MARKER)
    end_marker = content.find(END_MARKER)
    if start_marker < 0 and end_marker < 0:
        return None
    end_start = content.find(END_MARKER, start_marker + len(START_MARKER))
    if (
        start_marker < 0
        or end_start < 0
        or content.find(START_MARKER, start_marker + len(START_MARKER)) >= 0
        or content.find(END_MARKER, end_start + len(END_MARKER)) >= 0
    ):
        raise ValueError("Existing artifact has an invalid OASIS-generated section.")
    return content[:start_marker], content[end_start + len(END_MARKER):]


def _validate_preserved_content(path: str, original: str, proposed: str) -> None:
    original_section = _generated_section(original)
    if original_section is not None:
        proposed_section = _generated_section(proposed)
        if proposed_section != original_section:
            raise ValueError(
                f"Proposal for {path} changes content outside its OASIS-generated section."
            )
        return

    candidate_lines = iter(proposed.splitlines())
    for line in original.splitlines():
        if not any(candidate == line for candidate in candidate_lines):
            raise ValueError(
                f"Proposal for {path} removes or changes existing user-authored content."
            )


def _match_line_endings(original: str, proposed: str) -> str:
    endings = set(re.findall(r"\r\n|\r|\n", original))
    if len(endings) > 1:
        raise ValueError("Existing artifact has mixed line endings; no changes were staged.")
    newline = next(iter(endings), "\n")
    return re.sub(r"\r\n|\r|\n", lambda _: newline, proposed)


def _response_artifact(artifact: PendingArtifact) -> dict[str, Any]:
    return {
        "fileId": artifact.file_id,
        "path": artifact.path,
        "purpose": artifact.purpose,
        "operation": artifact.operation,
        "content": artifact.content,
        "diff": artifact.diff,
        "status": artifact.status,
    }


def stage_generation(
    *,
    framework_path: str,
    artifacts: list[dict[str, Any]],
    source_paths: list[str],
    destination_paths: list[str] | None = None,
) -> dict[str, Any]:
    root = resolve_framework_directory(framework_path)
    if not artifacts:
        return {"proposalId": None, "artifacts": []}
    if len(artifacts) > 8:
        raise ValueError("A generation review can contain no more than eight files.")

    evidence_paths = {_normalize_path(path) for path in source_paths}
    evidenced_destinations = {
        _normalize_path(path, allow_directory=True)
        for path in (destination_paths or source_paths)
    }
    evidence_directories = set()
    for path in evidenced_destinations:
        relative = PurePosixPath(path)
        directory = relative if not relative.suffix else relative.parent
        target_directory = root.joinpath(*directory.parts)
        if not target_directory.is_dir() or target_directory.is_symlink():
            continue
        if any(
            directory.as_posix() == source_root
            or directory.as_posix().startswith(f"{source_root}/")
            for source_root in SOURCE_ROOTS
        ):
            evidence_directories.add(directory.as_posix())
    staged: dict[str, PendingArtifact] = {}
    seen_paths: set[str] = set()
    for proposed in artifacts:
        relative_path = _normalize_path(str(proposed.get("path", "")))
        if relative_path in seen_paths:
            raise ValueError(f"The model proposed the same artifact more than once: {relative_path}")
        seen_paths.add(relative_path)
        evidence = {
            _normalize_path(str(path))
            for path in proposed.get("evidencePaths", [])
        }
        if not evidence or not evidence.issubset(evidence_paths):
            raise ValueError(
                f"Artifact {relative_path} cites framework files not retrieved for this request."
            )
        parent_relative = str(PurePosixPath(relative_path).parent)
        if parent_relative not in evidence_directories:
            raise ValueError(
                f"Artifact destination is not an existing, evidenced framework source directory: "
                f"{relative_path}"
            )
        target = resolve_framework_file(root, relative_path)
        parent = target.parent
        if not parent.is_dir() or parent.is_symlink():
            raise ValueError(f"Artifact parent directory must already exist: {parent_relative}")
        if len(proposed.get("content", "").encode("utf-8")) > MAX_ARTIFACT_BYTES:
            raise ValueError(f"Proposed artifact exceeds the 256 KiB limit: {relative_path}")
        content = proposed.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError(f"Proposed artifact is empty: {relative_path}")
        if SENSITIVE_VALUE.search(content) or BEARER_VALUE.search(content):
            raise ValueError(
                f"The proposed artifact may contain credential-like data: {relative_path}"
            )

        if target.exists() or target.is_symlink():
            if relative_path not in evidence_paths:
                raise ValueError(
                    f"Existing file was not included in the retrieved framework evidence: {relative_path}"
                )
            target, original_bytes, original_content = _read_existing(root, relative_path)
            content = _match_line_endings(original_content, content)
            _validate_preserved_content(relative_path, original_content, content)
            operation = "replace"
            original_hash = hashlib.sha256(original_bytes).hexdigest()
        else:
            original_content = ""
            original_hash = None
            operation = "create"
        file_id = uuid.uuid4().hex
        staged[file_id] = PendingArtifact(
            file_id=file_id,
            path=relative_path,
            purpose=str(proposed.get("purpose", "Generated test artifact")),
            operation=operation,
            original_hash=original_hash,
            original_content=original_content,
            content=content,
            diff=_diff(relative_path, original_content, content),
        )

    proposal_id = uuid.uuid4().hex
    with _lock:
        now = time.time()
        for old_id in [
            key for key, value in _pending.items()
            if now - value.created_at > PROPOSAL_TTL_SECONDS
        ]:
            _pending.pop(old_id, None)
        _pending[proposal_id] = PendingGeneration(
            root=root,
            artifacts=staged,
            created_at=now,
        )
    return {
        "proposalId": proposal_id,
        "artifacts": [_response_artifact(item) for item in staged.values()],
    }


def _atomic_replace(path: Path, content: str, mode: int) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".oasis.tmp",
            delete=False,
        ) as temporary_file:
            temporary_file.write(content)
            temporary_path = Path(temporary_file.name)
        os.chmod(temporary_path, mode)
        temporary_path.replace(path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def _atomic_create(path: Path, content: str) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".oasis.tmp",
            delete=False,
        ) as temporary_file:
            temporary_file.write(content)
            temporary_path = Path(temporary_file.name)
        os.link(temporary_path, path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def _get_pending(proposal_id: str, file_id: str) -> tuple[PendingGeneration, PendingArtifact]:
    proposal = _pending.get(proposal_id)
    if proposal is None or time.time() - proposal.created_at > PROPOSAL_TTL_SECONDS:
        _pending.pop(proposal_id, None)
        raise ValueError("This generation review is missing, expired, or already handled.")
    artifact = proposal.artifacts.get(file_id)
    if artifact is None or artifact.status != "pending":
        raise ValueError("This artifact is missing or has already been reviewed.")
    return proposal, artifact


def _finish_if_resolved(proposal_id: str, proposal: PendingGeneration) -> int:
    unresolved = sum(item.status == "pending" for item in proposal.artifacts.values())
    if unresolved == 0:
        _pending.pop(proposal_id, None)
    return unresolved


def approve_generation_file(proposal_id: str, file_id: str) -> dict[str, Any]:
    with _lock:
        proposal, artifact = _get_pending(proposal_id, file_id)
        target = resolve_framework_file(proposal.root, artifact.path)
        if artifact.operation == "create":
            cursor = proposal.root
            for part in PurePosixPath(artifact.path).parts:
                cursor = cursor / part
                if cursor.is_symlink():
                    raise ValueError(f"Artifact path now traverses a symbolic link: {artifact.path}")
            if target.exists():
                raise ValueError(
                    f"{artifact.path} was created after review. Generate a new proposal before approving."
                )
            _atomic_create(target, artifact.content)
        else:
            _, current_bytes, _ = _read_existing(proposal.root, artifact.path)
            if hashlib.sha256(current_bytes).hexdigest() != artifact.original_hash:
                raise ValueError(
                    f"{artifact.path} changed after review. Generate a new proposal before approving."
                )
            _atomic_replace(target, artifact.content, stat.S_IMODE(target.stat().st_mode))
        artifact.status = "approved"
        remaining = _finish_if_resolved(proposal_id, proposal)
    return {
        "path": artifact.path,
        "status": artifact.status,
        "remaining": remaining,
        "approvedContent": artifact.content,
    }


def skip_generation_file(proposal_id: str, file_id: str) -> dict[str, Any]:
    with _lock:
        proposal, artifact = _get_pending(proposal_id, file_id)
        artifact.status = "skipped"
        remaining = _finish_if_resolved(proposal_id, proposal)
    return {"path": artifact.path, "status": artifact.status, "remaining": remaining}


def cancel_generation(proposal_id: str) -> dict[str, bool]:
    with _lock:
        if _pending.pop(proposal_id, None) is None:
            raise ValueError("This generation review is missing, expired, or already handled.")
    return {"cancelled": True}
