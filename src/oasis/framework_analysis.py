from __future__ import annotations

import re
import posixpath
from collections import Counter
from pathlib import Path
from typing import Any

from oasis.framework import (
    GHERKIN_STEP_PATTERN,
    resolve_framework_directory,
    resolve_framework_file,
)
from oasis.knowledge import framework_source_paths

CLASS_PATTERN = re.compile(r"\bclass\s+([A-Za-z_$][\w$]*)")
METHOD_PATTERN = re.compile(
    r"^\s*(?:(?:public|private|protected|static|async|override|readonly|abstract)\s+)*"
    r"(?:get\s+|set\s+)?([A-Za-z_$][\w$]*)\s*(?:<[^>\n]+>)?\s*\("
)
STEP_PATTERN = re.compile(
    r"\b(?:Given|When|Then)\s*\(\s*(['\"`])([^'\"`]+)\1",
)
IMPORT_PATTERN = re.compile(
    r"""import\s*\{\s*([^}]+)\s*\}\s*from\s*['"]([^'"]+)['"]""",
)
PAGE_CALL_PATTERN = re.compile(
    r"\bnew\s+([A-Za-z_$][\w$]*)\s*\(",
)
MEMBER_CALL_PATTERN = re.compile(r"\.\s*([A-Za-z_$][\w$]*)\s*\(")
THIS_CALL_PATTERN = re.compile(r"\bthis\s*\.\s*([A-Za-z_$][\w$]*)\s*\(")
FUNCTION_PATTERN = re.compile(
    r"^\s*(?:(?:export|default|async|declare)\s+)*function\s+([A-Za-z_$][\w$]*)\s*\(",
    re.MULTILINE,
)
HOOK_PATTERN = re.compile(r"\b(Before|After|BeforeAll|AfterAll)\s*\(")
FUNCTION_CALL_PATTERN = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")
CONTEXT_SOURCE_PATTERN = re.compile(r"\|\s*source:\s*([^\]\r\n]+)")
FEATURE_DECLARATION_PATTERN = re.compile(r"^\s*Feature:\s*(.+?)\s*$")
SCENARIO_DECLARATION_PATTERN = re.compile(
    r"^\s*(Scenario Outline|Scenario Template|Scenario):\s*(.+?)\s*$"
)
FEATURE_TAG_PATTERN = re.compile(r"^\s*((?:@[\w.-]+\s*)+)$")
FEATURE_STEP_LINE_PATTERN = re.compile(r"^\s*(Given|When|Then|And|But)\s+(.+?)\s*$")
MAX_INVENTORY_SYMBOLS = 3000


def validate_framework_context(
    framework_context: str,
    inventory: dict[str, Any],
    *,
    expected_paths: set[str] | None = None,
) -> set[str]:
    available_paths = set(inventory["files"])
    cited_paths = {
        Path(match.group(1).strip().replace("\\", "/")).as_posix()
        for match in CONTEXT_SOURCE_PATTERN.finditer(framework_context)
    }
    valid_paths = cited_paths & available_paths
    if expected_paths is not None:
        valid_paths &= expected_paths
    if not valid_paths:
        raise ValueError(
            "Framework context does not cite any allowlisted source file from the selected "
            "framework; no model request was made."
        )
    return valid_paths


def _mask_comments_and_strings(source: str) -> str:
    output = list(source)
    index = 0
    state = "code"
    while index < len(source):
        char = source[index]
        next_char = source[index + 1] if index + 1 < len(source) else ""
        if state == "code":
            if char == "/" and next_char == "/":
                output[index] = output[index + 1] = " "
                index += 2
                state = "line_comment"
                continue
            if char == "/" and next_char == "*":
                output[index] = output[index + 1] = " "
                index += 2
                state = "block_comment"
                continue
            if char in {"'", '"', "`"}:
                output[index] = " "
                state = char
        elif state == "line_comment":
            if char == "\n":
                state = "code"
            else:
                output[index] = " "
        elif state == "block_comment":
            if char == "*" and next_char == "/":
                output[index] = output[index + 1] = " "
                index += 2
                state = "code"
                continue
            if char != "\n":
                output[index] = " "
        else:
            if char == "\\":
                output[index] = " "
                if index + 1 < len(source) and source[index + 1] != "\n":
                    output[index + 1] = " "
                index += 2
                continue
            if char == state:
                output[index] = " "
                state = "code"
            elif char != "\n":
                output[index] = " "
        index += 1
    return "".join(output)


