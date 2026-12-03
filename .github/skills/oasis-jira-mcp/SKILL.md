---
name: oasis-jira-mcp
description: Read and present mocked One RPG user stories from OASIS Jira MCP.
---

# OASIS Jira MCP

Use `get_user_story` to fetch a requested mocked Jira key, or `list_user_stories` to browse the local mocked Jira fixture.

- Pass a status filter only when the user requests one.
- Preserve story IDs, status, title, description, and acceptance criteria from the tool response.
- In the UI, fetch and analyse a story before enabling its Generate action. Treat the Jira record as authoritative for ticket fields, but keep Story Teller notes as separate, user-provided application requirements; never rewrite notes as Jira facts or as independently verified behavior.
- Ask only about unresolved product behavior absent from both Jira and matched application requirements. Do not ask for selectors, accessible names, image source paths, waits, timeouts, or framework steps; route those implementation details to Generate/Run and expose any unverified locator as an implementation note.
- When the application schema specifies a screenshot-backed `visible_page_heading` and marks the browser document title as uninspected, do not ask for a browser-tab/document title. Use the specified visible heading as the assertion and preserve the uninspected title as an implementation note.
- Apply One RPG's user-provided application-wide access rule to every story: all users have access and no specific role is required. For eForms, a missing or disabled My Applications dropdown or eForms option has no alternate behavior; treat the requested navigation criterion as failed rather than asking a follow-up.
- Do not invent stories, acceptance criteria, or claim that this MCP reads a live Jira instance.
- The local fixture's current keys are ZS0001, ZS0002, and ZS003. Preserve its explicit `Unspecified` status and empty acceptance-criteria lists; do not fill in missing Jira fields.
- Use the exact returned story record for analysis and generation proposals.
- When a framework is selected, present only scenarios, page-object method names, and call links returned by the static inventory. The scanner does not extract selector/property definitions; state this limitation.
- Scenario Outline example rows are not expanded into executable case instances by the current inventory; do not imply otherwise.
- Keep Story Teller content visibly separate from Jira facts and label it as user-provided application knowledge. When generation is requested, pass relevant notes to Generate MCP as requested behavior without asking the user to repeat their saved navigation; see `oasis-generate-mcp`.
- Fetch-and-analyse must pass the matching One RPG application-schema requirements and relevant saved Story Teller notes to story analysis. Ask only for necessary product facts absent from both sources; a stored host-app route, readiness signal, prerequisite answer, or failure behavior already answers that question.
- Story analysis sends the selected Jira story and matched application requirements to the configured `story_analysis` profile. The web UI sets `allow_cloud_sharing` when that profile is hosted; it does not collect a separate per-request hosted-consent checkbox for story analysis. Do not claim that it does. Hosted requests receive local pattern-based redaction and value-free auditing; redaction is best-effort, not a guarantee.
