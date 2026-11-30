from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock

from oasis.models import ModelCompletion
from oasis.story_analysis import analyze_story


class StoryAnalysisTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.story = {
            "id": "RPG-101",
            "title": "Create character",
            "description": "As a player, I want to create a character.",
            "acceptanceCriteria": [
                "A player can enter a character name.",
                "A player can choose a character class.",
            ],
            "status": "Ready",
        }
        self.router = type("Router", (), {})()
        self.router.complete = AsyncMock(return_value=ModelCompletion(
            content=(
                '{"summary":"The story defines character creation.",'
                '"criteria":['
                '{"criterion":"A player can enter a character name.",'
                '"test_focus":"Verify the name entry requirement.", "unknowns":[]},'
                '{"criterion":"A player can choose a character class.",'
                '"test_focus":"Verify the class choice requirement.", "unknowns":[]}],'
                '"questions":[]}'
            ),
            profile="local",
            model="test-model",
        ))

    async def test_analysis_preserves_story_acceptance_criteria(self) -> None:
        result = await analyze_story(self.story, model_router=self.router)

        self.assertEqual(self.story["acceptanceCriteria"], [
            item["criterion"] for item in result["criteria"]
        ])
        self.assertEqual("local", result["modelProfile"])
        self.router.complete.assert_awaited_once()
        call = self.router.complete.await_args
        self.assertEqual("json_schema", call.kwargs["response_format"]["type"])
        self.assertEqual(900, call.kwargs["max_tokens"])

    async def test_analysis_rejects_model_output_that_changes_criteria(self) -> None:
        self.router.complete.return_value = ModelCompletion(
            content='{"summary":"Made up", "criteria":[], "questions":[]}',
            profile="local",
            model="test-model",
        )

        with self.assertRaisesRegex(ValueError, "did not preserve"):
            await analyze_story(self.story, model_router=self.router)

    async def test_analysis_prompt_uses_stored_application_context_to_resolve_known_details(self) -> None:
        story = {
            "id": "ZS0001",
            "title": "Open eForms",
            "description": "Open the eForms module from One RPG.",
            "acceptanceCriteria": ["eForms Home page successfully loaded"],
            "status": "Unspecified",
        }
        application_context = {
            "application": {
                "name": "One RPG",
                "entryPointEnvironmentVariable": "BASE_URL",
            },
            "userProvidedRequirements": [{
                "name": "User-provided eForms navigation",
                "description": (
                    "eForms is a module with no separate URL. Use One RPG BASE_URL, "
                    "navigate through My Applications, and assert the Zensar eForm image "
                    "at the top. No additional role is required; failure to load must fail."
                ),
                "provenance": "user-provided",
            }],
            "savedApplicationNotes": [],
        }
        self.router.complete.return_value = ModelCompletion(
            content=(
                '{"summary":"Open the eForms module and verify its readiness signal.",'
                '"criteria":[{"criterion":"eForms Home page successfully loaded",'
                '"test_focus":"Verify the Zensar eForm image is visible at the top.",'
                '"unknowns":["What are the exact UI labels or selectors for My Applications '
                'and eForms?","How should the test confirm the Zensar eForm image is visible '
                '(e.g., alt text or image source)?","Are there expected loading times or '
                'asynchronous behaviors?"]}],"questions":["What are the exact UI labels or '
                'selectors for My Applications and eForms?","How should the test confirm the '
                'Zensar eForm image is visible (e.g., alt text or image source)?","Are there '
                'expected loading times or asynchronous behaviors?","What is the eForms URL?",'
                '"What defines successful eForms page load?","Which user role is needed?",'
                '"What should happen if the page fails to load?"]}'
            ),
            profile="local",
            model="test-model",
        )

        result = await analyze_story(
            story,
            model_router=self.router,
            application_context=application_context,
        )

        prompts = self.router.complete.await_args.kwargs
        self.assertIn("without asking the user to repeat them", prompts["system_prompt"])
        self.assertIn("no separate URL", prompts["user_prompt"])
        self.assertIn("Zensar eForm image", prompts["user_prompt"])
        self.assertIn("No additional role is required", prompts["user_prompt"])
        self.assertIn("must fail", prompts["user_prompt"])
        self.assertEqual([], result["questions"])
        self.assertEqual([], result["criteria"][0]["unknowns"])
        self.assertEqual(2, len(result["implementationNotes"]))
        self.assertTrue(any("locators" in note for note in result["implementationNotes"]))
        self.assertTrue(any("wait and expect" in note for note in result["implementationNotes"]))

    async def test_analysis_keeps_unanswered_product_questions(self) -> None:
        story = {
            "id": "RPG-101",
            "title": "Open the application",
            "description": "Open the application.",
            "acceptanceCriteria": ["A character can be created."],
        }
        self.router.complete.return_value = ModelCompletion(
            content=(
                '{"summary":"Open the application.",'
                '"criteria":[{"criterion":"A character can be created.",'
                '"test_focus":"Verify character creation.",'
                '"unknowns":["Which application route should the test use?"]}],'
                '"questions":["Which application route should the test use?"]}'
            ),
            profile="local",
            model="test-model",
        )

        result = await analyze_story(story, model_router=self.router)

        self.assertEqual(
            ["Which application route should the test use?"],
            result["questions"],
        )
        self.assertEqual(
            ["Which application route should the test use?"],
            result["criteria"][0]["unknowns"],
        )
        self.assertEqual([], result["implementationNotes"])

    async def test_uninspected_browser_title_is_not_asked_when_visible_heading_is_specified(
        self,
    ) -> None:
        story = {
            "id": "ZS0001",
            "title": "Open eForms",
            "description": "Open eForms from One RPG.",
            "acceptanceCriteria": ["eForms Home page successfully loaded"],
        }
        question = "What is the expected browser document title for the eForms page?"
        self.router.complete.return_value = ModelCompletion(
            content=(
                '{"summary":"Open eForms and verify its visible heading.",'
                '"criteria":[{"criterion":"eForms Home page successfully loaded",'
                '"test_focus":"Verify the My Actions heading.",'
                '"unknowns":["The browser document title has not been inspected."]}],'
                f'"questions":["{question}"]}}'
            ),
            profile="local",
            model="test-model",
        )
        application_context = {
            "userProvidedRequirements": [{
                "title_assertion": {
                    "target": "visible_page_heading",
                    "expected_visible_text": "My Actions",
                },
                "browser_document_title_status": "not_inspected",
                "provenance": "user-provided",
            }],
        }

        result = await analyze_story(
            story,
            model_router=self.router,
            application_context=application_context,
        )

        self.assertEqual([], result["questions"])
        self.assertEqual([], result["criteria"][0]["unknowns"])
        self.assertTrue(any(
            "visible page heading" in note and "uninspected" in note
            for note in result["implementationNotes"]
        ))
        self.assertIn(
            "browser document title when the context specifies a screenshot-backed visible page",
            self.router.complete.await_args.kwargs["system_prompt"],
        )

    async def test_browser_title_question_is_preserved_without_matching_context(self) -> None:
        story = {
            "id": "RPG-101",
            "title": "Open the application",
            "description": "Open the application.",
            "acceptanceCriteria": ["A player can enter a character name."],
        }
        question = "What is the expected browser document title?"
        self.router.complete.return_value = ModelCompletion(
            content=(
                '{"summary":"Open the application.",'
                '"criteria":[{"criterion":"A player can enter a character name.",'
                '"test_focus":"Verify name entry.", "unknowns":[]}],'
                f'"questions":["{question}"]}}'
            ),
            profile="local",
            model="test-model",
        )

        result = await analyze_story(story, model_router=self.router)

        self.assertEqual([question], result["questions"])

    async def test_analysis_uses_global_access_and_navigation_failure_requirements(self) -> None:
        story = {
            "id": "ZS0001",
            "title": "Open eForms",
            "description": "Open eForms from One RPG.",
            "acceptanceCriteria": ["eForms Home page successfully loaded"],
        }
        questions = [
            "Does the user need a specific role to access One RPG?",
            "Is there any expected behavior if the My Applications dropdown or eForms option is missing or disabled?",
            "What should happen if the Percipio login button is disabled?",
        ]
        self.router.complete.return_value = ModelCompletion(
            content=(
                '{"summary":"Open eForms from One RPG.",'
                '"criteria":[{"criterion":"eForms Home page successfully loaded",'
                '"test_focus":"Verify the eForms page loads.",'
                '"unknowns":['
                '"Does the user need a specific role to access One RPG?",'
                '"Is there any expected behavior if the My Applications dropdown or eForms option is missing or disabled?",'
                '"What should happen if the Percipio login button is disabled?"'
                ']}],'
                f'"questions":{json.dumps(questions)}}}'
            ),
            profile="local",
            model="test-model",
        )
        application_context = {
            "application": {
                "accessRequirement": {
                    "description": (
                        "All users have access to One RPG; no specific user role is needed."
                    ),
                    "provenance": "user-provided",
                },
            },
            "userProvidedRequirements": [{
                "failure_behavior": (
                    "No alternate behavior is expected. If the My Applications dropdown "
                    "or eForms option is missing or disabled, the requested navigation "
                    "cannot complete and the acceptance criterion must fail."
                ),
                "provenance": "user-provided",
            }],
        }

        result = await analyze_story(
            story,
            model_router=self.router,
            application_context=application_context,
        )

        self.assertEqual(
            ["What should happen if the Percipio login button is disabled?"],
            result["questions"],
        )
        self.assertEqual(
            ["What should happen if the Percipio login button is disabled?"],
            result["criteria"][0]["unknowns"],
        )
        prompt = self.router.complete.await_args.kwargs["system_prompt"]
        self.assertIn("all users have access to One RPG", prompt)
        self.assertIn("missing or disabled navigation control must", prompt)


if __name__ == "__main__":
    unittest.main()
