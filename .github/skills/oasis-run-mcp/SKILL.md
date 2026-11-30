---
name: oasis-run-mcp
description: Run a selected test feature safely and review failures before proposing framework changes.
---

# OASIS Run MCP

Use `run_test_framework` with the selected framework directory, executable, arguments, and optional feature path.

- Confirm the selected feature is an existing file inside the framework. A selected Cucumber feature must run alone even if the project config declares a broader feature glob.
- Accept tag expressions only for a detected Cucumber runner, pass the expression as one argument without invoking a shell, and report it with the run result. Do not send Cucumber tag options to other frameworks.
- OASIS sets `HEADLESS=false` for Node/Cucumber runs so the Playwright browser is visible.
- Do not claim a run passed unless the report has exit code zero and is not timed out. Present the report path and concise failure details.
- For a failed run, use Run activity's **Investigate failure** action. Share framework context only when the user explicitly enables it; require fresh per-request consent before each non-local model request. The failure report and user response may also be sent to that model.
- OASIS redacts detected credentials, private keys, common access tokens, email addresses, US SSNs, and valid payment-card numbers before model requests. This pattern-based scan is defense in depth, not a guarantee that arbitrary confidential text is detected.
- Present each complete proposed file diff with its own approval control. Require a separate explicit approval for every file; approving one file must not apply any other. Rejecting pending files leaves them unchanged; files already approved individually remain changed.
- After each approval, report exactly which file was changed and how many proposed files remain pending. Only after every file is approved should OASIS report that the repair is ready to rerun. Ask the user to run the selected feature again; do not imply the fix passed before that run.
