from __future__ import annotations

import unittest

from oasis.security import redact_sensitive_text, redact_sensitive_text_with_report


class SensitivePromptRedactionTests(unittest.TestCase):
    def test_redacts_credentials_tokens_private_keys_and_common_identifiers(self) -> None:
        prompt = "\n".join(
            (
                'api_key = "api-secret"',
                "Authorization: Bearer abc.def.ghi",
                "Bearer second.secret.value",
                "https://service-user:service-password@example.test/path",
                "https://example.test/?access_token=query-secret",
                "-----BEGIN PRIVATE KEY-----\nprivate-key-data\n-----END PRIVATE KEY-----",
                "Contact person@example.com, SSN 123-45-6789, card 4111 1111 1111 1111.",
            )
        )

        redacted, categories = redact_sensitive_text(prompt)

        for value in (
            "api-secret",
            "abc.def.ghi",
            "second.secret.value",
            "service-user",
            "service-password",
            "query-secret",
            "private-key-data",
            "person@example.com",
            "123-45-6789",
            "4111 1111 1111 1111",
        ):
            self.assertNotIn(value, redacted)
        self.assertEqual(
            [
                "access_token",
                "credential",
                "email_address",
                "government_id",
                "payment_card",
                "private_key",
            ],
            categories,
        )

    def test_preserves_ordinary_test_data_and_non_sensitive_numbers(self) -> None:
        prompt = "Use test user member-1042 and build 1.2.3.4."

        redacted, categories = redact_sensitive_text(prompt)

        self.assertEqual(prompt, redacted)
        self.assertEqual([], categories)

    def test_redaction_report_counts_values_without_returning_them(self) -> None:
        prompt = 'secret="first" secret="second" email="person@example.com"'

        redacted, counts = redact_sensitive_text_with_report(prompt)

        self.assertNotIn("first", redacted)
        self.assertNotIn("second", redacted)
        self.assertNotIn("person@example.com", redacted)
        self.assertEqual({"credential": 2, "email_address": 1}, counts)


if __name__ == "__main__":
    unittest.main()