def _matching_delimiter(source: str, opening_index: int, opening: str, closing: str) -> int | None:
    depth = 0
    for index in range(opening_index, len(source)):
        if source[index] == opening:
            depth += 1
        elif source[index] == closing:
            depth -= 1
            if depth == 0:
                return index
    return None


def _class_records(relative_path: str, source: str) -> tuple[list[dict[str, Any]], list[str]]:
    masked = _mask_comments_and_strings(source)
    classes: list[dict[str, Any]] = []
    errors: list[str] = []
    for match in CLASS_PATTERN.finditer(masked):
        opening = masked.find("{", match.end())
        if opening < 0:
            errors.append(f"{relative_path}: class {match.group(1)} has no body.")
            continue
        closing = _matching_delimiter(masked, opening, "{", "}")
        if closing is None:
            errors.append(f"{relative_path}: class {match.group(1)} has an unclosed body.")
            continue

        class_name = match.group(1)
        body = masked[opening + 1:closing]
        methods: list[dict[str, Any]] = []
        depth = 0
        line_offset = opening + 1
        for line in body.splitlines(keepends=True):
            if depth == 0:
                method_match = METHOD_PATTERN.match(line)
                if method_match:
                    name = method_match.group(1)
                    line_number = masked.count("\n", 0, line_offset) + 1
                    parameters_open = masked.find("(", line_offset + method_match.start(1))
                    parameters_close = (
                        _matching_delimiter(masked, parameters_open, "(", ")")
                        if parameters_open >= 0
                        else None
                    )
                    method_body = ""
                    if parameters_close is not None:
                        body_open = masked.find("{", parameters_close + 1, closing)
                        signature_end = masked.find(";", parameters_close + 1, closing)
                        if body_open >= 0 and (
                            signature_end < 0 or body_open < signature_end
                        ):
                            body_close = _matching_delimiter(masked, body_open, "{", "}")
                            if body_close is None:
                                errors.append(
                                    f"{relative_path}:{line_number}: method {name} has an unclosed body."
                                )
                            else:
                                method_body = masked[body_open + 1:body_close]
                    methods.append({
                        "name": name,
                        "line": line_number,
                        "body": method_body,
                    })
            depth += line.count("{") - line.count("}")
            line_offset += len(line)
        classes.append({
            "name": class_name,
            "path": relative_path,
            "line": masked.count("\n", 0, match.start()) + 1,
            "methods": methods,
        })
    return classes, errors


def extract_relevant_class_excerpt(
    framework_path: str,
    relative_path: str,
    class_name: str,
    required_phrases: list[str],
) -> str:
    root = resolve_framework_directory(framework_path)
    target = resolve_framework_file(root, relative_path, must_exist=True)
    source = target.read_text(encoding="utf-8", errors="replace")
    masked = _mask_comments_and_strings(source)
    class_match = next(
        (
            match for match in CLASS_PATTERN.finditer(masked)
            if match.group(1) == class_name
        ),
        None,
    )
    if class_match is None:
        raise ValueError(
            f"Unable to extract story-relevant methods: class {class_name} "
            f"was not found in {relative_path}."
        )
    class_open = masked.find("{", class_match.end())
    class_close = (
        _matching_delimiter(masked, class_open, "{", "}")
        if class_open >= 0
        else None
    )
    classes, errors = _class_records(relative_path, source)
    class_record = next(
        (record for record in classes if record["name"] == class_name),
        None,
    )
    if class_close is None or class_record is None or errors:
        details = "; ".join(errors[:3]) if errors else "class body is incomplete"
        raise ValueError(
            f"Unable to extract story-relevant methods from {relative_path}: {details}."
        )

    methods = class_record["methods"]
    compact_phrases = [
        "".join(re.findall(r"[A-Za-z0-9]+", phrase)).casefold()
        for phrase in required_phrases
    ]
    selected_methods = [
        method
        for method in methods
        if method["name"].casefold() in {"constructor", "open"}
        or any(
            phrase and phrase in method["name"].casefold()
            for phrase in compact_phrases
        )
    ]
    if not selected_methods:
        raise ValueError(
            f"No story-relevant methods could be identified in {relative_path}."
        )

    line_offsets = [0]
    line_offsets.extend(
        match.end()
        for match in re.finditer(r"\n", source)
    )
    method_snippets: list[str] = []
    for method in selected_methods:
        start = line_offsets[method["line"] - 1]
        next_method = next(
            (
                candidate for candidate in methods
                if candidate["line"] > method["line"]
            ),
            None,
        )
        end = (
            line_offsets[next_method["line"] - 1]
            if next_method
            else class_close
        )
        method_snippets.append(source[start:end].rstrip())

    first_method_start = line_offsets[methods[0]["line"] - 1]
    class_prefix = source[:first_method_start]
    return (
        class_prefix.rstrip()
        + "\n"
        + "\n\n".join(method_snippets)
        + "\n}"
    )


