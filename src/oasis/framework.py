from __future__ import annotations

import ast
import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

START_MARKER = "# <oasis-generated>"
END_MARKER = "# </oasis-generated>"
FEATURE_START_MARKER = "# <oasis-generated>"
FEATURE_END_MARKER = "# </oasis-generated>"
STEP_DEFINITION_PATTERN = re.compile(
    r"\b(?:Given|When|Then)\s*\(\s*(?P<quote>['\"`])"
    r"(?P<expression>(?:\\.|(?!(?P=quote))[\s\S])*)(?P=quote)"
)
GHERKIN_STEP_PATTERN = re.compile(r"^\s*(?:Given|When|Then|And|But)\s+(.+?)\s*$")


def resolve_framework_directory(value: str) -> Path:
    directory = Path(value).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise ValueError(f"Framework path is not a directory: {directory}")
    return directory


def resolve_framework_file(root: Path, relative_path: str, *, must_exist: bool = False) -> Path:
    candidate = Path(relative_path)
    if candidate.is_absolute():
        raise ValueError("Artifact paths must be relative to the framework directory.")
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise ValueError("Artifact path must stay inside the framework directory.")
    if must_exist and not resolved.exists():
        raise ValueError(f"Artifact path does not exist: {relative_path}")
    return resolved


def framework_report_artifacts(
    root: Path,
    started_at: str,
    finished_at: str,
    previous: dict[str, tuple[int, int]] | None = None,
) -> list[dict[str, str]]:
    reports = root / "reports"
    if reports.is_symlink() or not reports.is_dir():
        return []
    try:
        started = datetime.fromisoformat(started_at).timestamp()
        finished = datetime.fromisoformat(finished_at).timestamp()
    except (TypeError, ValueError):
        return []

    artifacts = []
    for path in sorted(reports.iterdir()):
        if path.is_symlink() or not path.is_file():
            continue
        suffix = path.suffix.casefold()
        if suffix not in {".html", ".json"}:
            continue
        relative_path = path.relative_to(root).as_posix()
        stat = path.stat()
        if previous is None:
            is_current = started <= stat.st_mtime <= finished + 1
        else:
            is_current = previous.get(relative_path) != (stat.st_mtime_ns, stat.st_size)
        if is_current:
            artifacts.append({"path": relative_path, "format": suffix[1:]})
    return artifacts


