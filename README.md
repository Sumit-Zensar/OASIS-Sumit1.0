# OASIS

OASIS is a Python test-automation workspace with a LangGraph workflow and four independent stdio MCP servers:

- **Jira MCP** fetches a requested mocked One RPG story by Jira key or lists the local fixture at `data/one-rpg-user-stories.json`.
- **Generate MCP** proposes framework-specific test artifacts, including features, step definitions, and page objects only when the retrieved source supports them. It never writes generated files.
- **Update MCP** returns a preview for an existing artifact and never writes directly. Cucumber updates can refresh a valid OASIS-generated section or add to a markerless feature while preserving its existing lines; pytest updates require a valid generated section.
- **Run MCP** runs a user-specified executable and argument list in the framework directory, then saves a JSON report under `oasis-reports/`.
- **Orchestrator** fetches the requested Jira story, indexes and retrieves relevant framework knowledge, then asks Generate MCP for evidence-backed artifact proposals.

OASIS treats mocked Jira records and retrieved framework source as its evidence. If behavior or framework conventions are missing, analysis should ask a question or return no proposal rather than invent selectors, URLs, fixtures, or runnable-looking tests. For Cucumber projects, generated feature steps must match existing or proposed step definitions.

## OASIS development and framework-conformance rules

Before changing OASIS, read the relevant workspace skill under `.github\skills\`, inspect the current call path and tests, state a bounded plan, and ask before making unspecified behavior decisions. After a change, run focused regression tests, the complete unit suite, syntax checks, and relevant local UI/API sanity checks.

Before proposing automation code, OASIS inventories allowlisted source files, classes, methods, functions, Cucumber feature-to-step coverage, hooks, and statically identifiable step-to-page-object calls. The framework-context checkbox is required before generation. Selecting a hosted analysis or generation profile routes that request to the selected provider after local pattern-based redaction and a separate, value-free audit entry. Hosted code updates and failure investigations require explicit per-request consent; failure investigation defaults to the configured primary code-update profile (GitHub Copilot GPT-4.1 in the supplied configuration). OASIS rejects duplicate classes, methods, functions, step definitions, duplicate output paths, unresolved framework references, and proposals that remove existing classes or methods. Existing-file proposals are shown as per-file diffs and are written only after that file is individually approved; skipped or unapproved files stay unchanged. Unsupported or unresolved constructs must be surfaced for clarification instead of guessed.

For TypeScript/Playwright/Cucumber generation, OASIS first creates and parses a Gherkin feature blueprint, reconciles each step against the framework's existing Cucumber expressions, and requests TypeScript/page-object code only for unmatched steps. Step-definition plans list exact unmatched Gherkin steps in `planned_steps` and leave `planned_methods` empty; page-object plans leave `planned_steps` empty and list only new method names in `planned_methods`. Schema and plan-validation repairs share a two-retry budget for the blueprint phase; plan-only repairs preserve the validated feature, citations, and acceptance criteria. Before approving the blueprint, the user sees each planned step-definition or page-object target path, whether it will be created or updated, its planned steps or methods, and its supporting evidence. Implementation is constrained to those approved targets. The web service signs the blueprint only after user approval, and Generate MCP rejects unsigned or mismatched approval payloads; the one-shot Cucumber generator is disabled. Page-load criteria use existing verified framework readiness checks; optional titles, URLs, branding, and metadata are not added unless the criteria require them. A deterministic quality gate checks syntax, unique step resolution, criteria coverage, retrieved-source citations, and existing destination folders before anything is staged. OASIS may make up to two automatic repair retries after the initial proposal; if validation still fails, nothing is staged. Feature, step-definition, and page-object destinations are derived separately from retrieved evidence, so a valid existing folder can be used even when no file from that folder was retrieved.

The current static call inventory supports the selected Playwright/Cucumber TypeScript structure; it is not a full TypeScript compiler or proof that arbitrary dynamic calls are resolved. OASIS must not claim broader analysis than the scanner can establish.

## Setup

Requires Python 3.11 or later.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -e .
py -m unittest discover -s tests -v
```

Install the local embedding model before indexing for hybrid retrieval. OASIS calls the Ollama
API only on `127.0.0.1`; framework and story text are not sent to Hugging Face or another
embedding service. If Hugging Face downloads are unavailable, this keeps model inference local:

```powershell
ollama pull qwen3-embedding:0.6b
```

Run commands from this project directory:

```powershell
oasis stories
oasis stories --status Unspecified
oasis generate ZS0001 C:\Users\rs75516\RPGAutomation --include-framework-context
oasis update ZS0001 C:\Users\rs75516\RPGAutomation features\oasis\zs0001-open-eforms.feature --include-framework-context
oasis run C:\Users\rs75516\RPGAutomation node --import tsx .\node_modules\@cucumber\cucumber\bin\cucumber.js
oasis-ui
```

For the optional Windows desktop shell, install the WebView dependency and run:

```powershell
py -m pip install -e ".[desktop]"
oasis-desktop
```

`oasis-ui` remains the web launcher. Both modes use the same local FastAPI application and bind to `127.0.0.1`; desktop mode opens that local UI in a native WebView window.

The `generate` and `update` CLI commands require `--include-framework-context` and return previews only; they never modify files. Use the UI workflow to inspect and approve each file separately. The `run` command does not invoke a shell; pass the executable followed by its arguments. Only run test commands from frameworks you trust. Reports include the command, exit status, duration, and captured output.

## Framework Graph RAG and LangGraph

The One RPG schema lives in `config\application\one_rpg.yaml`. Fetch-and-analyse and generation use the matching user-provided application requirements without asking the user to repeat them; their provenance still means they are not proof of existing framework coverage. All users have access to One RPG; no specific role is required. For ZS0001, eForms is a One RPG module reached from the configured `BASE_URL` through **My Applications**, not a separate URL; success is the Zensar eForm image visible at the top. A missing or disabled My Applications dropdown or eForms option, a page-load failure, or a missing logo fails the requested test flow; no alternate behavior is expected. The requested direct TSC Portal route is recorded alongside the framework's conditional **All Applications** fallback for review. The schema also records where eForms, Percipio's Library tab, and ZenPolicies are not yet verified by framework evidence.

The default framework root is `C:\Users\rs75516\RPGAutomation`; override it with `OASIS_FRAMEWORK_PATH` or enter another existing path in the UI. Use **Index framework knowledge** to build the local graph index. Generation and update workflows also refresh the index automatically. The index is stored in the ignored `data\knowledge\graph.sqlite3` SQLite database (override with `OASIS_KNOWLEDGE_DB`), combining FTS5/BM25, Qwen3-Embedding-0.6B vectors in SQLite, reciprocal-rank fusion, and graph expansion. If embeddings are unavailable, OASIS explicitly reports that state and falls back to keyword and graph retrieval; set `OASIS_VECTOR_SEARCH=disabled` to opt out. It requires no external vector database.

Indexing is allowlisted to feature files, TypeScript page objects/step definitions/support code, and selected root project metadata. It excludes `.env` files, saved Playwright authentication state, `node_modules`, reports, lockfiles, hidden directories, and files over 256 KiB. URLs in indexed source are redacted. Indexing itself is read-only; framework changes are possible only through individually approved proposals.

LangGraph coordinates Jira story lookup → local graph indexing and retrieval → Generate MCP proposals. Retrieved source excerpts are included only when **Include retrieved framework excerpts** is checked in the UI. Selecting a hosted analysis or generation profile sends the associated request to that provider; the CLI has the equivalent `--allow-cloud-sharing` flag:

```powershell
oasis generate ZS0001 C:\Users\rs75516\RPGAutomation --include-framework-context
oasis update ZS0001 C:\Users\rs75516\RPGAutomation features\oasis\zs0001-open-eforms.feature --include-framework-context
```

When framework context is enabled, relevant framework excerpts may be included in the selected generation model request. Local redaction and value-free auditing run before hosted requests. The pattern-based scan can miss confidential information; use Ollama when framework data must remain on the machine. Hosted update and failure-investigation requests are blocked unless the user gives explicit per-request sharing consent. Without framework-context opt-in, the graph still indexes and retrieves locally but the excerpts are not included in a model request and no proposal is generated.

Every model request is evaluated locally after pattern-based redaction. OASIS writes a separate JSONL audit to `data\logs\model-context-audit.jsonl` (override with `OASIS_MODEL_CONTEXT_AUDIT_LOG`). It records the selected profile, capability, payload character counts, detected categories/counts, and whether the request was sent locally or blocked. It never records prompt text or detected values. This scanner is defense in depth and cannot prove that unmatched content is non-sensitive.

## Local QA feedback and learning

