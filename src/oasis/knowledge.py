from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from oasis.framework import GHERKIN_STEP_PATTERN, resolve_framework_directory
from oasis.stories import project_root

SCHEMA_PATH = project_root() / "config" / "application" / "one_rpg.yaml"
MAX_SOURCE_BYTES = 256 * 1024
MAX_CONTEXT_CHARS = 14_000
SOURCE_EXTENSIONS = {".feature", ".ts", ".js", ".mjs"}
SOURCE_ROOTS = {"features", "src/pages", "src/steps", "src/support"}
ROOT_SOURCE_FILES = {"README.md", "package.json", "tsconfig.json", "cucumber.mjs"}
SKIPPED_DIRECTORIES = {
    ".git",
    ".next",
    ".venv",
    "build",
    "coverage",
    "dist",
    "node_modules",
    "playwright",
    "reports",
}
SKIPPED_FILES = {
    ".env",
    ".env.example",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
}
STOP_WORDS = {
    "about", "after", "also", "and", "are", "for", "from", "have", "into",
    "that", "the", "their", "then", "this", "want", "when", "with", "you",
}
APPLICATION_KEY = "one-rpg"


@dataclass(frozen=True)
class GraphNode:
    local_id: str
    kind: str
    label: str
    content: str
    source_path: str | None = None


def _database_path() -> Path:
    configured = os.environ.get("OASIS_KNOWLEDGE_DB")
    return (
        Path(configured).expanduser().resolve()
        if configured
        else project_root() / "data" / "knowledge" / "graph.sqlite3"
    )


def load_application_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as schema_file:
        schema = yaml.safe_load(schema_file)
    if not isinstance(schema, dict) or schema.get("schema_version") != 1:
        raise ValueError(f"Unsupported One RPG application schema: {SCHEMA_PATH}")
    if not isinstance(schema.get("entities"), list) or not isinstance(
        schema.get("relationships"), list
    ):
        raise ValueError(f"Invalid One RPG application schema structure: {SCHEMA_PATH}")
    return schema


def configured_framework_path() -> str:
    configured = os.environ.get("OASIS_FRAMEWORK_PATH")
    if configured:
        return configured
    schema = load_application_schema()
    framework = schema.get("framework")
    if not isinstance(framework, dict) or not isinstance(framework.get("root_path"), str):
        raise ValueError("The One RPG schema must define framework.root_path.")
    return framework["root_path"]