def extract_relevant_step_excerpt(
    framework_path: str,
    relative_path: str,
    expressions: set[str],
) -> str:
    root = resolve_framework_directory(framework_path)
    target = resolve_framework_file(root, relative_path, must_exist=True)
    source = target.read_text(encoding="utf-8", errors="replace")
    masked = _mask_comments_and_strings(source)
    snippets: list[str] = []
    found: set[str] = set()
    for match in STEP_PATTERN.finditer(source):
        expression = match.group(2).strip()
        if expression not in expressions:
            continue
        opening = masked.find("{", match.end())
        closing = (
            _matching_delimiter(masked, opening, "{", "}")
            if opening >= 0
            else None
        )
        if closing is None:
            raise ValueError(
                f"Unable to extract Cucumber step {expression!r} from {relative_path}."
            )
        start = source.rfind("\n", 0, match.start()) + 1
        end = closing + 1
        while end < len(source) and source[end] in " \t":
            end += 1
        if end < len(source) and source[end] == ")":
            end += 1
            while end < len(source) and source[end] in " \t":
                end += 1
        if end < len(source) and source[end] == ";":
            end += 1
        snippets.append(source[start:end].strip())
        found.add(expression)

    missing = expressions - found
    if missing:
        raise ValueError(
            f"Unable to extract relevant Cucumber steps from {relative_path}: "
            + ", ".join(sorted(missing))
        )

    selected_source = "\n\n".join(snippets)
    imports: list[str] = []
    for match in IMPORT_PATTERN.finditer(source):
        names, _ = match.groups()
        imported_names = [
            re.split(r"\s+as\s+", item.strip())[-1]
            for item in names.split(",")
            if item.strip()
        ]
        if any(
            re.search(rf"\b{re.escape(name)}\b", selected_source)
            for name in imported_names
        ):
            imports.append(match.group(0))
    return "\n".join([*imports, selected_source]).strip()


def _function_records(relative_path: str, source: str) -> tuple[list[dict[str, Any]], list[str]]:
    masked = _mask_comments_and_strings(source)
    functions: list[dict[str, Any]] = []
    errors: list[str] = []
    depth = 0
    line_offset = 0
    for line in masked.splitlines(keepends=True):
        if depth == 0:
            match = FUNCTION_PATTERN.match(line)
            if match:
                name = match.group(1)
                parameters_open = masked.find("(", line_offset + match.start(1))
                parameters_close = (
                    _matching_delimiter(masked, parameters_open, "(", ")")
                    if parameters_open >= 0
                    else None
                )
                if parameters_close is None:
                    errors.append(
                        f"{relative_path}:{masked.count(chr(10), 0, line_offset) + 1}: "
                        f"function {name} has unbalanced parameters."
                    )
                else:
                    body_open = masked.find("{", parameters_close + 1)
                    signature_end = masked.find(";", parameters_close + 1)
                    if body_open >= 0 and (signature_end < 0 or body_open < signature_end):
                        body_close = _matching_delimiter(masked, body_open, "{", "}")
                        if body_close is None:
                            errors.append(f"{relative_path}: function {name} has an unclosed body.")
                        else:
                            functions.append({
                                "name": name,
                                "path": relative_path,
                                "line": masked.count("\n", 0, line_offset) + 1,
                                "body": masked[body_open + 1:body_close],
                            })
        depth += line.count("{") - line.count("}")
        line_offset += len(line)
    return functions, errors


