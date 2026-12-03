---
name: oasis-feedback-flywheel
description: Build OASIS feedback, retrieval, model-routing, and learning features with auditable QA evidence.
---

# OASIS Feedback Flywheel

Use this skill when changing retrieval, generation routing, QA feedback, model evaluation, or learned automation behavior.

## Evidence and label rules

- Treat a generated artifact as a proposal until a QA reviewer approves that exact file.
- Keep review decisions separate from execution outcomes. Approval is a weak positive signal; skip/reject is not proof that the artifact is technically wrong.
- A run outcome is attributable to an artifact only when the exact approved file hash and selected feature path match the report. A failed run alone does not establish a generation defect; environment, application, and test failures must remain distinguishable.
- Store event provenance, model/retriever versions, framework fingerprints, artifact hashes, and timestamps. Do not infer labels from missing data or silently turn ambiguous outcomes into negative examples.
- Keep training/evaluation splits grouped by story and framework version to prevent near-duplicate leakage. Report sample counts, uncertainty, calibration, and measured error rates; never use an LLM's self-reported confidence as a calibrated probability.

## Retrieval and routing rules

- Preserve lexical retrieval for exact code identifiers and graph traversal for verified framework relationships. Add vector search as a complementary candidate source, not a replacement.
- Use the same pinned embedding model and preprocessing for indexing and queries. Rebuild stale vectors when source hashes or embedding revisions change; surface vector unavailability and lexical fallback explicitly.
- Preserve source paths and node types through fusion and graph expansion. Retrieved similarity is not evidence that a code path implements the requested behavior.
- Route to learned generation only when offline, held-out evaluation demonstrates calibrated quality for the relevant framework/story segment and the deployment threshold is met. If not ready, route to the configured LLM.
- Apply the same deterministic quality gate to every candidate source. No ML route may bypass evidence, path, preservation, security, or per-file approval checks.

## Privacy and rollout

- Keep feedback records, embeddings, and run metadata in the local store. Model inference is separate: story analysis and generation route through the configured profile, with hosted routing enabled by the web UI for hosted profiles; generation excerpts additionally require framework-context sharing. Do not describe those flows as having a separate hosted-only per-request consent checkbox. Hosted updates and failure investigations use `code_update` and require fresh, one-request consent, including for every follow-up; model profile selection alone is not consent for those flows. OASIS has no training-provider path; do not imply that prompts are used for training.
- Avoid retaining raw prompts and logs. The current SQLite ledger stores story embeddings rather than raw story text, plus hashes, relative paths, review decisions, structured quality checks, model identifiers, and run metadata. It persists artifact content only after QA approval so that an exact passing run can qualify it as a future local example; it never stores stdout/stderr.
- Make feedback durable, versioned, exportable, and deletable. Surface storage failures instead of claiming a decision was learned.
- Introduce learned routes in shadow mode first, compare them against the incumbent route, then use a bounded canary with rollback. Continue QA review until the measured process explicitly supports reducing it.
- Do not claim that embeddings, an accepted artifact, or a passing run proves semantic correctness or eliminates QA responsibility.

## Current implementation boundary

- Feedback is stored locally at `data/feedback/feedback.sqlite3` (override with `OASIS_FEEDBACK_DB`), uses SQLite `user_version` for schema versioning, and is summarized by framework in the dashboard. Generation cases, candidate quality checks, one-file QA decisions, and run outcomes are instrumented; Update and failure-repair review decisions are not yet part of this ledger.
- A run is a verified positive only when its feature path and SHA-256 match the exact approved artifact. Other failures remain unclassified, and the dashboard must continue to label learned routing as disabled until a separately validated held-out calibration gate exists.
- Retrieval now combines FTS5/BM25, local Qwen3-Embedding-0.6B vectors in SQLite, reciprocal-rank fusion, and graph expansion. If vector indexing or inference is unavailable, report it and fall back explicitly to keyword/graph retrieval.
- Future generation may retrieve only same-framework, exact-approved, exact-hash, passing-run artifacts as local examples; label them as patterns, not authoritative application evidence, and include them in a model request only when framework-context sharing is enabled.
- This experience memory is not a fine-tuned local code generator. Keep learned-model routing disabled until a separately implemented model has enough trustworthy, diverse labels and passes held-out calibration and shadow evaluation.