The local feedback ledger records review decisions and run metadata. It persists an artifact body only after QA approval; a previous artifact is eligible as a future example only after a run matches that exact approved path and SHA-256 and passes. Story text is embedded locally but not stored in raw form; run logs are not used as training data. When framework-excerpt sharing is enabled, verified prior examples may be included as patterns for the configured generator, but they are not treated as application evidence and still pass the same quality gate and one-file approval.

This is retrieval-based learning, not a fine-tuned local code-generation model. Learned-model routing remains disabled until OASIS has enough trustworthy, diverse labels and held-out calibration evidence to justify it.

The detected `RPGAutomation` Playwright/Cucumber stack provides evidence for One RPG site availability, the Percipio home page, and the TSC Portal profile flow. The mocked Jira fixture contains ZS0001 (eForms), ZS0002 (Percipio Library tab), and ZS003 (ZenPolicies); only ZS0001 includes an explicitly supplied acceptance criterion. OASIS must not invent missing criteria or claim that the user-provided eForms, Library-tab, ZenPolicies, or direct TSC navigation requirements are already implemented.

The UI runs locally at <http://127.0.0.1:8000>; the interactive API documentation is at <http://127.0.0.1:8000/docs>. It uses FastAPI for the API, Uvicorn as the ASGI server, Jinja2 for page templates, and lightweight browser JavaScript for interactions. It is bound to localhost by default; do not expose it to a network without adding authentication and access controls.

In the UI, use **Jira** to browse to an existing framework, enter a mocked Jira ID, and select **Fetch and analyse**. OASIS shows the fixture's title, description, status, and acceptance criteria alongside its non-authoritative analysis, plus the selected framework's recorded scenarios, page-object methods, and statically resolved calls. The scanner does not extract selectors or arbitrary object properties, and the UI calls out that limitation rather than presenting unknowns as facts. Select **Generate artifacts for review** to retrieve framework evidence and prepare file proposals; a live console displays backend workflow stages, including up to two validation-feedback self-correction attempts, with milestone-based percentage progress and a rotating activity wheel. Unexpected generation failures include a request or job ID and are logged by the OASIS server; failed proposals are not staged. The UI shows each file separately: **Approve and write this file** applies only that file after checking its original contents have not changed, while **Skip this file** or closing the review leaves unapproved files untouched. Generation will not run without the framework-context sharing checkbox enabled in **Framework actions**. Legacy direct generation and update HTTP routes return `410 Gone`; generation and update MCP tools return previews only.

**Story Teller** saves user-entered application details locally and labels them as user-provided. Relevant notes can be retrieved by Graph RAG; OASIS must not elevate them to independently verified framework evidence. Its update panel lets you select a mocked Jira story and an existing feature file. Update MCP can refresh a valid OASIS-generated section or add the requested scenario to a markerless Cucumber feature while preserving every existing line; pytest updates require a valid generated section. Each proposed update uses the same individual approval flow; no direct write is made before approval. In **Run**, select the feature file or, for a detected Playwright/Cucumber framework, enter a Cucumber tag expression (for example `@smoke and not @slow`). Tag filtering is disabled for other framework types. The shared framework picker is available from Jira, Story Teller, and Run. For Cucumber projects, OASIS preserves the project's Cucumber configuration and overrides its feature paths for a selected-feature run, so a configured all-features glob cannot pull in other scenarios. OASIS sets `HEADLESS=false` for Node/Cucumber runs so Playwright launches a visible browser. Node.js 20+ and the framework's installed dependencies must be available to the OASIS process; enter the full `node.exe` path in **Executable** if Node is not on its `PATH`. Runs have a default 300-second timeout (configurable up to 900 seconds) to allow for the framework's SSO-backed page waits. **Settings** offers Oasis green, Midnight indigo, and Ember dusk themes; the choice is stored in browser local storage.

After a failed run, select **Investigate failure** to choose a code-update model and request a diagnosis and fix plan. The selector defaults to the configured primary code-update profile (GitHub Copilot GPT-4.1 in the supplied configuration); local Ollama remains available. The failure report and any follow-up response are sent to the selected model. Retrieved framework excerpts are included only when the framework-context sharing checkbox is enabled. A hosted model requires a separate, unchecked-by-default consent for each investigation request, including every follow-up; consent is cleared after submission. Hosted requests receive local pattern-based redaction and value-free auditing, which cannot guarantee detection of all sensitive data. OASIS can ask a follow-up question if the expected behavior is unclear. Proposed changes are limited to existing source files included in the retrieved context and appear as a diff in an approval dialog. **Approve and apply fix** verifies the files are unchanged since review, then writes the approved changes atomically; rejecting or closing the dialog does not modify the framework. Run the tests again explicitly after an approved fix.