def _resolve_imports(relative_path: str, source: str) -> dict[str, str]:
    imports: dict[str, str] = {}
    source_directory = Path(relative_path).parent
    for match in IMPORT_PATTERN.finditer(source):
        names, module_path = match.groups()
        if not module_path.startswith("."):
            continue
        target = posixpath.normpath((source_directory / module_path).as_posix())
        if target.endswith(".js"):
            target = target[:-3] + ".ts"
        elif not Path(target).suffix:
            target += ".ts"
        for imported in names.split(","):
            parts = re.split(r"\s+as\s+", imported.strip())
            if parts and re.fullmatch(r"[A-Za-z_$][\w$]*", parts[-1]):
                imports[parts[-1]] = target
    return imports


def _step_records(relative_path: str, source: str, masked: str) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    for match in STEP_PATTERN.finditer(source):
        line_number = source.count("\n", 0, match.start()) + 1
        opening = masked.find("{", match.end())
        if opening < 0:
            errors.append(f"{relative_path}:{line_number}: step body could not be located.")
            continue
        closing = _matching_delimiter(masked, opening, "{", "}")
        if closing is None:
            errors.append(f"{relative_path}:{line_number}: step body has an unclosed block.")
            continue
        records.append({
            "expression": match.group(2).strip(),
            "path": relative_path,
            "line": line_number,
            "body": masked[opening + 1:closing],
        })
    return records, errors