def framework_report_snapshot(root: Path) -> dict[str, tuple[int, int]]:
    reports = root / "reports"
    if reports.is_symlink() or not reports.is_dir():
        return {}

    snapshot = {}
    for path in sorted(reports.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix.casefold() not in {".html", ".json"}:
            continue
        stat = path.stat()
        snapshot[path.relative_to(root).as_posix()] = (stat.st_mtime_ns, stat.st_size)
    return snapshot


def resolve_framework_report(root: Path, relative_path: str) -> Path:
    report_path = PurePosixPath(relative_path.replace("\\", "/"))
    if (
        report_path.is_absolute()
        or len(report_path.parts) != 2
        or report_path.parts[0] != "reports"
        or any(part in {".", ".."} for part in report_path.parts)
    ):
        raise ValueError("Report paths must identify a file directly inside reports/.")

    reports = root / "reports"
    path = reports / report_path.parts[1]
    if reports.is_symlink() or not reports.is_dir():
        raise ValueError("Framework reports must be stored in a regular reports/ directory.")
    if path.is_symlink() or not path.is_file() or path.suffix.casefold() not in {".html", ".json"}:
        raise ValueError("Framework report must be a regular HTML or JSON file.")
    return path


def slug(value: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", value.lower())).strip("-")


def framework_artifact_type(root: Path) -> str:
    package_manifest = root / "package.json"
    if not package_manifest.is_file() or package_manifest.is_symlink():
        return "pytest"
    try:
        package = json.loads(package_manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Unable to read framework package.json: {error}") from error
    if not isinstance(package, dict):
        raise ValueError("Framework package.json must contain a JSON object.")
    dependencies = package.get("dependencies", {})
    dev_dependencies = package.get("devDependencies", {})
    if not isinstance(dependencies, dict) or not isinstance(dev_dependencies, dict):
        raise ValueError("Framework package.json dependencies must be JSON objects.")
    dependencies = {
        **dependencies,
        **dev_dependencies,
    }
    if "@cucumber/cucumber" in dependencies and "playwright" in dependencies:
        return "playwright-cucumber"
    return "pytest"


def _feature_directory(root: Path) -> str:
    directory = root / "features"
    feature_files = [
        path for path in directory.glob("*.feature")
        if path.is_file() and not path.is_symlink()
    ] if directory.is_dir() and not directory.is_symlink() else []
    if not feature_files:
        raise ValueError(
            "Unable to derive the feature-file convention: no existing feature files were found."
        )
    if any(
        not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", path.stem)
        for path in feature_files
    ):
        raise ValueError(
            "Unable to derive the feature-file convention: existing feature names "
            "do not use lowercase kebab-case."
        )
    return "features"


def default_artifact_path(
    root: Path,
    story: dict[str, Any],
    application_context: dict[str, Any] | None = None,
) -> str:
    if framework_artifact_type(root) == "playwright-cucumber":
        target_application = (
            application_context.get("targetApplication")
            if isinstance(application_context, dict)
            else None
        )
        feature_name = (
            target_application
            if isinstance(target_application, str) and target_application.strip()
            else str(story["title"])
        )
        return f"{_feature_directory(root)}/{slug(feature_name)}.feature"
    basename = f"{slug(str(story['id']))}-{slug(str(story['title']))}"
    return f"tests/oasis/{basename}_test.py"


def framework_step_definitions(root: Path) -> set[str]:
    steps_root = root / "src" / "steps"
    definitions: set[str] = set()
    if not steps_root.is_dir() or steps_root.is_symlink():
        return definitions
    for path in steps_root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.suffix.casefold() not in {".ts", ".js", ".mjs", ".cjs"}:
            continue
        if path.stat().st_size > 256 * 1024:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        definitions.update(
            match.group("expression").strip()
            for match in STEP_DEFINITION_PATTERN.finditer(text)
        )
    return definitions


def model_feature_file(
    content: str,
    root: Path,
    *,
    additional_definitions: set[str] | None = None,
    allow_undefined_steps: bool = False,
    wrap_generated: bool = True,
) -> str:
    source = content.strip()
    if source.startswith("```"):
        source = re.sub(r"^```(?:gherkin|feature)?\s*|\s*```$", "", source, flags=re.IGNORECASE).strip()
    if len(source) > 64 * 1024:
        raise ValueError("Configured model returned a Gherkin artifact larger than 64 KiB.")
    lines = source.splitlines()
    if not any(re.match(r"^\s*Feature:\s*\S", line) for line in lines):
        raise ValueError("Configured model must return a Gherkin Feature.")
    if not any(re.match(r"^\s*Scenario(?: Outline)?:\s*\S", line) for line in lines):
        raise ValueError("Configured model must return at least one Gherkin Scenario.")
    steps = [
        match.group(1).strip()
        for line in lines
        if (match := GHERKIN_STEP_PATTERN.match(line))
    ]
    if not steps:
        raise ValueError("Configured model must return at least one Gherkin step.")
    from oasis.generation_validation import validate_gherkin_and_typescript

    validate_gherkin_and_typescript(
        framework_path=root,
        feature_content=source,
        definitions=[],
    )
    known_steps = framework_step_definitions(root) | (additional_definitions or set())
    unknown_steps = sorted(set(steps) - known_steps)
    if unknown_steps and not allow_undefined_steps:
        raise ValueError(
            "Generated Gherkin uses steps with no matching framework definitions: "
            + ", ".join(unknown_steps)
        )
    if not wrap_generated:
        return f"{source}\n"
    return f"{FEATURE_START_MARKER}\n{source}\n{FEATURE_END_MARKER}\n"


def replace_generated_feature_block(existing: str, generated: str) -> str:
    start = existing.find(FEATURE_START_MARKER)
    end = existing.find(FEATURE_END_MARKER)
    if start < 0 or end < start:
        raise ValueError(
            "Feature is missing a valid OASIS-generated section; no changes were made."
        )
    end += len(FEATURE_END_MARKER)
    return existing[:start] + generated.rstrip("\n") + existing[end:]


def generated_block(story: dict[str, Any]) -> str:
    test_name = slug(f"{story['id']}-{story['title']}").replace("-", "_")
    lines = [
        START_MARKER,
        f"def test_{test_name}():",
        '    pytest.skip("Scaffold: connect this scenario to the framework fixtures and assertions.")',
    ]
    for criterion in story["acceptanceCriteria"]:
        safe_criterion = " ".join(str(criterion).split()).replace("\n", " ")
        lines.append(f"    # TODO: automate acceptance criterion: {safe_criterion}")
    lines.append(END_MARKER)
    return "\n".join(lines)


def new_test_file(story: dict[str, Any]) -> str:
    return f"import pytest\n\n{generated_block(story)}\n"


def model_test_file(content: str) -> str:
    source = content.strip()
    if source.startswith("```"):
        source = re.sub(r"^```(?:python)?\s*|\s*```$", "", source, flags=re.IGNORECASE).strip()
    try:
        parsed = ast.parse(source)
    except SyntaxError as error:
        raise ValueError(f"Configured model returned invalid Python: {error.msg}") from error

    if not parsed.body or any(
        not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        or not node.name.startswith("test_")
        for node in parsed.body
    ):
        raise ValueError("Configured model must return only pytest functions named test_*.")
    return f"import pytest\n\n{START_MARKER}\n{source}\n{END_MARKER}\n"


def replace_generated_block(existing: str, story: dict[str, Any]) -> str:
    start = existing.find(START_MARKER)
    end = existing.find(END_MARKER)
    if start < 0 or end < start:
        raise ValueError("Artifact is missing a valid OASIS-generated section; no changes were made.")
    end += len(END_MARKER)
    return existing[:start] + generated_block(story) + existing[end:]
