from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from oasis.framework import (
    framework_report_artifacts,
    framework_report_snapshot,
    resolve_framework_directory,
    resolve_framework_file,
)

mcp = FastMCP("oasis-run-mcp")
OUTPUT_LIMIT = 1024 * 1024


def _cucumber_cli_index(args: list[str]) -> int | None:
    return next(
        (
            index
            for index, argument in enumerate(args)
            if Path(argument.replace("\\", "/")).name.casefold()
            in {"cucumber.js", "cucumber.cjs", "cucumber.mjs"}
        ),
        None,
    )


def _selected_cucumber_command(
    executable: str, args: list[str], feature_path: str
) -> list[str] | None:
    if not Path(executable).name.casefold().startswith("node"):
        return None

    cli_index = _cucumber_cli_index(args)
    if cli_index is None:
        return None

    cucumber_args = args[cli_index + 1 :]
    load_options: dict[str, Any] = {}
    provided: list[str] = []
    index = 0
    while index < len(cucumber_args):
        argument = cucumber_args[index]
        if argument in {"--config", "-c", "--profile", "-p"}:
            if index + 1 >= len(cucumber_args):
                provided.append(argument)
                index += 1
                continue
            value = cucumber_args[index + 1]
            if argument in {"--config", "-c"}:
                load_options["file"] = value
            else:
                load_options.setdefault("profiles", []).append(value)
            index += 2
            continue
        if argument.startswith("--config="):
            load_options["file"] = argument.partition("=")[2]
        elif argument.startswith("--profile="):
            load_options.setdefault("profiles", []).append(argument.partition("=")[2])
        else:
            provided.append(argument)
        index += 1
    if provided:
        load_options["provided"] = provided

    script = "\n".join(
        (
            "import { loadConfiguration, runCucumber } from '@cucumber/cucumber/api';",
            f"const {{ runConfiguration }} = await loadConfiguration({json.dumps(load_options)});",
            f"runConfiguration.sources.paths = {json.dumps([feature_path])};",
            "const result = await runCucumber(runConfiguration);",
            "process.exitCode = result.success ? 0 : 1;",
        )
    )
    return [
        executable,
        *args[:cli_index],
        "--input-type=module",
        "-e",
        script,
    ]


def _run_command(
    command: list[str],
    cwd: Path,
    timeout_seconds: int,
    environment: dict[str, str] | None = None,
) -> tuple[int | None, bool, str, str]:
    def read_tail(output: Any) -> str:
        output.seek(0, 2)
        end = output.tell()
        output.seek(max(0, end - OUTPUT_LIMIT))
        return output.read().decode("utf-8", errors="replace")

    with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
        try:
            completed = subprocess.run(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                timeout=timeout_seconds,
                check=False,
                env=environment,
            )
            exit_code = completed.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            exit_code = None
            timed_out = True
        except FileNotFoundError:
            exit_code = None
            timed_out = False
            error_message = (
                f"Executable {command[0]!r} was not found. Ensure it is installed "
                "and available on OASIS's PATH, or enter its full path."
            )
            stderr_file.write(error_message.encode("utf-8"))
        return exit_code, timed_out, read_tail(stdout_file), read_tail(stderr_file)


@mcp.tool()
async def run_test_framework(
    framework_path: str,
    executable: str,
    args: list[str] | None = None,
    feature_path: str | None = None,
    tags: str | None = None,
    timeout_seconds: int = 300,
) -> str:
    """Run the framework or one validated feature and save its execution and report artifacts."""
    if not 1 <= timeout_seconds <= 900:
        raise ValueError("timeout_seconds must be between 1 and 900.")
    root = resolve_framework_directory(framework_path)
    command_args = list(args or [])
    if tags:
        normalized_tags = tags.strip()
        if not re.fullmatch(r"[\w@().\-\s]+", normalized_tags):
            raise ValueError(
                "Tags may contain tag names, parentheses, dots, hyphens, and boolean operators only."
            )
        if _cucumber_cli_index(command_args) is None:
            raise ValueError("Tag filtering is supported only when using the Cucumber CLI.")
        if any(
            argument == "--tags" or argument.startswith("--tags=")
            for argument in command_args
        ):
            raise ValueError(
                "Use the dedicated tags field instead of passing --tags in runner arguments."
            )
        command_args.extend(["--tags", normalized_tags])
    selected_cucumber_command = None
    relative_feature = None
    feature_sha256 = None
    if feature_path:
        feature = resolve_framework_file(root, feature_path, must_exist=True)
        if not feature.is_file() or feature.suffix.lower() != ".feature":
            raise ValueError("Selected feature must be an existing .feature file in the framework.")
        relative_feature = feature.relative_to(root).as_posix()
        feature_sha256 = hashlib.sha256(feature.read_bytes()).hexdigest()
        selected_cucumber_command = _selected_cucumber_command(
            executable, command_args, relative_feature
        )
        if selected_cucumber_command is None and relative_feature not in command_args:
            if Path(executable).name.lower() in {"npm", "npm.cmd", "npm.exe"} and command_args[:1] == ["test"]:
                command_args.extend(["--", relative_feature])
            else:
                command_args.append(relative_feature)
    command = selected_cucumber_command or [executable, *command_args]
    environment = None
    if (
        Path(executable).name.casefold().startswith("node")
        and _cucumber_cli_index(command_args) is not None
    ):
        environment = os.environ.copy()
        environment["HEADLESS"] = "false"
    previous_reports = framework_report_snapshot(root)
    started_datetime = datetime.now(timezone.utc)
    started_at = started_datetime.isoformat()
    started_clock = time.monotonic()
    exit_code, timed_out, stdout, stderr = await asyncio.to_thread(
        _run_command, command, root, timeout_seconds, environment
    )
    finished_datetime = datetime.now(timezone.utc)
    finished_at = finished_datetime.isoformat()

    report: dict[str, Any] = {
        "startedAt": started_at,
        "finishedAt": finished_at,
        "durationSeconds": round(time.monotonic() - started_clock, 3),
        "command": command,
        "featurePath": relative_feature,
        "featureSha256": feature_sha256,
        "tags": tags.strip() if tags else None,
        "exitCode": exit_code,
        "timedOut": timed_out,
        "passed": exit_code == 0 and not timed_out,
        "stdout": stdout,
        "stderr": stderr,
        "frameworkReports": framework_report_artifacts(
            root,
            started_at,
            finished_at,
            previous=previous_reports,
        ),
    }
    reports = root / "oasis-reports"
    reports.mkdir(parents=True, exist_ok=True)
    report_path = reports / f"run-{int(time.time() * 1000)}.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report["reportPath"] = report_path.relative_to(root).as_posix()
    return json.dumps(report)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