def _feature_step_records(sources: dict[str, str]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for relative_path, source in sources.items():
        if Path(relative_path).suffix.casefold() != ".feature":
            continue
        for line_number, line in enumerate(source.splitlines(), start=1):
            match = GHERKIN_STEP_PATTERN.match(line)
            if match:
                records.append({
                    "expression": match.group(1).strip(),
                    "path": relative_path,
                    "line": line_number,
                })
    return records


def _feature_records(sources: dict[str, str]) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for relative_path, source in sources.items():
        if Path(relative_path).suffix.casefold() != ".feature":
            continue
        feature: dict[str, Any] | None = None
        scenario: dict[str, Any] | None = None
        pending_tags: list[str] = []
        background_steps: list[dict[str, Any]] = []
        in_background = False
        for line_number, line in enumerate(source.splitlines(), start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            tag_match = FEATURE_TAG_PATTERN.match(line)
            if tag_match:
                pending_tags.extend(re.findall(r"@[\w.-]+", tag_match.group(1)))
                continue
            feature_match = FEATURE_DECLARATION_PATTERN.match(line)
            if feature_match:
                feature = {
                    "name": feature_match.group(1),
                    "path": relative_path,
                    "line": line_number,
                    "tags": pending_tags,
                    "scenarios": [],
                    "backgroundSteps": background_steps,
                }
                features.append(feature)
                pending_tags = []
                scenario = None
                in_background = False
                continue
            if feature is None:
                continue
            scenario_match = SCENARIO_DECLARATION_PATTERN.match(line)
            if scenario_match:
                scenario = {
                    "name": scenario_match.group(2),
                    "kind": scenario_match.group(1),
                    "line": line_number,
                    "tags": pending_tags,
                    "steps": [],
                }
                feature["scenarios"].append(scenario)
                pending_tags = []
                in_background = False
                continue
            if re.match(r"^\s*Background:\s*.*$", line):
                scenario = None
                in_background = True
                continue
            if re.match(r"^\s*Rule:\s*.*$", line):
                scenario = None
                in_background = False
                continue
            step_match = FEATURE_STEP_LINE_PATTERN.match(line)
            if step_match:
                step = {
                    "keyword": step_match.group(1),
                    "expression": step_match.group(2).strip(),
                    "line": line_number,
                }
                if scenario is not None:
                    scenario["steps"].append(step)
                elif in_background:
                    background_steps.append(step)
                    if feature is not None:
                        feature["backgroundSteps"] = background_steps
    for feature in features:
        background_steps = feature["backgroundSteps"]
        for scenario in feature["scenarios"]:
            scenario["steps"] = background_steps + scenario["steps"]
    return features


def _duplicate_values(values: list[str]) -> list[str]:
    counts = Counter(values)
    return sorted(value for value, count in counts.items() if count > 1)


def _constructed_method_calls(body: str) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    for constructor in PAGE_CALL_PATTERN.finditer(body):
        class_name = constructor.group(1)
        opening = body.find("(", constructor.start())
        closing = (
            _matching_delimiter(body, opening, "(", ")")
            if opening >= 0
            else None
        )
        if closing is None:
            continue
        call = re.match(r"\s*\.\s*([A-Za-z_$][\w$]*)\s*\(", body[closing + 1:])
        if call:
            calls.append((class_name, call.group(1)))
    return calls


def analyze_framework(framework_path: str) -> dict[str, Any]:
    root = resolve_framework_directory(framework_path)
    paths = framework_source_paths(str(root))
    sources: dict[str, str] = {}
    for relative_path in paths:
        target = resolve_framework_file(root, relative_path, must_exist=True)
        if target.stat().st_size > 256 * 1024:
            continue
        sources[relative_path] = target.read_text(encoding="utf-8", errors="replace")
    if not sources:
        raise ValueError(
            "Framework analysis found no allowlisted feature or TypeScript source files. "
            "OASIS will not infer framework conventions."
        )

    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    hooks: list[dict[str, Any]] = []
    imports_by_path: dict[str, dict[str, str]] = {}
    errors: list[str] = []
    for relative_path, source in sources.items():
        classes_in_file, class_errors = _class_records(relative_path, source)
        classes.extend(classes_in_file)
        errors.extend(class_errors)
        functions_in_file, function_errors = _function_records(relative_path, source)
        functions.extend(functions_in_file)
        errors.extend(function_errors)
        masked = _mask_comments_and_strings(source)
        steps_in_file, step_errors = _step_records(relative_path, source, masked)
        steps.extend(steps_in_file)
        errors.extend(step_errors)
        for hook in HOOK_PATTERN.finditer(masked):
            opening = masked.find("{", hook.end())
            closing = (
                _matching_delimiter(masked, opening, "{", "}")
                if opening >= 0
                else None
            )
            line_number = masked.count("\n", 0, hook.start()) + 1
            if closing is None:
                errors.append(
                    f"{relative_path}:{line_number}: {hook.group(1)} hook body could not be parsed."
                )
            else:
                hooks.append({
                    "name": hook.group(1),
                    "path": relative_path,
                    "line": line_number,
                    "body": masked[opening + 1:closing],
                })
        imports_by_path[relative_path] = _resolve_imports(relative_path, source)

    methods = [
        {
            "class": class_record["name"],
            "name": method["name"],
            "path": class_record["path"],
            "line": method["line"],
        }
        for class_record in classes
        for method in class_record["methods"]
    ]
    method_index: dict[str, list[dict[str, Any]]] = {}
    for method in methods:
        method_index.setdefault(method["name"], []).append(method)
    class_index: dict[str, list[dict[str, Any]]] = {}
    for class_record in classes:
        class_index.setdefault(class_record["name"], []).append(class_record)
    function_index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for function in functions:
        function_index.setdefault((function["path"], function["name"]), []).append(function)

    call_hierarchy: list[dict[str, str]] = []
    unresolved_calls: list[dict[str, str]] = []
    feature_coverage: list[dict[str, str]] = []
    features = _feature_records(sources)
    step_definition_index: dict[str, list[dict[str, Any]]] = {}
    for step in steps:
        step_definition_index.setdefault(step["expression"], []).append(step)
    for feature_step in _feature_step_records(sources):
        definitions = step_definition_index.get(feature_step["expression"], [])
        if len(definitions) == 1:
            definition = definitions[0]
            feature_coverage.append({
                "expression": feature_step["expression"],
                "feature": f'{feature_step["path"]}:{feature_step["line"]}',
                "definition": f'{definition["path"]}:{definition["line"]}',
            })
            call_hierarchy.append({
                "from": f'Feature step {feature_step["expression"]} '
                f'[{feature_step["path"]}:{feature_step["line"]}]',
                "to": f'Cucumber definition [{definition["path"]}:{definition["line"]}]',
            })
        elif not definitions:
            unresolved_calls.append({
                "from": f'{feature_step["path"]}:{feature_step["line"]}',
                "target": feature_step["expression"],
                "reason": "feature step has no matching Cucumber definition",
            })
        else:
            unresolved_calls.append({
                "from": f'{feature_step["path"]}:{feature_step["line"]}',
                "target": feature_step["expression"],
                "reason": "feature step matches multiple Cucumber definitions",
            })
    for step in steps:
        imports = imports_by_path[step["path"]]
        body = step["body"]
        for class_name, target_method in _constructed_method_calls(body):
            target_class = next(
                (record for record in class_index.get(class_name, [])
                 if record["path"] == imports.get(class_name)),
                None,
            )
            if target_class is None:
                unresolved_calls.append({
                    "from": f'{step["path"]}:{step["line"]}',
                    "target": f"{class_name}.{target_method}",
                    "reason": "class is not resolved through a local import",
                })
                continue
            if target_method not in {method["name"] for method in target_class["methods"]}:
                unresolved_calls.append({
                    "from": f'{step["path"]}:{step["line"]}',
                    "target": f"{class_name}.{target_method}",
                    "reason": "method is not declared on the imported class",
                })
                continue
            call_hierarchy.append({
                "from": f'{step["expression"]} [{step["path"]}:{step["line"]}]',
                "to": f"{class_name}.{target_method} [{target_class['path']}]",
            })
        for imported_name, imported_path in imports.items():
            if not FUNCTION_CALL_PATTERN.search(body):
                continue
            if re.search(rf"\b{re.escape(imported_name)}\s*\(", body):
                if function_index.get((imported_path, imported_name)):
                    call_hierarchy.append({
                        "from": f'{step["expression"]} [{step["path"]}:{step["line"]}]',
                        "to": f"{imported_name}() [{imported_path}]",
                    })

    for hook in hooks:
        imports = imports_by_path[hook["path"]]
        for imported_name, imported_path in imports.items():
            if re.search(rf"\b{re.escape(imported_name)}\s*\(", hook["body"]):
                if function_index.get((imported_path, imported_name)):
                    call_hierarchy.append({
                        "from": f'{hook["name"]} hook [{hook["path"]}:{hook["line"]}]',
                        "to": f"{imported_name}() [{imported_path}]",
                    })

    for class_record in classes:
        method_names = {method["name"] for method in class_record["methods"]}
        for method in class_record["methods"]:
            for call in THIS_CALL_PATTERN.finditer(method["body"]):
                target_method = call.group(1)
                if target_method in method_names:
                    call_hierarchy.append({
                        "from": f'{class_record["name"]}.{method["name"]} [{class_record["path"]}]',
                        "to": f'{class_record["name"]}.{target_method} [{class_record["path"]}]',
                    })
            for imported_name, imported_path in imports_by_path[class_record["path"]].items():
                if re.search(rf"\b{re.escape(imported_name)}\s*\(", method["body"]):
                    if function_index.get((imported_path, imported_name)):
                        call_hierarchy.append({
                            "from": f'{class_record["name"]}.{method["name"]} [{class_record["path"]}]',
                            "to": f"{imported_name}() [{imported_path}]",
                        })

    for function in functions:
        imports = imports_by_path[function["path"]]
        for imported_name, imported_path in imports.items():
            if re.search(rf"\b{re.escape(imported_name)}\s*\(", function["body"]):
                if function_index.get((imported_path, imported_name)):
                    call_hierarchy.append({
                        "from": f'{function["name"]}() [{function["path"]}]',
                        "to": f"{imported_name}() [{imported_path}]",
                    })

    duplicate_methods = [
        {
            "class": class_name,
            "method": method_name,
            "paths": sorted({item["path"] for item in entries}),
        }
        for (class_name, method_name), entries in _group_methods(methods).items()
        if len(entries) > 1
    ]
    duplicate_classes = _duplicate_values([record["name"] for record in classes])
    duplicate_functions = [
        {
            "name": name,
            "path": path,
        }
        for path, name in sorted(
            (path, name)
            for (path, name), entries in _group_functions(functions).items()
            if len(entries) > 1
        )
    ]
    step_expressions = [step["expression"] for step in steps]
    duplicate_steps = _duplicate_values(step_expressions)
    symbol_count = len(classes) + len(methods) + len(functions) + len(steps)
    if symbol_count > MAX_INVENTORY_SYMBOLS:
        raise ValueError(
            f"Framework inventory contains {symbol_count} symbols; narrow the selected framework "
            f"or source scope below {MAX_INVENTORY_SYMBOLS} symbols."
        )

    return {
        "frameworkPath": str(root),
        "files": sorted(sources),
        "classes": [
            {
                "name": record["name"],
                "path": record["path"],
                "line": record["line"],
                "methods": [method["name"] for method in record["methods"]],
            }
            for record in classes
        ],
        "methods": methods,
        "functions": [
            {key: value for key, value in function.items() if key != "body"}
            for function in functions
        ],
        "stepDefinitions": [
            {key: value for key, value in step.items() if key != "body"}
            for step in steps
        ],
        "hooks": [
            {key: value for key, value in hook.items() if key != "body"}
            for hook in hooks
        ],
        "features": features,
        "callHierarchy": call_hierarchy,
        "featureCoverage": feature_coverage,
        "duplicateClasses": duplicate_classes,
        "duplicateFunctions": duplicate_functions,
        "duplicateMethods": duplicate_methods,
        "duplicateSteps": duplicate_steps,
        "unresolvedCalls": unresolved_calls,
        "analysisErrors": errors,
        "analysisComplete": not errors,
    }


def _group_methods(methods: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for method in methods:
        groups.setdefault((method["class"], method["name"]), []).append(method)
    return groups


def _group_functions(
    functions: list[dict[str, Any]],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for function in functions:
        groups.setdefault((function["path"], function["name"]), []).append(function)
    return groups


def validate_proposed_artifacts(
    framework_path: str,
    artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    root = resolve_framework_directory(framework_path)
    inventory = analyze_framework(str(root))
    if not inventory["analysisComplete"]:
        raise ValueError(
            "Framework analysis is incomplete; no artifacts were staged. "
            + "; ".join(inventory["analysisErrors"][:5])
        )

    existing_classes: dict[str, dict[str, Any]] = {
        record["name"]: record for record in inventory["classes"]
    }
    if inventory["duplicateClasses"]:
        raise ValueError(
            "Framework analysis found duplicate class declarations; resolve these before "
            "generation: " + ", ".join(inventory["duplicateClasses"][:8])
        )
    existing_steps: dict[str, set[str]] = {}
    for step in inventory["stepDefinitions"]:
        existing_steps.setdefault(step["expression"], set()).add(step["path"])
    existing_classes_by_path: dict[str, set[str]] = {}
    existing_methods_by_path: dict[str, dict[str, set[str]]] = {}
    for class_record in inventory["classes"]:
        existing_classes_by_path.setdefault(class_record["path"], set()).add(class_record["name"])
    for method in inventory["methods"]:
        existing_methods_by_path.setdefault(method["path"], {}).setdefault(
            method["class"], set()
        ).add(method["name"])
    existing_functions_by_path: dict[str, set[str]] = {}
    for function in inventory["functions"]:
        existing_functions_by_path.setdefault(function["path"], set()).add(function["name"])
    seen_artifact_paths: set[str] = set()
    proposed_classes: dict[str, str] = {}
    proposed_class_methods: dict[str, set[str]] = {}
    proposed_steps: dict[str, str] = {}
    for artifact in artifacts:
        relative_path = str(artifact["path"]).replace("\\", "/")
        if Path(relative_path).suffix.casefold() not in {".ts", ".js", ".mjs", ".cjs"}:
            continue
        proposed_class_records, _ = _class_records(
            relative_path,
            str(artifact["content"]),
        )
        for class_record in proposed_class_records:
            proposed_classes.setdefault(class_record["name"], relative_path)
            proposed_class_methods.setdefault(
                class_record["name"],
                {method["name"] for method in class_record["methods"]},
            )
    for artifact in artifacts:
        relative_path = str(artifact["path"]).replace("\\", "/")
        if relative_path in seen_artifact_paths:
            raise ValueError(f"Proposed artifact path appears more than once: {relative_path}")
        seen_artifact_paths.add(relative_path)
        target = resolve_framework_file(root, relative_path)
        content = str(artifact["content"])
        if target.suffix.casefold() not in {".ts", ".js", ".mjs", ".cjs"}:
            continue

        classes, errors = _class_records(relative_path, content)
        masked = _mask_comments_and_strings(content)
        steps, step_errors = _step_records(relative_path, content, masked)
        parse_errors = errors + step_errors
        if parse_errors:
            raise ValueError(
                f"Unable to validate proposed TypeScript artifact {relative_path}: "
                + "; ".join(parse_errors[:5])
            )
        class_name_duplicates = _duplicate_values(
            [class_record["name"] for class_record in classes]
        )
        if class_name_duplicates:
            raise ValueError(
                f"Proposed artifact declares duplicate classes: "
                + ", ".join(class_name_duplicates)
            )
        masked_content = _mask_comments_and_strings(content)
        function_names = [
            match.group(1)
            for match in FUNCTION_PATTERN.finditer(masked_content)
        ]
        function_duplicates = _duplicate_values(function_names)
        if function_duplicates:
            raise ValueError(
                f"Proposed artifact declares duplicate functions: "
                + ", ".join(function_duplicates)
            )
        candidate_class_names = {class_record["name"] for class_record in classes}
        removed_classes = existing_classes_by_path.get(relative_path, set()) - candidate_class_names
        if removed_classes:
            raise ValueError(
                f"Proposed update removes existing classes from {relative_path}: "
                + ", ".join(sorted(removed_classes))
            )
        candidate_functions = {
            match.group(1)
            for match in FUNCTION_PATTERN.finditer(masked_content)
        }
        removed_functions = existing_functions_by_path.get(relative_path, set()) - candidate_functions
        if removed_functions:
            raise ValueError(
                f"Proposed update removes existing functions from {relative_path}: "
                + ", ".join(sorted(removed_functions))
            )

        for class_record in classes:
            class_name = class_record["name"]
            if class_name in proposed_classes and proposed_classes[class_name] != relative_path:
                raise ValueError(
                    f"Proposed artifacts declare class {class_name} more than once."
                )
            current_class = existing_classes.get(class_name)
            if current_class and current_class["path"] != relative_path:
                raise ValueError(
                    f"Class {class_name} already exists in {current_class['path']}; "
                    "extend that file rather than generating a duplicate class."
                )
            current_method_names = (
                existing_methods_by_path.get(relative_path, {}).get(class_name, set())
                if class_name in existing_classes_by_path.get(relative_path, set())
                else set()
            )
            candidate_method_names = [method["name"] for method in class_record["methods"]]
            duplicate_names = _duplicate_values(candidate_method_names)
            if duplicate_names:
                raise ValueError(
                    f"Proposed class {class_name} declares duplicate methods: "
                    + ", ".join(duplicate_names)
                )
            missing_methods = current_method_names - set(candidate_method_names)
            if missing_methods:
                raise ValueError(
                    f"Proposed update removes existing {class_name} methods from "
                    f"{relative_path}: {', '.join(sorted(missing_methods))}."
                )
        for step in steps:
            phrase = step["expression"]
            if phrase in proposed_steps:
                raise ValueError(
                    f"Proposed artifacts define the same Cucumber step more than once: {phrase}"
                )
            proposed_steps[phrase] = relative_path
            previous_paths = existing_steps.get(phrase, set())
            if any(previous_path != relative_path for previous_path in previous_paths):
                raise ValueError(
                    f"Cucumber step already exists in another framework file: {phrase}"
                )
            imports = _resolve_imports(relative_path, content)
            for class_name, method_name in _constructed_method_calls(step["body"]):
                current_class = existing_classes.get(class_name)
                if proposed_classes.get(class_name):
                    class_path = proposed_classes[class_name]
                    method_names = proposed_class_methods.get(class_name, set())
                elif current_class:
                    class_path = current_class["path"]
                    method_names = set(current_class["methods"])
                else:
                    raise ValueError(
                        f"Proposed step {phrase!r} constructs unresolved class "
                        f"{class_name}; no existing or proposed class was found."
                    )
                if imports.get(class_name) != class_path:
                    raise ValueError(
                        f"Proposed step {phrase!r} imports {class_name} from an unverified path."
                    )
                if method_name not in method_names:
                    raise ValueError(
                        f"Proposed step {phrase!r} calls missing method "
                        f"{class_name}.{method_name}."
                    )

        for class_record in classes:
            method_names = {method["name"] for method in class_record["methods"]}
            for method in class_record["methods"]:
                missing_calls = sorted({
                    match.group(1)
                    for match in THIS_CALL_PATTERN.finditer(method["body"])
                    if match.group(1) not in method_names
                })
                if missing_calls:
                    raise ValueError(
                        f"Proposed method {class_record['name']}.{method['name']} calls "
                        "undeclared methods: " + ", ".join(missing_calls)
                    )

    return inventory
