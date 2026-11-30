from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MCP_MODULES = {
    "jira": "oasis.mcps.jira",
    "generate": "oasis.mcps.generate",
    "update": "oasis.mcps.update",
    "run": "oasis.mcps.run",
}


async def call_mcp(server: str, tool: str, arguments: dict[str, Any]) -> Any:
    environment = os.environ.copy()
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(PROJECT_ROOT / "src") + (
        os.pathsep + existing_pythonpath if existing_pythonpath else ""
    )
    environment["OASIS_PROJECT_ROOT"] = str(PROJECT_ROOT)
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", MCP_MODULES[server]],
        env=environment,
    )

    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(tool, arguments)
            if result.isError:
                details = "\n".join(
                    item.text for item in result.content if hasattr(item, "text")
                )
                raise RuntimeError(details or f"{server} MCP tool failed.")
            if not result.content or not hasattr(result.content[0], "text"):
                raise RuntimeError(f"{server} MCP returned no text result.")
            return json.loads(result.content[0].text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="oasis", description="OASIS test automation orchestrator")
    commands = parser.add_subparsers(dest="command", required=True)

    stories = commands.add_parser("stories", help="List mocked Jira stories")
    stories.add_argument("--status")

    generate = commands.add_parser("generate", help="Preview framework-specific test artifacts for a story")
    generate.add_argument("story_id")
    generate.add_argument("framework_path")
    generate.add_argument("--output-path")
    generate.add_argument("--framework-guidance")
    generate.add_argument("--model-profile")
    generate.add_argument(
        "--include-framework-context",
        action="store_true",
        help="Allow retrieved framework source excerpts to be sent to the selected model.",
    )
    generate.add_argument(
        "--allow-cloud-sharing",
        action="store_true",
        help="Consent to send this request's redacted prompt to a non-local model.",
    )

    update = commands.add_parser("update", help="Preview an update to a generated story section")
    update.add_argument("story_id")
    update.add_argument("framework_path")
    update.add_argument("artifact_path")
    update.add_argument("--framework-guidance")
    update.add_argument("--model-profile")
    update.add_argument(
        "--include-framework-context",
        action="store_true",
        help="Allow retrieved framework source excerpts to be sent to the selected model.",
    )
    update.add_argument(
        "--allow-cloud-sharing",
        action="store_true",
        help="Consent to send this request's redacted prompt to a non-local model.",
    )

    run = commands.add_parser("run", help="Run the framework with an explicit executable")
    run.add_argument("framework_path")
    run.add_argument("executable")
    run.add_argument("args", nargs=argparse.REMAINDER)
    run.add_argument("--timeout-seconds", type=int, default=300)

    commands.add_parser(
        "copilot-login",
        help="Sign in to GitHub Copilot for OASIS without an API key",
    )
    commands.add_parser(
        "copilot-validate",
        help="Validate GitHub Copilot sign-in and model connectivity",
    )
    copilot_usage = commands.add_parser(
        "copilot-usage",
        help="Read GitHub's personal Copilot premium-request billing report",
    )
    copilot_usage.add_argument("username", help="GitHub account username")
    copilot_usage.add_argument("--year", type=int)
    copilot_usage.add_argument("--month", type=int)
    return parser


async def execute(args: argparse.Namespace) -> Any:
    if args.command == "stories":
        return await call_mcp(
            "jira",
            "list_user_stories",
            {"status": args.status} if args.status else {},
        )

    if args.command == "generate":
        from oasis.workflow import run_story_workflow

        return await run_story_workflow(
            action="generate",
            story_id=args.story_id,
            framework_path=args.framework_path,
            output_path=args.output_path,
            framework_guidance=args.framework_guidance,
            model_profile=args.model_profile,
            include_framework_context=args.include_framework_context,
            allow_cloud_sharing=args.allow_cloud_sharing,
        )

    if args.command == "update":
        from oasis.workflow import run_story_workflow

        return await run_story_workflow(
            action="update",
            story_id=args.story_id,
            framework_path=args.framework_path,
            artifact_path=args.artifact_path,
            framework_guidance=args.framework_guidance,
            model_profile=args.model_profile,
            include_framework_context=args.include_framework_context,
            allow_cloud_sharing=args.allow_cloud_sharing,
        )

    if args.command == "run":
        command_args = args.args[1:] if args.args[:1] == ["--"] else args.args
        return await call_mcp(
            "run",
            "run_test_framework",
            {
                "framework_path": args.framework_path,
                "executable": args.executable,
                "args": command_args,
                "timeout_seconds": args.timeout_seconds,
            },
        )

    raise ValueError(f"Unknown command: {args.command}")


def main() -> None:
    try:
        args = build_parser().parse_args()
        if args.command == "copilot-login":
            from oasis.models import authenticate_github_copilot

            authenticate_github_copilot()
            print("GitHub Copilot sign-in completed; no API key was created.")
            return
        if args.command == "copilot-validate":
            from oasis.copilot_validation import validate_github_copilot

            print(json.dumps(validate_github_copilot(), indent=2))
            return
        if args.command == "copilot-usage":
            from oasis.copilot_usage import fetch_user_premium_request_usage

            usage = fetch_user_premium_request_usage(
                args.username,
                year=args.year,
                month=args.month,
            )
            print(json.dumps(usage, indent=2))
            return
        result = asyncio.run(execute(args))
        print(json.dumps(result, indent=2))
        if args.command == "run" and not result.get("passed", False):
            raise SystemExit(1)
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
