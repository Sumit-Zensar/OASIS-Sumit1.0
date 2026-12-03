from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

_VALIDATOR_SCRIPT = r"""
const fs = require("node:fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const result = { stepMatches: [], unresolvedExpressions: [], typeScriptErrors: [] };
let Parser;
let AstBuilder;
let GherkinClassicTokenMatcher;
let IdGenerator;
try {
  ({ Parser, AstBuilder, GherkinClassicTokenMatcher } = require("@cucumber/gherkin"));
  ({ IdGenerator } = require("@cucumber/messages"));
} catch {
  process.stderr.write(JSON.stringify({ kind: "gherkin-parser-unavailable" }));
  process.exit(5);
}
try {
  const parser = new Parser(
    new AstBuilder(IdGenerator.incrementing()),
    new GherkinClassicTokenMatcher()
  );
  const document = parser.parse(input.feature);
  if (!document.feature) throw new Error();
} catch (error) {
  const location = error.location || (error.errors && error.errors[0] && error.errors[0].location);
  process.stderr.write(JSON.stringify({
    kind: "gherkin",
    line: location && location.line,
    column: location && location.column
  }));
  process.exit(2);
}

if (input.typescript.length) {
  try {
    const ts = require("typescript");
    for (const artifact of input.typescript) {
      const source = ts.createSourceFile(
        artifact.path,
        artifact.content,
        ts.ScriptTarget.Latest,
        true,
        ts.ScriptKind.TS
      );
      for (const diagnostic of source.parseDiagnostics) {
        const position = source.getLineAndCharacterOfPosition(diagnostic.start || 0);
        result.typeScriptErrors.push({
          path: artifact.path,
          line: position.line + 1,
          column: position.character + 1
        });
      }
    }
  } catch (error) {
    process.stderr.write(JSON.stringify({ kind: "typescript-parser-unavailable" }));
    process.exit(3);
  }
}

if (input.definitions.length) {
  try {
    const {
      CucumberExpression,
      ParameterTypeRegistry,
      RegularExpression
    } = require("@cucumber/cucumber-expressions");
    const registry = new ParameterTypeRegistry();
    const expressions = input.definitions.map((definition, index) => {
      try {
        const source = definition.expression;
        const expression = source.startsWith("/") && source.endsWith("/")
          ? new RegularExpression(new RegExp(source.slice(1, -1)), registry)
          : source.startsWith("^") || source.endsWith("$")
            ? new RegularExpression(new RegExp(source), registry)
            : new CucumberExpression(source, registry);
        return { index, expression };
      } catch {
        result.unresolvedExpressions.push(index);
        return null;
      }
    });
    for (const step of input.steps) {
      const matches = [];
      for (const entry of expressions) {
        if (!entry) continue;
        try {
          if (entry.expression.match(step) !== null) matches.push(entry.index);
        } catch {
          if (!result.unresolvedExpressions.includes(entry.index)) {
            result.unresolvedExpressions.push(entry.index);
          }
        }
      }
      result.stepMatches.push(matches);
    }
  } catch {
    process.stderr.write(JSON.stringify({ kind: "cucumber-expression-parser-unavailable" }));
    process.exit(4);
  }
} else {
  result.stepMatches = input.steps.map(() => []);
}

process.stdout.write(JSON.stringify(result));
"""

_STEP_LINE = re.compile(r"^\s*(?:Given|When|Then|And|But)\s+(.+?)\s*$")
_SELECTOR_PLACEHOLDER_PATTERNS = (
    re.compile(
        r"(?im)^\s*(?://|/\*|\*)\s*(?:replace|update)\b.{0,200}"
        r"\bactual\s+(?:selector|locator)\b"
    ),
    re.compile(
        r"(?im)^\s*(?://|/\*|\*)\s*TODO\b.{0,200}"
        r"\b(?:selector|locator|placeholder)\b"
    ),
)


class UnresolvedSelectorPlaceholderError(ValueError):
    def __init__(self, path: str, line_number: int) -> None:
        self.path = path
        self.line_number = line_number
        super().__init__(
            "Generated TypeScript contains an unresolved selector placeholder "
            f"at {path}:{line_number}; no artifacts were staged."
        )


def _gherkin_steps(content: str) -> list[str]:
    return [
        match.group(1).strip()
        for line in content.splitlines()
        if (match := _STEP_LINE.match(line))
    ]


def validate_gherkin_and_typescript(
    *,
    framework_path: str | Path,
    feature_content: str,
    definitions: list[dict[str, Any]],
    typescript_artifacts: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    steps = _gherkin_steps(feature_content)
    for artifact in typescript_artifacts or []:
        for line_number, line in enumerate(artifact["content"].splitlines(), 1):
            if any(
                pattern.search(line)
                for pattern in _SELECTOR_PLACEHOLDER_PATTERNS
            ):
                raise UnresolvedSelectorPlaceholderError(
                    artifact["path"],
                    line_number,
                )
    payload = {
        "feature": feature_content,
        "steps": steps,
        "definitions": [
            {"expression": str(definition["expression"])}
            for definition in definitions
        ],
        "typescript": typescript_artifacts or [],
    }
    try:
        completed = subprocess.run(
            ["node", "-e", _VALIDATOR_SCRIPT],
            cwd=Path(framework_path),
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(
            "The selected framework's local Node.js validators could not run; "
            "no artifacts were staged."
        ) from error

    if completed.returncode:
        try:
            failure = json.loads(completed.stderr)
        except json.JSONDecodeError:
            failure = {}
        if failure.get("kind") == "gherkin":
            location = (
                f" at line {failure['line']}, column {failure['column']}"
                if isinstance(failure.get("line"), int)
                and isinstance(failure.get("column"), int)
                else ""
            )
            raise ValueError(f"Gherkin syntax validation failed{location}.")
        if failure.get("kind") == "gherkin-parser-unavailable":
            raise ValueError(
                "The selected Cucumber framework does not provide its Gherkin parser; "
                "no artifacts were staged."
            )
        if failure.get("kind") == "typescript-parser-unavailable":
            raise ValueError(
                "The selected TypeScript framework does not provide its TypeScript "
                "parser; generated TypeScript was not staged."
            )
        if failure.get("kind") == "cucumber-expression-parser-unavailable":
            raise ValueError(
                "The selected Cucumber framework does not provide its expression "
                "matcher; OASIS cannot safely determine reusable steps."
            )
        raise ValueError(
            "The selected framework's local validators failed; no artifacts were staged."
        )

    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise ValueError(
            "The selected framework's local validators returned an invalid result."
        ) from error
    if result["typeScriptErrors"]:
        first = result["typeScriptErrors"][0]
        raise ValueError(
            "Generated TypeScript has a syntax error in "
            f"{first['path']} at line {first['line']}, column {first['column']}."
        )
    if len(result["stepMatches"]) != len(steps):
        raise ValueError("Cucumber step reconciliation returned an incomplete result.")
    if any(not matches for matches in result["stepMatches"]) and result["unresolvedExpressions"]:
        raise ValueError(
            "OASIS could not safely resolve custom Cucumber expressions. "
            "It stopped rather than risk generating a duplicate step definition."
        )
    result["steps"] = steps
    result["definitions"] = definitions
    return result
