from __future__ import annotations

import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oasis.knowledge import (
    application_context_for_story,
    index_framework,
    knowledge_status,
    list_application_notes,
    retrieve_framework_context,
    save_application_note,
)


class KnowledgeGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        vector_toggle = patch.dict(os.environ, {"OASIS_VECTOR_SEARCH": "disabled"})
        vector_toggle.start()
        self.addCleanup(vector_toggle.stop)

    def test_story_application_context_uses_matching_stored_requirements(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch.dict(os.environ, {
                "OASIS_KNOWLEDGE_DB": str(Path(temporary_directory) / "graph.sqlite3"),
            }):
                save_application_note(
                    "eForms readiness",
                    "The Zensar eForm image is visible at the top after the page loads.",
                )
                save_application_note(
                    "Percipio Library readiness",
                    "The Library tab is visible on the Percipio page.",
                )
                context = application_context_for_story({
                    "id": "ZS0001",
                    "title": "Open eForms",
                    "description": "Open eForms from One RPG.",
                    "acceptanceCriteria": ["eForms Home page successfully loaded"],
                })
                library_context = application_context_for_story({
                    "id": "ZS0002",
                    "title": "Open Percipio Library",
                    "description": "Navigate to the Library tab in Percipio.",
                    "acceptanceCriteria": ["Library is available from Percipio Home."],
                })

        self.assertEqual("One RPG", context["application"]["name"])
        self.assertEqual("eForms", context["targetApplication"])
        self.assertEqual("BASE_URL", context["application"]["entryPointEnvironmentVariable"])
        self.assertEqual(
            "user-provided",
            context["application"]["accessRequirement"]["provenance"],
        )
        self.assertIn(
            "All users have access to One RPG",
            context["application"]["accessRequirement"]["description"],
        )
        self.assertEqual(1, len(context["userProvidedRequirements"]))
        requirement = context["userProvidedRequirements"][0]
        self.assertEqual("user-provided", requirement["provenance"])
        self.assertIn("no separate URL", requirement["description"])
        self.assertIn("Zensar eForm image", requirement["description"])
        self.assertIn("No additional user role", requirement["description"])
        self.assertIn("test must fail", requirement["description"])
        self.assertNotIn("RPG Social", str(requirement))
        self.assertNotIn("start_page_title_assertion", requirement)
        self.assertIn("No alternate behavior is expected", requirement["failure_behavior"])
        self.assertEqual(
            "My Actions",
            requirement["title_assertion"]["expected_visible_text"],
        )
        self.assertEqual("user-provided", context["savedApplicationNotes"][0]["provenance"])
        self.assertIn("Zensar eForm image", context["savedApplicationNotes"][0]["content"])
        self.assertEqual(1, len(context["savedApplicationNotes"]))
        self.assertEqual("Percipio", library_context["targetApplication"])
        self.assertEqual(
            ["Percipio Library readiness"],
            [note["title"] for note in library_context["savedApplicationNotes"]],
        )
        library_requirement = library_context["userProvidedRequirements"][0]
        self.assertEqual(
            context["application"]["accessRequirement"],
            library_context["application"]["accessRequirement"],
        )
        self.assertEqual(
            "screenshot_title_captured_dom_locator_pending",
            library_requirement["validation_status"],
        )
        self.assertIn("My Applications dropdown", library_requirement["navigation_steps"][0])
        self.assertIn(
            "Percipio page title",
            library_requirement["navigation_steps"][2],
        )
        self.assertIn("Library tab or link", library_requirement["navigation_steps"][3])
        self.assertEqual(
            "What would you like to learn today?",
            library_requirement["title_assertions"][0]["expected_visible_text"],
        )
        self.assertEqual(
            "Library",
            library_requirement["title_assertions"][1]["expected_visible_text"],
        )

    def test_indexes_allowlisted_framework_sources_and_retrieves_related_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "RPGAutomation"
            (root / "features").mkdir(parents=True)
            (root / "src" / "pages").mkdir(parents=True)
            (root / "src" / "steps").mkdir(parents=True)
            (root / "playwright" / ".auth").mkdir(parents=True)
            (root / "node_modules").mkdir()
            (root / "reports").mkdir()

            (root / "README.md").write_text(
                "Application: https://private.example/one-rpg",
                encoding="utf-8",
            )
            (root / "package.json").write_text(
                '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
                encoding="utf-8",
            )
            (root / "features" / "smoke.feature").write_text(
                "Feature: One RPG site availability\n"
                "  Scenario: Open the application page\n"
                "    Given I open the application\n"
                "    Then the page should be visible\n",
                encoding="utf-8",
            )
            (root / "src" / "pages" / "OneRpgPage.ts").write_text(
                "export class OneRpgPage {\n"
                "  async open(): Promise<void> {\n"
                "    await this.page.goto(getTestConfig().baseURL);\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "src" / "steps" / "application.steps.ts").write_text(
                'Given("I open the application", async function () {\n'
                "  await new OneRpgPage(this.getPage(), this.getContext()).open();\n"
                "});\n",
                encoding="utf-8",
            )
            (root / ".env").write_text("API_TOKEN=private-test-token", encoding="utf-8")
            (root / "playwright" / ".auth" / "user.json").write_text(
                '{"cookies":["private-auth-state"]}',
                encoding="utf-8",
            )
            (root / "node_modules" / "ignored.ts").write_text(
                "export const secret = 'dependency-content';",
                encoding="utf-8",
            )
            (root / "reports" / "report.feature").write_text(
                "Feature: ignored report",
                encoding="utf-8",
            )

            database = Path(temporary_directory) / "graph.sqlite3"
            metadata_directory = Path(temporary_directory) / "framework-metadata"
            with patch.dict(os.environ, {
                "OASIS_KNOWLEDGE_DB": str(database),
                "OASIS_FRAMEWORK_METADATA_DIR": str(metadata_directory),
            }):
                summary = index_framework(str(root))
                retrieved = retrieve_framework_context(
                    str(root),
                    "One RPG site smoke test case scenario application URL visible",
                    limit=12,
                )
                eforms_navigation = retrieve_framework_context(
                    str(root),
                    "eForms navigation",
                )
                percipio_library = retrieve_framework_context(
                    str(root),
                    "Percipio Library tab",
                )
                tsc_navigation = retrieve_framework_context(
                    str(root),
                    "TSC Portal from applications list after One RPG Home page loads",
                )
                status = knowledge_status(str(root))

            self.assertTrue(summary["indexed"])
            self.assertEqual(5, summary["filesIndexed"])
            self.assertGreater(summary["nodes"], summary["filesIndexed"])
            self.assertGreater(summary["relationships"], 0)
            self.assertTrue(summary["frameworkMetadata"]["metadataComplete"])
            self.assertTrue(summary["frameworkMetadata"]["metadataFingerprint"])
            self.assertTrue(status["indexed"])
            self.assertTrue(retrieved["context"])
            self.assertTrue(
                any(match["kind"] == "test_case" for match in retrieved["matches"])
            )
            self.assertTrue(
                any(match["source"] == "features/smoke.feature" for match in retrieved["matches"])
            )
            self.assertIn("My Applications", eforms_navigation["context"])
            self.assertIn("waitForMyApplicationsReady", eforms_navigation["context"])
            self.assertNotIn("RPG Social", eforms_navigation["context"])
            self.assertIn("Click the My Applications dropdown", eforms_navigation["context"])
            self.assertIn("My Actions", eforms_navigation["context"])
            self.assertIn("provenance: user-provided", eforms_navigation["context"])
            self.assertIn("What would you like to learn today?", percipio_library["context"])
            self.assertIn("newly added Library tab", percipio_library["context"])
            self.assertIn("What would you like to learn today?", percipio_library["context"])
            self.assertIn(
                "'expected_visible_text': 'Library'",
                percipio_library["context"],
            )
            self.assertIn("user-provided requirement", percipio_library["context"].lower())
            self.assertNotIn("RPG Social", tsc_navigation["context"])
            self.assertIn("All Applications", tsc_navigation["context"])
            self.assertIn("User Profile", tsc_navigation["context"])
            self.assertEqual(1, len(list(metadata_directory.glob("*.json"))))
            database_content = database.read_bytes()
            for excluded_value in (
                b"private-test-token",
                b"private-auth-state",
                b"dependency-content",
                b"ignored report",
                b"https://private.example",
            ):
                self.assertNotIn(excluded_value, database_content)

    def test_story_scoped_retrieval_excludes_other_application_flows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "RPGAutomation"
            features = root / "features"
            pages = root / "src" / "pages"
            steps = root / "src" / "steps"
            features.mkdir(parents=True)
            pages.mkdir(parents=True)
            steps.mkdir(parents=True)
            (features / "smoke.feature").write_text(
                "Feature: One RPG site availability\n"
                "  Scenario: Open the application\n"
                "    Given I open the application\n",
                encoding="utf-8",
            )
            (features / "percipio.feature").write_text(
                "Feature: Percipio learning home\n"
                "  Scenario: Open Percipio\n",
                encoding="utf-8",
            )
            (features / "tsc-portal.feature").write_text(
                "Feature: TSC Portal launch\n"
                "  Scenario: Open the TSC Portal\n"
                "    Given I open the application\n"
                "    When I open the My Applications dropdown\n"
                "    Then I open TSC Portal from My Applications\n",
                encoding="utf-8",
            )
            (pages / "OneRpgPage.ts").write_text(
                "export class OneRpgPage {\n"
                "  async open(): Promise<void> {}\n"
                "  async openMyApplications(): Promise<void> {}\n"
                "  async openTscPortal(): Promise<void> {}\n"
                "  async openPercipio(): Promise<void> {}\n"
                "}\n",
                encoding="utf-8",
            )
            (pages / "TscPortalPage.ts").write_text(
                "export class TscPortalPage {\n"
                "  async open(): Promise<void> {}\n"
                "}\n",
                encoding="utf-8",
            )
            (steps / "application.steps.ts").write_text(
                'Given("I open the application", async function () {});\n',
                encoding="utf-8",
            )
            (steps / "tsc-portal.steps.ts").write_text(
                'import { When } from "@cucumber/cucumber";\n'
                'import { OneRpgPage } from "../pages/OneRpgPage.js";\n'
                'When("I open the My Applications dropdown", async function () {\n'
                "  await new OneRpgPage().openMyApplications();\n"
                "});\n"
                'When("I open TSC Portal from My Applications", async function () {\n'
                "  await new OneRpgPage().openTscPortal();\n"
                "});\n",
                encoding="utf-8",
            )
            (root / "package.json").write_text(
                '{"devDependencies":{"@cucumber/cucumber":"^11","playwright":"^1"}}',
                encoding="utf-8",
            )
            (root / "README.md").write_text(
                "The framework also covers Percipio and TSC Portal.",
                encoding="utf-8",
            )
            database = Path(temporary_directory) / "graph.sqlite3"
            metadata_directory = Path(temporary_directory) / "framework-metadata"
            with patch.dict(os.environ, {
                "OASIS_KNOWLEDGE_DB": str(database),
                "OASIS_FRAMEWORK_METADATA_DIR": str(metadata_directory),
            }):
                index_framework(str(root))
                retrieved = retrieve_framework_context(
                    str(root),
                    (
                        "ZS0001 Open eForms One RPG application My Applications "
                        "Zensar eForm image My Actions"
                    ),
                    limit=12,
                    story_id="ZS0001",
                )

        self.assertIn("eForms", retrieved["context"])
        self.assertIn("One RPG site availability", retrieved["context"])
        self.assertNotIn("config/application/one_rpg.yaml", retrieved["context"])
        self.assertIn(
            "OASIS application requirements; not framework evidence",
            retrieved["context"],
        )
        self.assertIn('Given("I open the application"', retrieved["context"])
        self.assertIn("openMyApplications", retrieved["context"])
        self.assertNotIn("openPercipio", retrieved["context"])
        self.assertNotIn("Percipio", retrieved["context"])
        self.assertNotIn("TSC Portal", retrieved["context"])
        sources = {match["source"] for match in retrieved["matches"]}
        self.assertNotIn("features/percipio.feature", sources)
        self.assertIn("features/tsc-portal.feature", sources)
        self.assertNotIn("src/pages/TscPortalPage.ts", sources)
        self.assertNotIn("README.md", sources)
        self.assertIn("src/steps/application.steps.ts", sources)
        self.assertIn("src/steps/tsc-portal.steps.ts", sources)
        self.assertIn(
            'When("I open the My Applications dropdown"',
            retrieved["context"],
        )
        self.assertNotIn(
            "I open TSC Portal from My Applications",
            retrieved["context"],
        )
        self.assertIn("[shared_feature_steps:", retrieved["context"])

    def test_requires_existing_framework_directory_and_supported_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaises((ValueError, OSError)):
                index_framework(str(Path(temporary_directory) / "missing"))

            empty_root = Path(temporary_directory) / "empty"
            empty_root.mkdir()
            with self.assertRaisesRegex(ValueError, "No supported framework source files"):
                index_framework(str(empty_root))

    def test_story_teller_notes_keep_provenance_and_join_graph_rag_retrieval(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "framework"
            (root / "features").mkdir(parents=True)
            (root / "src" / "steps").mkdir(parents=True)
            (root / "features" / "smoke.feature").write_text(
                "Feature: Application smoke\n  Scenario: Open home\n    Given I open the home page\n",
                encoding="utf-8",
            )
            step_file = root / "src" / "steps" / "one-rpg.steps.ts"
            step_file.write_text(
                'When("I open the My Applications dropdown", async function () {});\n',
                encoding="utf-8",
            )
            database = Path(temporary_directory) / "graph.sqlite3"
            metadata_directory = Path(temporary_directory) / "framework-metadata"
            with patch.dict(os.environ, {
                "OASIS_KNOWLEDGE_DB": str(database),
                "OASIS_FRAMEWORK_METADATA_DIR": str(metadata_directory),
            }):
                index_framework(str(root))
                note = save_application_note(
                    "eForms navigation",
                    "For eForms, open One RPG, open My Applications, then select eForms.",
                )
                retrieved = retrieve_framework_context(
                    str(root),
                    "ZS0001 eForms home page successfully loaded",
                )
                notes = list_application_notes()

            self.assertEqual("user-provided", note["provenance"])
            self.assertEqual(1, len(notes))
            self.assertTrue(any(
                match["kind"] == "User-provided application details"
                for match in retrieved["matches"]
            ))
            self.assertTrue(any(
                match["source"] == "src/steps/one-rpg.steps.ts"
                for match in retrieved["matches"]
            ))
            self.assertIn("My Applications dropdown", retrieved["context"])
            self.assertIn("Not independently verified by OASIS", retrieved["context"])

    def test_hybrid_retrieval_indexes_vectors_and_reuses_unchanged_embeddings(self) -> None:
        from oasis.embeddings import EmbeddingMetadata, MODEL_ID

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory) / "framework"
            (root / "features").mkdir(parents=True)
            (root / "src" / "pages").mkdir(parents=True)
            (root / "src" / "steps").mkdir(parents=True)
            (root / "features" / "smoke.feature").write_text(
                "Feature: Account page\n  Scenario: Open home\n",
                encoding="utf-8",
            )
            target_page = root / "src" / "pages" / "OneRpgPage.ts"
            target_page.write_text(
                "export class OneRpgPage { semanticMarker = 'semantic-target'; }",
                encoding="utf-8",
            )
            (root / "src" / "steps" / "one-rpg.steps.ts").write_text(
                'Given("the account page opens", async function () {});',
                encoding="utf-8",
            )
            database = Path(temporary_directory) / "graph.sqlite3"
            metadata_directory = Path(temporary_directory) / "metadata"
            metadata = EmbeddingMetadata(MODEL_ID, "test-revision", 1024)
            target_vector = struct.pack("1024f", 1.0, *([0.0] * 1023))
            other_vector = struct.pack("1024f", -1.0, *([0.0] * 1023))

            def fake_document_embeddings(texts: list[str]):
                return [
                    target_vector if "semantic-target" in text else other_vector
                    for text in texts
                ], metadata

            with (
                patch.dict(os.environ, {
                    "OASIS_KNOWLEDGE_DB": str(database),
                    "OASIS_FRAMEWORK_METADATA_DIR": str(metadata_directory),
                    "OASIS_VECTOR_SEARCH": "enabled",
                }),
                patch("oasis.embeddings.embedding_metadata", return_value=metadata),
                patch(
                    "oasis.embeddings.embed_documents",
                    side_effect=fake_document_embeddings,
                ) as embed_documents,
                patch(
                    "oasis.embeddings.embed_query",
                    return_value=(target_vector, metadata),
                ),
            ):
                first_index = index_framework(str(root))
                second_index = index_framework(str(root))
                retrieved = retrieve_framework_context(
                    str(root),
                    "zyzzyva",
                )

        self.assertEqual("ready", first_index["vectorSearch"]["status"])
        self.assertGreater(first_index["vectorSearch"]["embeddingCount"], 0)
        self.assertEqual(
            first_index["vectorSearch"]["embeddingCount"],
            second_index["vectorSearch"]["reusedVectors"],
        )
        embed_documents.assert_called_once()
        self.assertEqual("hybrid", retrieved["retrievalMode"])
        self.assertEqual("ready", retrieved["vectorSearch"]["status"])
        self.assertTrue(any(
            match["source"] == "src/pages/OneRpgPage.ts"
            and "semantic" in match["retriever"]
            for match in retrieved["matches"]
        ))


if __name__ == "__main__":
    unittest.main()