## Multi-model routing

OASIS uses LiteLLM. Its default is GitHub Copilot GPT-4.1 (`github_copilot/gpt-4.1`), covering story analysis, test design, generation, and updates. Local Ollama with `qwen:latest` is also configured as an alternative. Choose only models enabled by the signed-in Copilot account or organization policy.

```powershell
oasis copilot-login
```

On first use, this command starts GitHub's device authorization flow and stores the OAuth credential in LiteLLM's user configuration outside the project. OASIS keeps polling the same device code for up to 10 minutes, so you have time to complete approval. It uses the Copilot subscription and does not require an API key. Do not copy the resulting token into OASIS configuration.

Run `oasis copilot-validate` to confirm that the stored GitHub Copilot sign-in works with the configured Copilot model. It sends one fixed, non-sensitive validation prompt and reports only the selected profile/model and token counts; it never prints the access token or model response.

To query GitHub's personal Copilot premium-request billing report, set `GH_TOKEN` or `GITHUB_TOKEN` to a GitHub token with billing-report access, then run:

```powershell
$env:GH_TOKEN = '<GitHub token with billing-report access>'
oasis copilot-usage YOUR_GITHUB_USERNAME --year 2026 --month 11
```

This calls GitHub's [personal premium-request usage endpoint](https://docs.github.com/en/rest/billing/usage#get-billing-premium-request-usage-report-for-a-user). The report is for billed usage; it does not show remaining included credits or the Copilot settings page's included-credit percentage. GitHub documents this user endpoint for users who purchased a personal Copilot plan, so a Copilot Free account may not be eligible. It does not use or print the separate Copilot sign-in credential.

The UI shows separate model selectors for generation, updates, and failure investigation; each selector contains profiles with the matching capability. Failure investigation uses the `code_update` capability and defaults to the configured primary profile, currently `copilot-gpt-4.1`. OASIS sends each request only to the selected profile and does not silently fall back to another provider. Hosted analysis, generation, updates, and failure investigations are subject to their explicit sharing controls, local pattern-based redaction, and value-free audits. GPT-6 Luna and GPT-6.2 Astra are available through LiteLLM's GitHub Copilot provider's Responses API, but the current OASIS router uses Chat Completions; use a compatible Chat model such as Claude Sonnet 5.5 unless the router is extended.

To configure other models, edit `config\models.json` or copy `config\models.example.json` to a separate file and set `OASIS_MODEL_CONFIG` to its path. Keep credentials out of model profiles. Set `context_window_tokens` on profiles with a known context limit so OASIS can reserve completion capacity and reject oversized prompts before sending them; the built-in Ollama profile assumes 4096 tokens. Set `OASIS_OLLAMA_MODEL` to choose another installed Ollama model. `OASIS_DISABLE_DEFAULT_OLLAMA=1` disables the built-in Ollama profile when no explicit default is configured.

Model requests contain the selected Jira story and optional framework guidance entered in the UI. Retrieved framework source is included only when the framework-context checkbox is enabled. For hosted analysis and generation profiles, detected sensitive values are redacted and a value-free audit is written to `data\logs\model-context-audit.jsonl`; this pattern-based scan is not a guarantee that all confidential content is detected. Set `OASIS_DISABLE_DEFAULT_OLLAMA=1` and leave `config\models.json` empty to use the clearly labeled offline pytest scaffold without a model call.

Each MCP server can also be started independently after installation:

```powershell
oasis-jira-mcp
oasis-generate-mcp
oasis-update-mcp
oasis-run-mcp
```

The orchestrator starts the relevant MCP process on demand.

Repository-scoped Copilot skills for OASIS framework analysis and the Jira, Generate, Update, and Run MCP workflows are maintained under `.github\skills\`. They document tool-specific constraints, development workflow, and approval requirements for agents working in this workspace.

For One RPG-rooted feature generation, follow the existing smoke and module-navigation pattern: open the application, verify the configured URL, then reuse the My Applications dropdown step. That action waits for the visible My Applications link; do not use screenshot-only root headings such as "RPG Social" as runtime readiness checks or wait for "all page objects" to load.
