---
name: oasis-update-mcp
description: Prepare a reviewed update preview for an existing test artifact while preserving user-authored content.
---

# OASIS Update MCP

Use `update_test_artifact` with the selected framework directory, complete Jira story, selected existing artifact path, retrieved evidence, refreshed framework metadata, and the user's selected model. For Cucumber, update a valid OASIS-generated section without changing content outside it, or add only the requested scenario to a markerless feature while preserving every existing line. Pytest updates require a valid OASIS-generated section. Include source excerpts only after explicit framework-context sharing consent. In the web workflow, require fresh per-request user consent before every hosted update call; the MCP passes `allow_cloud_sharing` to the model router, which blocks hosted calls when it is false. Local Ollama calls do not require cloud consent.

- Verify the target is inside the selected framework and has the detected framework's expected extension.
- For pytest, update only a valid OASIS-generated block and preserve surrounding user-authored content. For Cucumber, preserve the complete existing feature: replace only a valid OASIS-generated block when present, or append the requested scenario to a markerless feature without adding markers.
- Inspect the existing file and reuse its framework methods and conventions. Reject duplicate methods or step definitions and never remove unrelated existing code.
- Reject malformed or unmatched OASIS markers. If a pytest artifact has no valid generated block, stop and explain that no changes were made; a markerless Cucumber feature may be updated additively.
- Include retrieved framework excerpts in a model request only when the user has enabled framework-context sharing; otherwise stop without calling a model.
- Story Teller navigation notes describe the requested behavior; do not ask the user to repeat them. Keep their `user-provided` provenance and do not claim independent verification or existing framework coverage.
- Return a preview only; never write the framework directly. The UI must show the complete file diff and require explicit approval for that file before writing. An update proposal targets one existing artifact and must not write any other file.
- In Story Teller, update only the selected existing feature or artifact. Keep markerless Cucumber updates additive and preview-only; do not create or overwrite unrelated files.
- Report the updated artifact path and selected model profile.
- OASIS redacts detected credentials, private keys, common access tokens, email addresses, US SSNs, and valid payment-card numbers before model requests. This pattern-based scan is defense in depth, not a guarantee that arbitrary confidential text is detected.
