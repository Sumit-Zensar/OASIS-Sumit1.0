---
name: oasis-update-mcp
description: Update only the OASIS-generated portion of an existing test artifact.
---

# OASIS Update MCP

Use `update_test_artifact` with the selected framework directory, complete Jira story, selected existing artifact path, retrieved evidence, refreshed framework metadata, and the user's selected model. Include source excerpts only after explicit framework-context sharing consent. Require fresh per-request user consent before every non-local model call; local Ollama calls do not require cloud consent.

- Verify the target is inside the selected framework and has the detected framework's expected extension.
- Update only a valid OASIS-generated block; preserve all surrounding user-authored content.
- Inspect the existing file and reuse its framework methods and conventions. Reject duplicate methods or step definitions and never remove unrelated existing code.
- If the artifact has no valid generated block, stop and explain that no changes were made.
- Include retrieved framework excerpts in a model request only when the user has enabled framework-context sharing; otherwise stop without calling a model.
- Story Teller navigation notes describe the requested behavior; do not ask the user to repeat them. Keep their `user-provided` provenance and do not claim independent verification or existing framework coverage.
- Return a preview only; never write the framework directly. The UI must show the complete file diff and require explicit approval for that file before writing. An update proposal targets one existing artifact and must not write any other file.
- In Story Teller, update only the selected existing feature or artifact. If it has no valid OASIS-generated section, report the MCP error and leave it unchanged.
- Report the updated artifact path and selected model profile.
- OASIS redacts detected credentials, private keys, common access tokens, email addresses, US SSNs, and valid payment-card numbers before model requests. This pattern-based scan is defense in depth, not a guarantee that arbitrary confidential text is detected.
