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
- The Run tab shows captured stdout/stderr after the process completes; it is not a live stream. On page load, OASIS reloads the latest persisted run summary and failure action but hides its previous console output. **Refresh latest** explicitly reloads that output without reloading the whole page; a new run also displays its output. After the console has been explicitly shown, switching tabs preserves it for that page session. The refresh status shows when the report was checked, even if the saved report is unchanged. The visible start time distinguishes repeated runs with similar output.
- `frameworkReports` lists HTML/JSON files directly under the framework's `reports/` directory that changed during that run. Open or download HTML only through OASIS's report endpoint; do not infer a report path from a stale file or claim a report is available when it is absent.
- Inspect the framework-native report and any attached failure screenshot before diagnosing a step. A click call can pass while a later destination assertion fails; describe the exact step result and do not infer navigation or tab behavior without evidence.
- For a failed run, use Run activity's **Investigate failure** action. The dialog selects a model with the `code_update` capability and defaults to the configured primary profile (currently GitHub Copilot GPT-4.1); the local Ollama profile remains available. Review the disclosure and select **Start investigation**; opening the dialog does not send a request. The failure report and each follow-up response are sent to the selected model. Retrieved framework excerpts are included only when the user enables framework-context sharing.
- Require the dialog's explicit, unchecked-by-default hosted-sharing consent before every non-local investigation request, including each follow-up. Clear consent after submission; selecting a hosted profile alone does not authorize sending the report. Model requests receive local pattern-based redaction and value-free auditing, but redaction is not guaranteed to detect every sensitive value.
- OASIS redacts detected credentials, private keys, common access tokens, email addresses, US SSNs, and valid payment-card numbers before model requests. This pattern-based scan is defense in depth, not a guarantee that arbitrary confidential text is detected.
- Present each complete proposed file diff with its own approval control. Require a separate explicit approval for every file; approving one file must not apply any other. Rejecting pending files leaves them unchanged; files already approved individually remain changed.
- After each approval, report exactly which file was changed and how many proposed files remain pending. Only after every file is approved should OASIS report that the repair is ready to rerun. Ask the user to run the selected feature again; do not imply the fix passed before that run.