def _source_key(root: Path) -> str:
    normalized = os.path.normcase(str(root)).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:20]


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS knowledge_nodes (
            id TEXT PRIMARY KEY,
            source_key TEXT NOT NULL,
            kind TEXT NOT NULL,
            label TEXT NOT NULL,
            content TEXT NOT NULL,
            source_path TEXT
        );
        CREATE TABLE IF NOT EXISTS knowledge_edges (
            source_key TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation TEXT NOT NULL,
            PRIMARY KEY (source_key, source_id, target_id, relation)
        );
        CREATE TABLE IF NOT EXISTS knowledge_indexes (
            source_key TEXT PRIMARY KEY,
            framework_path TEXT NOT NULL,
            indexed_at TEXT NOT NULL,
            file_count INTEGER NOT NULL,
            node_count INTEGER NOT NULL,
            edge_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS knowledge_embeddings (
            node_id TEXT NOT NULL,
            source_key TEXT NOT NULL,
            model_id TEXT NOT NULL,
            model_revision TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            vector BLOB NOT NULL,
            PRIMARY KEY (node_id, model_id, model_revision)
        );
        CREATE INDEX IF NOT EXISTS knowledge_embeddings_source_model
            ON knowledge_embeddings(source_key, model_id, model_revision);
        CREATE TABLE IF NOT EXISTS knowledge_vector_indexes (
            source_key TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            model_id TEXT,
            model_revision TEXT,
            dimensions INTEGER,
            embedding_count INTEGER NOT NULL DEFAULT 0,
            indexed_at TEXT NOT NULL,
            detail TEXT
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_search USING fts5(
            node_id UNINDEXED,
            source_key UNINDEXED,
            label,
            content
        );
        CREATE TABLE IF NOT EXISTS application_notes (
            id TEXT PRIMARY KEY,
            application_key TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS application_notes_search USING fts5(
            note_id UNINDEXED,
            application_key UNINDEXED,
            title,
            content
        );
        """
    )
    return connection


def save_application_note(title: str, content: str) -> dict[str, Any]:
    normalized_title = title.strip()
    normalized_content = content.strip()
    if not normalized_title or not normalized_content:
        raise ValueError("Both a title and application detail are required.")
    if len(normalized_title) > 120 or len(normalized_content) > 8000:
        raise ValueError("Application details must be 120 title characters and 8000 content characters or fewer.")
    note = {
        "id": uuid.uuid4().hex,
        "applicationKey": APPLICATION_KEY,
        "title": normalized_title,
        "content": normalized_content,
        "provenance": "user-provided",
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    connection = _connect()
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO application_notes
                (id, application_key, title, content, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    note["id"],
                    note["applicationKey"],
                    note["title"],
                    note["content"],
                    note["createdAt"],
                ),
            )
            connection.execute(
                """
                INSERT INTO application_notes_search
                (note_id, application_key, title, content)
                VALUES (?, ?, ?, ?)
                """,
                (
                    note["id"],
                    note["applicationKey"],
                    note["title"],
                    note["content"],
                ),
            )
    finally:
        connection.close()
    return note


def list_application_notes() -> list[dict[str, Any]]:
    connection = _connect()
    try:
        rows = connection.execute(
            """
            SELECT id, title, content, created_at
            FROM application_notes
            WHERE application_key = ?
            ORDER BY created_at DESC, id DESC
            """,
            (APPLICATION_KEY,),
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "content": row["content"],
            "provenance": "user-provided",
            "createdAt": row["created_at"],
        }
        for row in rows
    ]


def _story_application_scope(
    schema: dict[str, Any],
    story_id: str,
) -> dict[str, Any] | None:
    normalized_story_id = story_id.strip().upper()
    entities = {
        entity["id"]: entity
        for entity in schema["entities"]
        if isinstance(entity, dict) and isinstance(entity.get("id"), str)
    }
    story_entities = {
        entity_id
        for entity_id, entity in entities.items()
        if str(entity.get("source_story", "")).strip().upper() == normalized_story_id
        and entity.get("provenance") == "user-provided"
    }
    if not story_entities:
        return None

    relationships = [
        relationship
        for relationship in schema["relationships"]
        if isinstance(relationship, dict)
        and isinstance(relationship.get("source"), str)
        and isinstance(relationship.get("target"), str)
    ]
    entity_ids = set(story_entities)
    for relationship in relationships:
        if relationship["source"] in story_entities:
            entity_ids.add(relationship["target"])
        elif relationship["target"] in story_entities:
            entity_ids.add(relationship["source"])

    application_id = schema.get("application", {}).get("id")
    root_application_id = f"app:{application_id}" if application_id else None
    if root_application_id in entities:
        entity_ids.add(root_application_id)

    start_page_ids = {
        relationship["target"]
        for relationship in relationships
        if relationship["source"] in story_entities
        and relationship.get("type") == "starts_from"
    }
    entity_ids.update(start_page_ids)
    for entity in entities.values():
        if entity.get("type") != "test_flow":
            continue
        flow_id = entity["id"]
        starts_from = {
            relationship["target"]
            for relationship in relationships
            if relationship["source"] == flow_id
            and relationship.get("type") == "starts_from"
        }
        validated_pages = {
            relationship["target"]
            for relationship in relationships
            if relationship["source"] == flow_id
            and relationship.get("type") == "validates_page"
        }
        if starts_from.intersection(start_page_ids) and validated_pages and (
            validated_pages.issubset(start_page_ids)
        ):
            entity_ids.add(flow_id)
            entity_ids.update(
                relationship["target"]
                for relationship in relationships
                if relationship["source"] == flow_id
                and relationship.get("type") == "uses_page_object"
            )

    target_application_ids = {
        relationship["target"]
        for relationship in relationships
        if relationship["source"] in story_entities
        and relationship.get("type") == "navigates_to"
        and entities.get(relationship["target"], {}).get("type") == "application"
    }
    target_applications = sorted(
        str(entities[entity_id]["name"])
        for entity_id in target_application_ids
        if isinstance(entities[entity_id].get("name"), str)
    )
    excluded_source_paths = {
        str(entity["source_file"])
        for entity_id, entity in entities.items()
        if entity_id not in entity_ids
        and entity.get("type") in {"test_flow", "page_object"}
        and isinstance(entity.get("source_file"), str)
    }
    page_object_sources = {
        str(entities[entity_id]["source_file"]): str(entities[entity_id]["name"])
        for entity_id in entity_ids
        if entities[entity_id].get("type") == "page_object"
        and isinstance(entities[entity_id].get("source_file"), str)
        and isinstance(entities[entity_id].get("name"), str)
    }
    shared_feature_paths = {
        str(entities[entity_id]["source_file"])
        for entity_id in entity_ids
        if entities[entity_id].get("type") == "test_flow"
        and isinstance(entities[entity_id].get("source_file"), str)
    }
    story_text = " ".join(
        str(value)
        for entity_id in story_entities
        for key, value in entities[entity_id].items()
        if key not in {"id", "type", "name", "source_story", "provenance"}
    )
    required_phrases = set(re.findall(
        r"\b[A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*)+\b",
        story_text,
    ))
    required_phrases.update(target_applications)
    return {
        "entity_ids": entity_ids,
        "excluded_source_paths": excluded_source_paths,
        "page_object_sources": page_object_sources,
        "shared_feature_paths": shared_feature_paths,
        "required_phrases": sorted(required_phrases),
        "target_applications": target_applications,
        "target_application": (
            target_applications[0] if len(target_applications) == 1 else None
        ),
    }


def application_context_for_story(story: dict[str, Any]) -> dict[str, Any]:
    schema = load_application_schema()
    story_id = str(story.get("id", "")).strip().upper()
    scope = _story_application_scope(schema, story_id)
    acceptance_criteria = story.get("acceptanceCriteria")
    if not isinstance(acceptance_criteria, list):
        acceptance_criteria = []
    query = "\n".join(
        [
            story_id,
            str(story.get("title", "")),
            str(story.get("description", "")),
            *(str(item) for item in acceptance_criteria if isinstance(item, str)),
        ]
    )
    note_query_text = (
        " ".join(scope["target_applications"])
        if scope
        else query
    )
    terms = [
        term for term in re.findall(r"[A-Za-z0-9_]{2,}", note_query_text.lower())
        if term not in STOP_WORDS
    ]
    terms = list(dict.fromkeys(terms))[:32]
    saved_notes: list[dict[str, str]] = []
    if terms:
        match_query = " OR ".join(f'"{term}"' for term in terms)
        connection = _connect()
        try:
            rows = connection.execute(
                """
                SELECT title, content
                FROM application_notes_search
                WHERE application_notes_search MATCH ?
                    AND application_key = ?
                ORDER BY bm25(application_notes_search, 0.0, 4.0, 1.0)
                LIMIT 3
                """,
                (match_query, APPLICATION_KEY),
            ).fetchall()
        finally:
            connection.close()
        if scope:
            module_names = [
                name.casefold() for name in scope["target_applications"]
            ]
            rows = [
                row for row in rows
                if any(
                    name in f"{row['title']} {row['content']}".casefold()
                    for name in module_names
                )
            ]
        saved_notes = [
            {
                "title": row["title"],
                "content": row["content"],
                "provenance": "user-provided",
            }
            for row in rows
        ]

    application = schema.get("application", {})
    entry_point = next(
        (
            entity
            for entity in schema["entities"]
            if entity.get("id") == "app:one-rpg"
        ),
        {},
    )
    requirements = [
        {
            key: value
            for key, value in entity.items()
            if key not in {"id", "type"}
        }
        for entity in schema["entities"]
        if str(entity.get("source_story", "")).strip().upper() == story_id
        and entity.get("provenance") == "user-provided"
    ]
    context = {
        "application": {
            "id": application.get("id"),
            "name": application.get("name"),
            "entryPointEnvironmentVariable": application.get("base_url_env"),
            "entryPointDescription": entry_point.get("description"),
            "accessRequirement": entry_point.get("access_requirement"),
        },
        "userProvidedRequirements": requirements,
        "savedApplicationNotes": saved_notes,
    }
    if scope and scope["target_application"]:
        context["targetApplication"] = scope["target_application"]
    return context


def _is_indexable(root: Path, path: Path) -> bool:
    relative = path.relative_to(root)
    parts = relative.parts
    if not parts or any(part.startswith(".") for part in parts):
        return False
    if any(part.lower() in SKIPPED_DIRECTORIES for part in parts[:-1]):
        return False
    if parts[-1].lower() in SKIPPED_FILES or path.is_symlink():
        return False
    if len(parts) == 1:
        return parts[0] in ROOT_SOURCE_FILES
    relative_directory = Path(*parts[:-1]).as_posix()
    return (
        relative_directory in SOURCE_ROOTS
        or any(relative_directory.startswith(f"{source_root}/") for source_root in SOURCE_ROOTS)
    ) and path.suffix.lower() in SOURCE_EXTENSIONS


def _framework_files(root: Path) -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        directories[:] = [
            name for name in directories
            if name.lower() not in SKIPPED_DIRECTORIES
            and not name.startswith(".")
            and not (current_path / name).is_symlink()
        ]
        for filename in filenames:
            path = current_path / filename
            if not _is_indexable(root, path):
                continue
            if path.stat().st_size > MAX_SOURCE_BYTES:
                continue
            relative = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            text = re.sub(r"https?://[^\s\"'<>]+", "[URL redacted]", text)
            files.append((relative, text))
    return sorted(files)


def _schema_nodes(schema: dict[str, Any]) -> tuple[list[GraphNode], list[tuple[str, str, str]]]:
    nodes: list[GraphNode] = []
    edges: list[tuple[str, str, str]] = []
    entity_ids: set[str] = set()
    for entity in schema["entities"]:
        if not isinstance(entity, dict) or not all(
            isinstance(entity.get(key), str) and entity[key]
            for key in ("id", "type", "name")
        ):
            raise ValueError("Each One RPG schema entity requires id, type, and name strings.")
        if entity["id"] in entity_ids:
            raise ValueError(f"Duplicate One RPG schema entity: {entity['id']}")
        entity_ids.add(entity["id"])
        content = "\n".join(
            f"{key}: {value}"
            for key, value in entity.items()
            if key not in {"id", "type", "name"}
        )
        nodes.append(GraphNode(
            local_id=entity["id"],
            kind=entity["type"],
            label=entity["name"],
            content=content,
            source_path=entity.get("source_file")
            or SCHEMA_PATH.relative_to(project_root()).as_posix(),
        ))
    for relationship in schema["relationships"]:
        if not isinstance(relationship, dict) or not all(
            isinstance(relationship.get(key), str)
            for key in ("source", "target", "type")
        ):
            raise ValueError("Each One RPG schema relationship requires source, target, and type.")
        if relationship["source"] not in entity_ids or relationship["target"] not in entity_ids:
            raise ValueError(
                f"One RPG schema relationship references an unknown entity: {relationship}"
            )
        edges.append((
            relationship["source"],
            relationship["target"],
            relationship["type"],
        ))
    return nodes, edges


def _parse_feature(
    relative_path: str,
    text: str,
    nodes: list[GraphNode],
    edges: list[tuple[str, str, str]],
) -> None:
    feature_id: str | None = None
    scenario_id: str | None = None
    for line_number, line in enumerate(text.splitlines(), start=1):
        feature_match = re.match(r"^\s*Feature:\s*(.+?)\s*$", line)
        if feature_match:
            feature_id = f"feature:{relative_path}"
            nodes.append(GraphNode(feature_id, "feature", feature_match.group(1), line.strip(), relative_path))
            edges.append((f"file:{relative_path}", feature_id, "defines"))
            continue
        scenario_match = re.match(r"^\s*(?:Scenario|Scenario Outline):\s*(.+?)\s*$", line)
        if scenario_match and feature_id:
            scenario_id = f"scenario:{relative_path}:{line_number}"
            nodes.append(GraphNode(
                scenario_id,
                "scenario",
                scenario_match.group(1),
                line.strip(),
                relative_path,
            ))
            edges.append((feature_id, scenario_id, "contains"))
            continue
        step_match = re.match(r"^\s*(Given|When|Then|And|But)\s+(.+?)\s*$", line)
        if step_match and scenario_id:
            keyword, phrase = step_match.groups()
            step_id = f"feature-step:{relative_path}:{line_number}"
            nodes.append(GraphNode(
                step_id,
                "feature_step",
                phrase,
                f"{keyword} {phrase}",
                relative_path,
            ))
            edges.append((scenario_id, step_id, "contains"))


def _parse_typescript(
    relative_path: str,
    text: str,
    nodes: list[GraphNode],
    edges: list[tuple[str, str, str]],
    feature_steps: dict[str, list[tuple[str, str]]],
    page_classes: dict[str, str],
) -> None:
    class_matches = list(re.finditer(r"\bclass\s+([A-Za-z_$][\w$]*)", text))
    for class_index, match in enumerate(class_matches):
        class_name = match.group(1)
        class_id = f"class:{relative_path}:{class_name}"
        is_page_object = relative_path.startswith("src/pages/")
        if is_page_object:
            page_classes[class_name] = class_id
        nodes.append(GraphNode(
            class_id,
            "page_object" if is_page_object else "class",
            class_name,
            f"class {class_name}",
            relative_path,
        ))
        edges.append((f"file:{relative_path}", class_id, "defines"))
        start_line = text.count("\n", 0, match.start()) + 1
        class_end = (
            class_matches[class_index + 1].start()
            if class_index + 1 < len(class_matches)
            else len(text)
        )
        class_text = text[match.start():class_end]
        for line_number, line in enumerate(class_text.splitlines(), start=start_line):
            method_match = re.match(
                r"^\s{2,}(?:async\s+)?"
                r"(?!(?:if|for|while|switch|catch|return|throw)\b)"
                r"([A-Za-z_$][\w$]*)\s*\(",
                line,
            )
            if not method_match:
                continue
            method_name = method_match.group(1)
            method_id = f"method:{relative_path}:{class_name}:{method_name}"
            nodes.append(GraphNode(method_id, "method", method_name, line.strip(), relative_path))
            edges.append((class_id, method_id, "defines"))

    definitions: list[tuple[str, str]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        definition = re.search(
            r"\b(?:Given|When|Then)\s*\(\s*['\"`]([^'\"`]+)['\"`]",
            line,
        )
        if definition:
            phrase = definition.group(1)
            step_id = f"step-definition:{relative_path}:{line_number}"
            nodes.append(GraphNode(
                step_id,
                "step_definition",
                phrase,
                line.strip(),
                relative_path,
            ))
            edges.append((f"file:{relative_path}", step_id, "defines"))
            definitions.append((step_id, phrase))

    for step_id, phrase in definitions:
        normalized = " ".join(phrase.lower().split())
        for feature_step_id, feature_phrase in feature_steps.get(normalized, []):
            edges.append((step_id, feature_step_id, "implements"))

    for page_name, class_id in page_classes.items():
        if page_name in text and class_id not in {match.group(1) for match in class_matches}:
            for step_id, _ in definitions:
                edges.append((step_id, class_id, "uses_page_object"))


def _build_framework_graph(
    files: list[tuple[str, str]],
    schema: dict[str, Any],
    framework_metadata: dict[str, Any] | None = None,
) -> tuple[list[GraphNode], list[tuple[str, str, str]]]:
    nodes: list[GraphNode] = []
    edges: list[tuple[str, str, str]] = []
    for relative_path, text in files:
        file_id = f"file:{relative_path}"
        nodes.append(GraphNode(
            file_id,
            "framework_file",
            relative_path,
            text,
            relative_path,
        ))

    schema_nodes, schema_edges = _schema_nodes(schema)
    nodes.extend(schema_nodes)
    edges.extend(schema_edges)
    source_files = {relative_path for relative_path, _ in files}
    for node in schema_nodes:
        if node.source_path and node.source_path in source_files:
            edges.append((node.local_id, f"file:{node.source_path}", "documented_by"))

    feature_steps: dict[str, list[tuple[str, str]]] = {}
    for relative_path, text in files:
        if Path(relative_path).suffix.lower() != ".feature":
            continue
        feature_nodes: list[GraphNode] = []
        feature_edges: list[tuple[str, str, str]] = []
        _parse_feature(relative_path, text, feature_nodes, feature_edges)
        for node in feature_nodes:
            if node.kind == "feature_step":
                normalized = " ".join(node.label.lower().split())
                feature_steps.setdefault(normalized, []).append((node.local_id, node.label))
        nodes.extend(feature_nodes)
        edges.extend(feature_edges)

    page_classes: dict[str, str] = {}
    for relative_path, text in files:
        if Path(relative_path).suffix.lower() != ".ts":
            continue
        _parse_typescript(
            relative_path,
            text,
            nodes,
            edges,
            feature_steps,
            page_classes,
        )
    if framework_metadata is not None:
        metadata_nodes, metadata_edges = _framework_metadata_graph(
            framework_metadata,
            source_files,
        )
        nodes.extend(metadata_nodes)
        edges.extend(metadata_edges)
    return nodes, edges


def _framework_metadata_graph(
    metadata: dict[str, Any],
    source_files: set[str],
) -> tuple[list[GraphNode], list[tuple[str, str, str]]]:
    nodes: list[GraphNode] = []
    edges: list[tuple[str, str, str]] = []
    inventory = metadata["inventory"]
    runner = metadata["runner"]
    runner_sources = [
        path for path in runner["sourcePaths"]
        if path in source_files
    ]
    if runner_sources:
        local_id = "metadata:execution-profile"
        nodes.append(GraphNode(
            local_id,
            "framework_execution",
            "Test runner and configuration",
            json.dumps({
                "frameworkType": metadata["frameworkType"],
                "runner": runner,
                "filesByRole": metadata["filesByRole"],
            }, ensure_ascii=False),
            runner_sources[0],
        ))
        edges.append((f"file:{runner_sources[0]}", local_id, "describes"))

    for feature in inventory["features"]:
        for scenario in feature["scenarios"]:
            local_id = f"metadata:test-case:{feature['path']}:{scenario['line']}"
            nodes.append(GraphNode(
                local_id,
                "test_case",
                scenario["name"],
                json.dumps({
                    "feature": feature["name"],
                    "featurePath": feature["path"],
                    "featureTags": feature["tags"],
                    "scenario": scenario,
                }, ensure_ascii=False),
                feature["path"],
            ))
            edges.append((
                f"scenario:{feature['path']}:{scenario['line']}",
                local_id,
                "has_metadata",
            ))

    for page_object in metadata["pageObjects"]:
        local_id = (
            f"metadata:page-object:{page_object['path']}:{page_object['name']}"
        )
        class_id = f"class:{page_object['path']}:{page_object['name']}"
        nodes.append(GraphNode(
            local_id,
            "page_object_inventory",
            page_object["name"],
            json.dumps(page_object, ensure_ascii=False),
            page_object["path"],
        ))
        edges.append((class_id, local_id, "has_inventory"))

    step_ids: dict[tuple[str, int], str] = {}
    for step in metadata["stepDefinitions"]:
        local_id = f"metadata:step:{step['path']}:{step['line']}"
        step_ids[(step["path"], step["line"])] = local_id
        nodes.append(GraphNode(
            local_id,
            "step_definition_inventory",
            step["expression"],
            json.dumps(step, ensure_ascii=False),
            step["path"],
        ))
        edges.append((f"file:{step['path']}", local_id, "documents"))

    function_ids: dict[tuple[str, str], str] = {}
    for function in metadata["functions"]:
        local_id = f"metadata:function:{function['path']}:{function['name']}"
        function_ids[(function["path"], function["name"])] = local_id
        nodes.append(GraphNode(
            local_id,
            "framework_function",
            function["name"],
            json.dumps(function, ensure_ascii=False),
            function["path"],
        ))
        edges.append((f"file:{function['path']}", local_id, "defines"))

    hook_ids: dict[tuple[str, int], str] = {}
    for hook in metadata["hooks"]:
        local_id = f"metadata:hook:{hook['path']}:{hook['line']}"
        hook_ids[(hook["path"], hook["line"])] = local_id
        nodes.append(GraphNode(
            local_id,
            "framework_hook",
            hook["name"],
            json.dumps(hook, ensure_ascii=False),
            hook["path"],
        ))
        edges.append((f"file:{hook['path']}", local_id, "defines"))

    method_target = re.compile(
        r"^([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*) \[([^\]]+)\]$"
    )
    function_target = re.compile(r"^([A-Za-z_$][\w$]*)\(\) \[([^\]]+)\]$")
    for link in inventory["callHierarchy"]:
        for step in metadata["stepDefinitions"]:
            prefix = f"{step['expression']} [{step['path']}:{step['line']}]"
            if link["from"] == prefix:
                target = method_target.match(link["to"])
                if target:
                    class_name, method_name, target_path = target.groups()
                    edges.append((
                        step_ids[(step["path"], step["line"])],
                        f"method:{target_path}:{class_name}:{method_name}",
                        "calls",
                    ))
                continue
        for hook in metadata["hooks"]:
            if link["from"] != f"{hook['name']} hook [{hook['path']}:{hook['line']}]":
                continue
            target = function_target.match(link["to"])
            if target:
                function_name, target_path = target.groups()
                function_id = function_ids.get((target_path, function_name))
                if function_id:
                    edges.append((hook_ids[(hook["path"], hook["line"])], function_id, "calls"))
                continue
            target = method_target.match(link["to"])
            if target:
                class_name, method_name, target_path = target.groups()
                edges.append((
                    hook_ids[(hook["path"], hook["line"])],
                    f"method:{target_path}:{class_name}:{method_name}",
                    "calls",
                ))
    return nodes, edges


def _vector_search_enabled() -> bool:
    value = os.environ.get("OASIS_VECTOR_SEARCH", "enabled").strip().casefold()
    return value not in {"0", "false", "off", "disabled"}


def _embedding_text(node: GraphNode) -> str:
    return (
        f"Type: {node.kind}\n"
        f"Name: {node.label}\n"
        f"Source: {node.source_path or 'application knowledge'}\n"
        f"{node.content[:12_000]}"
    )


def _prepare_framework_embeddings(
    source_key: str,
    nodes: list[GraphNode],
) -> tuple[list[tuple[str, str, str, str, str, bytes]], dict[str, Any], int]:
    from oasis.embeddings import (
        EMBEDDING_DIMENSION,
        EmbeddingUnavailableError,
        embed_documents,
        embedding_metadata,
    )

    metadata = embedding_metadata()
    revision = metadata.revision or "unresolved"
    connection = _connect()
    try:
        rows = connection.execute(
            """
            SELECT node_id, content_sha256, vector
            FROM knowledge_embeddings
            WHERE source_key = ? AND model_id = ? AND model_revision = ?
            """,
            (source_key, metadata.model_id, revision),
        ).fetchall()
    finally:
        connection.close()
    cached = {
        row["node_id"]: (row["content_sha256"], row["vector"])
        for row in rows
    }

    pending: list[tuple[str, str, str]] = []
    vector_by_node: dict[str, tuple[str, bytes]] = {}
    for node in nodes:
        node_id = f"{source_key}:{node.local_id}"
        text = _embedding_text(node)
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        cached_vector = cached.get(node_id)
        if cached_vector and cached_vector[0] == content_hash:
            vector_by_node[node_id] = (content_hash, cached_vector[1])
        else:
            pending.append((node_id, content_hash, text))

    if pending:
        vectors, embedded_metadata = embed_documents(
            [text for _, _, text in pending]
        )
        if (
            embedded_metadata.model_id != metadata.model_id
            or embedded_metadata.revision != metadata.revision
            or embedded_metadata.dimensions != EMBEDDING_DIMENSION
        ):
            raise EmbeddingUnavailableError(
                "Embedding model identity changed during framework indexing; retry the index."
            )
        vector_by_node.update({
            node_id: (content_hash, vector)
            for (node_id, content_hash, _), vector in zip(pending, vectors, strict=True)
        })

    prepared = [
        (
            f"{source_key}:{node.local_id}",
            source_key,
            metadata.model_id,
            revision,
            vector_by_node[f"{source_key}:{node.local_id}"][0],
            vector_by_node[f"{source_key}:{node.local_id}"][1],
        )
        for node in nodes
    ]
    reused_count = sum(
        1 for node in nodes
        if f"{source_key}:{node.local_id}" in cached
        and cached[f"{source_key}:{node.local_id}"][0]
        == vector_by_node[f"{source_key}:{node.local_id}"][0]
    )
    return prepared, {
        "status": "ready",
        "modelId": metadata.model_id,
        "modelRevision": metadata.revision,
        "dimensions": metadata.dimensions,
        "embeddingCount": len(prepared),
    }, reused_count


def index_framework(framework_path: str | None = None) -> dict[str, Any]:
    root = resolve_framework_directory(framework_path or configured_framework_path())
    schema = load_application_schema()
    files = _framework_files(root)
    if not files:
        raise ValueError(f"No supported framework source files were found under {root}.")
    from oasis.framework_metadata import (
        framework_metadata_summary,
        refresh_framework_metadata,
    )

    framework_metadata = refresh_framework_metadata(root)
    nodes, edges = _build_framework_graph(files, schema, framework_metadata)
    source_key = _source_key(root)
    indexed_at = datetime.now(timezone.utc).isoformat()
    vector_rows: list[tuple[str, str, str, str, str, bytes]] = []
    vector_state: dict[str, Any] = {
        "status": "disabled",
        "modelId": None,
        "modelRevision": None,
        "dimensions": None,
        "embeddingCount": 0,
    }
    if _vector_search_enabled():
        from oasis.embeddings import EmbeddingUnavailableError

        try:
            vector_rows, vector_state, reused_vectors = _prepare_framework_embeddings(
                source_key,
                nodes,
            )
            vector_state["reusedVectors"] = reused_vectors
        except EmbeddingUnavailableError as error:
            vector_state = {
                "status": "unavailable",
                "modelId": None,
                "modelRevision": None,
                "dimensions": None,
                "embeddingCount": 0,
                "detail": str(error),
            }
    connection = _connect()
    try:
        with connection:
            connection.execute(
                "DELETE FROM knowledge_search WHERE source_key = ?",
                (source_key,),
            )
            connection.execute(
                "DELETE FROM knowledge_edges WHERE source_key = ?",
                (source_key,),
            )
            connection.execute(
                "DELETE FROM knowledge_nodes WHERE source_key = ?",
                (source_key,),
            )
            if vector_state["status"] != "disabled":
                connection.execute(
                    "DELETE FROM knowledge_embeddings WHERE source_key = ?",
                    (source_key,),
                )
                connection.executemany(
                    """
                    INSERT INTO knowledge_embeddings
                    (node_id, source_key, model_id, model_revision, content_sha256, vector)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    vector_rows,
                )
                connection.execute(
                    """
                    INSERT OR REPLACE INTO knowledge_vector_indexes
                    (source_key, status, model_id, model_revision, dimensions,
                     embedding_count, indexed_at, detail)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_key,
                        vector_state["status"],
                        vector_state["modelId"],
                        vector_state["modelRevision"] or "unresolved",
                        vector_state["dimensions"],
                        vector_state["embeddingCount"],
                        indexed_at,
                        vector_state.get("detail"),
                    ),
                )
            for node in nodes:
                node_id = f"{source_key}:{node.local_id}"
                connection.execute(
                    """
                    INSERT INTO knowledge_nodes
                    (id, source_key, kind, label, content, source_path)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        node_id,
                        source_key,
                        node.kind,
                        node.label,
                        node.content,
                        node.source_path,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO knowledge_search (node_id, source_key, label, content)
                    VALUES (?, ?, ?, ?)
                    """,
                    (node_id, source_key, node.label, node.content),
                )
            for source_id, target_id, relation in edges:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO knowledge_edges
                    (source_key, source_id, target_id, relation)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        source_key,
                        f"{source_key}:{source_id}",
                        f"{source_key}:{target_id}",
                        relation,
                    ),
                )
            connection.execute(
                """
                INSERT OR REPLACE INTO knowledge_indexes
                (source_key, framework_path, indexed_at, file_count, node_count, edge_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (source_key, str(root), indexed_at, len(files), len(nodes), len(edges)),
            )
    finally:
        connection.close()
    return {
        "indexed": True,
        "frameworkPath": str(root),
        "frameworkExists": True,
        "indexedAt": indexed_at,
        "filesIndexed": len(files),
        "nodes": len(nodes),
        "relationships": len(edges),
        "vectorSearch": vector_state,
        "schemaPath": str(SCHEMA_PATH),
        "frameworkMetadata": framework_metadata_summary(framework_metadata),
    }


def framework_source_paths(framework_path: str) -> list[str]:
    root = resolve_framework_directory(framework_path)
    return [relative_path for relative_path, _ in _framework_files(root)]


def _vector_status(connection: sqlite3.Connection, source_key: str) -> dict[str, Any]:
    if not _vector_search_enabled():
        return {
            "status": "disabled",
            "detail": "Vector retrieval is disabled by OASIS_VECTOR_SEARCH.",
        }
    row = connection.execute(
        "SELECT * FROM knowledge_vector_indexes WHERE source_key = ?",
        (source_key,),
    ).fetchone()
    if row is None:
        return {"status": "not_indexed", "embeddingCount": 0}
    return {
        "status": row["status"],
        "modelId": row["model_id"],
        "modelRevision": row["model_revision"],
        "dimensions": row["dimensions"],
        "embeddingCount": row["embedding_count"],
        **({"detail": row["detail"]} if row["detail"] else {}),
    }


def knowledge_status(framework_path: str | None = None) -> dict[str, Any]:
    configured_path = framework_path or configured_framework_path()
    candidate = Path(configured_path).expanduser().resolve(strict=False)
    source_key = _source_key(candidate)
    if not _database_path().is_file():
        return {
            "indexed": False,
            "frameworkPath": str(candidate),
            "frameworkExists": candidate.is_dir(),
            "filesIndexed": 0,
            "nodes": 0,
            "relationships": 0,
            "vectorSearch": {
                "status": "disabled" if not _vector_search_enabled() else "not_indexed",
                "embeddingCount": 0,
            },
            "schemaPath": str(SCHEMA_PATH),
        }
    connection = _connect()
    try:
        row = connection.execute(
            "SELECT * FROM knowledge_indexes WHERE source_key = ?",
            (source_key,),
        ).fetchone()
        vector_status = _vector_status(connection, source_key)
    finally:
        connection.close()
    if row is None:
        return {
            "indexed": False,
            "frameworkPath": str(candidate),
            "frameworkExists": candidate.is_dir(),
            "filesIndexed": 0,
            "nodes": 0,
            "relationships": 0,
            "vectorSearch": vector_status,
            "schemaPath": str(SCHEMA_PATH),
        }
    return {
        "indexed": True,
        "frameworkPath": row["framework_path"],
        "frameworkExists": candidate.is_dir(),
        "indexedAt": row["indexed_at"],
        "filesIndexed": row["file_count"],
        "nodes": row["node_count"],
        "relationships": row["edge_count"],
        "vectorSearch": vector_status,
        "schemaPath": str(SCHEMA_PATH),
    }


def _semantic_candidates(
    connection: sqlite3.Connection,
    source_key: str,
    question: str,
    limit: int,
) -> tuple[list[sqlite3.Row], dict[str, Any], dict[str, float]]:
    state = _vector_status(connection, source_key)
    if state["status"] != "ready":
        return [], state, {}

    from oasis.embeddings import EmbeddingUnavailableError, embed_query

    try:
        query_vector, metadata = embed_query(question)
        if (
            metadata.model_id != state.get("modelId")
            or (metadata.revision or "unresolved") != state.get("modelRevision")
        ):
            return [], {
                **state,
                "status": "stale",
                "detail": "The embedding model changed; re-index this framework before vector search.",
            }, {}

        import sqlite_vec

        connection.enable_load_extension(True)
        try:
            sqlite_vec.load(connection)
        finally:
            connection.enable_load_extension(False)
        matches = connection.execute(
            """
            SELECT node_id, vec_distance_cosine(vector, ?) AS distance
            FROM knowledge_embeddings
            WHERE source_key = ? AND model_id = ? AND model_revision = ?
            ORDER BY distance
            LIMIT ?
            """,
            (
                query_vector,
                source_key,
                metadata.model_id,
                metadata.revision or "unresolved",
                limit,
            ),
        ).fetchall()
        if not matches:
            return [], {**state, "querySucceeded": True}, {}
        rows_by_id = {
            row["id"]: row
            for row in connection.execute(
                f"""
                SELECT * FROM knowledge_nodes
                WHERE source_key = ? AND id IN ({",".join("?" for _ in matches)})
                """,
                (source_key, *(match["node_id"] for match in matches)),
            ).fetchall()
        }
        semantic_rows = [
            rows_by_id[match["node_id"]]
            for match in matches
            if match["node_id"] in rows_by_id
        ]
        distances = {
            match["node_id"]: float(match["distance"])
            for match in matches
        }
        return semantic_rows, {**state, "querySucceeded": True}, distances
    except EmbeddingUnavailableError as error:
        return [], {
            **state,
            "status": "unavailable",
            "detail": str(error),
        }, {}
    except (sqlite3.Error, OSError, RuntimeError) as error:
        return [], {
            **state,
            "status": "unavailable",
            "detail": f"Local vector search failed: {error}",
        }, {}


def _fuse_retrieval_rows(
    lexical_rows: list[sqlite3.Row],
    semantic_rows: list[sqlite3.Row],
    *,
    limit: int,
) -> list[tuple[sqlite3.Row, float, str]]:
    rows_by_id: dict[str, sqlite3.Row] = {}
    scores: dict[str, float] = {}
    sources: dict[str, set[str]] = {}
    for source, rows in (("keyword", lexical_rows), ("semantic", semantic_rows)):
        for rank, row in enumerate(rows, start=1):
            node_id = row["id"]
            rows_by_id[node_id] = row
            scores[node_id] = scores.get(node_id, 0.0) + 1.0 / (60 + rank)
            sources.setdefault(node_id, set()).add(source)
    ordered = sorted(scores, key=lambda node_id: (-scores[node_id], node_id))
    return [
        (rows_by_id[node_id], scores[node_id], "+".join(sorted(sources[node_id])))
        for node_id in ordered[:limit]
    ]


def retrieve_framework_context(
    framework_path: str,
    question: str,
    *,
    limit: int = 6,
    story_id: str | None = None,
) -> dict[str, Any]:
    root = resolve_framework_directory(framework_path)
    source_key = _source_key(root)
    story_scope = (
        _story_application_scope(load_application_schema(), story_id)
        if story_id
        else None
    )
    if story_scope:
        story_scope["relevant_step_expressions"] = {}
        story_scope["shared_feature_steps"] = {}
    schema_source = SCHEMA_PATH.relative_to(project_root()).as_posix()

    def is_in_story_scope(row: sqlite3.Row) -> bool:
        if story_scope is None:
            return True
        source_path = row["source_path"] or ""
        if Path(source_path).suffix.casefold() == ".md":
            return False
        if row["source_path"] == schema_source:
            node_prefix = f"{source_key}:"
            local_id = (
                row["id"][len(node_prefix):]
                if row["id"].startswith(node_prefix)
                else ""
            )
            if local_id not in story_scope["entity_ids"]:
                return False
        return source_path not in story_scope["excluded_source_paths"]

    terms = [
        term for term in re.findall(r"[A-Za-z0-9_]{2,}", question.lower())
        if term not in STOP_WORDS
    ]
    terms = list(dict.fromkeys(terms))[:32]
    if not terms:
        return {
            "context": "",
            "matches": [],
            "retrievalMode": "lexical_graph",
            "vectorSearch": {"status": "not_used"},
        }
    story_query = " OR ".join(f'"{term}"' for term in terms)
    connection = _connect()
    try:
        indexed = connection.execute(
            "SELECT 1 FROM knowledge_indexes WHERE source_key = ?",
            (source_key,),
        ).fetchone()
        if indexed is None:
            raise ValueError(
                f"Framework knowledge is not indexed for {root}; index it before retrieval."
            )
        if story_scope and story_scope["page_object_sources"]:
            page_paths = sorted(story_scope["page_object_sources"])
            page_placeholders = ",".join("?" for _ in page_paths)
            method_rows = connection.execute(
                f"""
                SELECT id, label FROM knowledge_nodes
                WHERE source_key = ? AND kind = 'method'
                    AND source_path IN ({page_placeholders})
                """,
                (source_key, *page_paths),
            ).fetchall()
            compact_phrases = [
                "".join(re.findall(r"[A-Za-z0-9]+", phrase)).casefold()
                for phrase in story_scope["required_phrases"]
            ]
            method_ids = [
                row["id"]
                for row in method_rows
                if row["label"].casefold() == "open"
                or any(
                    phrase and phrase in row["label"].casefold()
                    for phrase in compact_phrases
                )
            ]
            if method_ids:
                method_placeholders = ",".join("?" for _ in method_ids)
                step_rows = connection.execute(
                    f"""
                    SELECT DISTINCT step.source_path, step.label
                    FROM knowledge_edges call
                    JOIN knowledge_nodes step
                        ON step.source_key = call.source_key
                        AND step.id = call.source_id
                    WHERE call.source_key = ? AND call.relation = 'calls'
                        AND call.target_id IN ({method_placeholders})
                        AND step.kind = 'step_definition_inventory'
                    """,
                    (source_key, *method_ids),
                ).fetchall()
                for row in step_rows:
                    source_path = row["source_path"] or ""
                    if (
                        source_path.startswith("src/steps/")
                        and row["label"]
                    ):
                        story_scope["relevant_step_expressions"].setdefault(
                            source_path, set()
                        ).add(row["label"])
        note_terms = (
            [
                term
                for term in re.findall(
                    r"[A-Za-z0-9_]{2,}",
                    " ".join(story_scope["target_applications"]).lower(),
                )
                if term not in STOP_WORDS
            ]
            if story_scope
            else terms
        )
        application_notes = []
        if note_terms:
            note_query = " OR ".join(f'"{term}"' for term in dict.fromkeys(note_terms))
            application_notes = connection.execute(
                """
                SELECT note_id AS id, title AS label,
                    'User-provided application details' AS kind,
                    'Provenance: user-provided application knowledge. Not independently verified by OASIS.' ||
                    char(10) || content AS content,
                    'Story Teller · user-provided' AS source_path
                FROM application_notes_search
                WHERE application_notes_search MATCH ?
                    AND application_key = ?
                ORDER BY bm25(application_notes_search, 0.0, 4.0, 1.0)
                LIMIT ?
                """,
                (note_query, APPLICATION_KEY, min(limit, 5)),
            ).fetchall()
            if story_scope:
                module_names = [
                    name.casefold() for name in story_scope["target_applications"]
                ]
                application_notes = [
                    row for row in application_notes
                    if any(
                        name in f"{row['label']} {row['content']}".casefold()
                        for name in module_names
                    )
                ]
        direct = connection.execute(
            """
            SELECT n.*, bm25(knowledge_search, 0.0, 0.0, 4.0, 1.0) AS relevance
            FROM knowledge_search
            JOIN knowledge_nodes n ON n.id = knowledge_search.node_id
            WHERE knowledge_search MATCH ? AND knowledge_search.source_key = ?
            ORDER BY relevance
            LIMIT ?
            """,
            (story_query, source_key, limit),
        ).fetchall()
        semantic, vector_status, semantic_distances = _semantic_candidates(
            connection,
            source_key,
            question,
            limit,
        )
        fused = _fuse_retrieval_rows(direct, semantic, limit=limit)
        selected: list[sqlite3.Row] = [
            row for row, _, _ in fused if is_in_story_scope(row)
        ]
        direct_retrieval = {
            row["id"]: {"retriever": retriever, "score": score}
            for row, score, retriever in fused
            if is_in_story_scope(row)
        }
        navigation_notes = [
            row for row in selected if row["kind"] == "user_provided_navigation"
        ][:1]
        note_terms = [
            term
            for row in [*navigation_notes, *application_notes]
            for term in re.findall(r"[A-Za-z0-9_]{2,}", row["content"].lower())
            if term not in STOP_WORDS
        ]
        note_terms = list(dict.fromkeys(note_terms))[:64]
        framework_from_notes: list[sqlite3.Row] = []
        if note_terms:
            note_query = " OR ".join(f'"{term}"' for term in note_terms)
            framework_from_notes = connection.execute(
                """
                SELECT n.*, bm25(knowledge_search, 0.0, 0.0, 4.0, 1.0) AS relevance
                FROM knowledge_search
                JOIN knowledge_nodes n ON n.id = knowledge_search.node_id
                WHERE knowledge_search MATCH ?
                    AND knowledge_search.source_key = ?
                    AND n.source_path NOT LIKE 'config/application/%'
                ORDER BY relevance
                LIMIT ?
                """,
                (note_query, source_key, min(limit, 6)),
            ).fetchall()
            framework_from_notes = [
                row for row in framework_from_notes if is_in_story_scope(row)
            ]
        selected.extend(framework_from_notes)
        selected.extend(application_notes)
        if story_scope and story_scope["shared_feature_paths"]:
            feature_paths = sorted(story_scope["shared_feature_paths"])
            feature_placeholders = ",".join("?" for _ in feature_paths)
            feature_steps = connection.execute(
                f"""
                SELECT id FROM knowledge_nodes
                WHERE source_key = ? AND kind = 'feature_step'
                    AND source_path IN ({feature_placeholders})
                """,
                (source_key, *feature_paths),
            ).fetchall()
            feature_step_ids = [row["id"] for row in feature_steps]
            if feature_step_ids:
                step_placeholders = ",".join("?" for _ in feature_step_ids)
                step_definitions = connection.execute(
                    f"""
                    SELECT DISTINCT source_id FROM knowledge_edges
                    WHERE source_key = ? AND relation = 'implements'
                        AND target_id IN ({step_placeholders})
                    """,
                    (source_key, *feature_step_ids),
                ).fetchall()
                step_definition_ids = [
                    row["source_id"] for row in step_definitions
                ]
                if step_definition_ids:
                    definition_placeholders = ",".join(
                        "?" for _ in step_definition_ids
                    )
                    definition_rows = connection.execute(
                        f"""
                        SELECT * FROM knowledge_nodes
                        WHERE source_key = ? AND id IN ({definition_placeholders})
                        """,
                        (source_key, *step_definition_ids),
                    ).fetchall()
                    for row in definition_rows:
                        source_path = row["source_path"] or ""
                        if source_path.startswith("src/steps/"):
                            story_scope["relevant_step_expressions"].setdefault(
                                source_path, set()
                            ).add(row["label"])
                    step_paths = sorted({
                        row["source_path"] for row in definition_rows
                        if row["source_path"]
                    })
                    if step_paths:
                        step_path_placeholders = ",".join(
                            "?" for _ in step_paths
                        )
                        step_files = connection.execute(
                            f"""
                            SELECT * FROM knowledge_nodes
                            WHERE source_key = ? AND kind = 'framework_file'
                                AND source_path IN ({step_path_placeholders})
                            """,
                            (source_key, *step_paths),
                        ).fetchall()
                        selected.extend(
                            row for row in step_files if is_in_story_scope(row)
                        )
        relevant_step_expressions = (
            story_scope["relevant_step_expressions"]
            if story_scope
            else {}
        )
        if relevant_step_expressions:
            step_file_paths = sorted(relevant_step_expressions)
            step_file_placeholders = ",".join("?" for _ in step_file_paths)
            step_files = connection.execute(
                f"""
                SELECT * FROM knowledge_nodes
                WHERE source_key = ? AND kind = 'framework_file'
                    AND source_path IN ({step_file_placeholders})
                """,
                (source_key, *step_file_paths),
            ).fetchall()
            for row in step_files:
                if is_in_story_scope(row) and row not in selected:
                    selected.append(row)
                direct_retrieval.setdefault(
                    row["id"],
                    {"retriever": "framework_call_graph", "score": 0.0},
                )
            step_definition_rows = connection.execute(
                f"""
                SELECT source_path, label FROM knowledge_nodes
                WHERE source_key = ? AND kind = 'step_definition_inventory'
                    AND source_path IN ({step_file_placeholders})
                """,
                (source_key, *step_file_paths),
            ).fetchall()
            relevant_definitions = {
                (row["source_path"], row["label"])
                for row in step_definition_rows
                if row["label"] in relevant_step_expressions.get(
                    row["source_path"], set()
                )
            }
            if relevant_definitions:
                feature_rows = connection.execute(
                    f"""
                    SELECT feature.source_path, definition.source_path AS step_path,
                        definition.label AS expression
                    FROM knowledge_edges edge
                    JOIN knowledge_nodes feature
                        ON feature.source_key = edge.source_key
                        AND feature.id = edge.target_id
                        AND feature.kind = 'feature_step'
                    JOIN knowledge_nodes definition
                        ON definition.source_key = edge.source_key
                        AND definition.id = edge.source_id
                        AND definition.kind = 'step_definition'
                    WHERE edge.source_key = ? AND edge.relation = 'implements'
                        AND definition.source_path IN ({step_file_placeholders})
                    """,
                    (source_key, *step_file_paths),
                ).fetchall()
                for row in feature_rows:
                    definition = (row["step_path"], row["expression"])
                    feature_path = row["source_path"] or ""
                    if (
                        definition in relevant_definitions
                        and feature_path
                        and feature_path not in story_scope["shared_feature_paths"]
                    ):
                        story_scope["shared_feature_steps"].setdefault(
                            feature_path, set()
                        ).add(row["expression"])
        direct_ids = [row["id"] for row in [*selected, *framework_from_notes]]
        if direct_ids:
            placeholders = ",".join("?" for _ in direct_ids)
            related_edges = connection.execute(
                f"""
                SELECT source_id, target_id FROM knowledge_edges
                WHERE source_key = ?
                AND (source_id IN ({placeholders}) OR target_id IN ({placeholders}))
                """,
                (source_key, *direct_ids, *direct_ids),
            ).fetchall()
            related_ids = {
                edge["target_id"] if edge["source_id"] in direct_ids else edge["source_id"]
                for edge in related_edges
            } - set(direct_ids)
            if related_ids:
                related_placeholders = ",".join("?" for _ in related_ids)
                related = connection.execute(
                    f"""
                    SELECT * FROM knowledge_nodes
                    WHERE source_key = ? AND id IN ({related_placeholders})
                    ORDER BY CASE kind
                        WHEN 'framework_file' THEN 0
                        WHEN 'page_object' THEN 1
                        WHEN 'step_definition' THEN 2
                        ELSE 3
                    END
                    """,
                    (source_key, *sorted(related_ids)),
                ).fetchall()
                selected.extend(
                    row for row in related if is_in_story_scope(row)
                )
        if story_scope and story_scope["shared_feature_steps"]:
            feature_paths = sorted(story_scope["shared_feature_steps"])
            feature_placeholders = ",".join("?" for _ in feature_paths)
            shared_feature_files = connection.execute(
                f"""
                SELECT * FROM knowledge_nodes
                WHERE source_key = ? AND kind = 'framework_file'
                    AND source_path IN ({feature_placeholders})
                """,
                (source_key, *feature_paths),
            ).fetchall()
            # The renderer below exposes only matched shared step lines from these files.
            selected.extend(shared_feature_files)
        if story_scope:
            relevant_step_expressions = story_scope["relevant_step_expressions"]
            selected = [
                row
                for row in selected
                if not (
                    row["kind"] == "framework_file"
                    and str(row["source_path"] or "").startswith("src/steps/")
                    and row["source_path"] not in relevant_step_expressions
                )
                and not (
                    row["kind"] in {"step_definition", "step_definition_inventory"}
                    and row["label"]
                    not in relevant_step_expressions.get(row["source_path"] or "", set())
                )
            ]
    finally:
        connection.close()

    sections: list[str] = []
    matches: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    remaining = MAX_CONTEXT_CHARS
    for row in selected:
        source = row["source_path"] or row["kind"]
        identity = f"{row['kind']}:{source}:{row['label']}"
        if identity in seen_sources:
            continue
        seen_sources.add(identity)
        body = row["content"].strip()
        context_kind = row["kind"]
        if (
            story_scope
            and row["kind"] == "framework_file"
            and source in story_scope["shared_feature_steps"]
        ):
            expressions = story_scope["shared_feature_steps"][source]
            body = "\n".join(
                line.strip()
                for line in row["content"].splitlines()
                if (match := GHERKIN_STEP_PATTERN.match(line))
                and match.group(1).strip() in expressions
            )
            if not body:
                raise ValueError(
                    f"Indexed shared feature steps could not be resolved in {source}; "
                    "re-index the framework before generation."
                )
            context_kind = "shared_feature_steps"
        elif (
            story_scope
            and row["kind"] == "framework_file"
            and source in story_scope["page_object_sources"]
        ):
            from oasis.framework_analysis import extract_relevant_class_excerpt

            body = extract_relevant_class_excerpt(
                str(root),
                source,
                story_scope["page_object_sources"][source],
                story_scope["required_phrases"],
            )
            context_kind = "framework_excerpt"
        elif (
            story_scope
            and row["kind"] == "framework_file"
            and source in story_scope["relevant_step_expressions"]
        ):
            from oasis.framework_analysis import extract_relevant_step_excerpt

            body = extract_relevant_step_excerpt(
                str(root),
                source,
                story_scope["relevant_step_expressions"][source],
            )
            context_kind = "framework_excerpt"
        context_source = (
            "OASIS application requirements; not framework evidence"
            if source == schema_source
            else source
        )
        section = f"[{context_kind}: {row['label']} | source: {context_source}]\n{body}"
        if len(section) > remaining:
            if not sections and remaining > 200:
                section = section[:remaining] + "\n[truncated]"
            else:
                continue
        sections.append(section)
        remaining -= len(section)
        retrieval = direct_retrieval.get(row["id"])
        if retrieval:
            match = {
                "kind": context_kind,
                "label": row["label"],
                "source": source,
                **retrieval,
            }
            if row["id"] in semantic_distances:
                match["semanticDistance"] = semantic_distances[row["id"]]
        else:
            match = {
                "kind": context_kind,
                "label": row["label"],
                "source": source,
                "retriever": (
                    "application_knowledge"
                    if row["kind"] == "User-provided application details"
                    else "graph_or_keyword_expansion"
                ),
            }
        matches.append(match)
        if remaining <= 0:
            break
    context = "\n\n".join(sections)
    if not context:
        context = (
            "No matching evidence was found in the indexed framework. Do not invent "
            "page objects, selectors, steps, fixtures, application behavior, or URLs."
        )
    return {
        "context": context,
        "matches": matches,
        "retrievalMode": (
            "hybrid" if vector_status.get("querySucceeded") else "lexical_graph"
        ),
        "vectorSearch": vector_status,
    }
