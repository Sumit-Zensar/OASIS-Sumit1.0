from __future__ import annotations

import re


PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
SENSITIVE_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?P<prefix>["']?[\w.-]*(?:password|passwd|secret|api[_-]?key|access[_-]?token|
    refresh[_-]?token|authorization|auth|cookie|credential|private[_-]?key)
    ["']?\s*[:=]\s*)
    (?:Bearer\s+\S+|"[^"]*"|'[^']*'|[^\s,;]+)
    """
)
SENSITIVE_QUERY_VALUE = re.compile(
    r"(?i)([?&][^=?&#]*(?:token|key|secret|password)[^=?&#]*=)[^&#\s]+"
)
URL_CREDENTIAL = re.compile(r"(?i)(https?://)[^/\s@]+@")
BEARER_VALUE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
JWT_VALUE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
)
KNOWN_ACCESS_TOKEN = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"glpat-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[0-9A-Za-z_-]{35}|"
    r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}|sk_(?:live|test)_[A-Za-z0-9]{16,})\b"
)
EMAIL_ADDRESS = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
US_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
CREDIT_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _is_luhn_valid(value: str) -> bool:
    digits = [int(character) for character in value if character.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


def redact_sensitive_text_with_report(text: str) -> tuple[str, dict[str, int]]:
    categories: dict[str, int] = {}

    def replace(pattern: re.Pattern[str], category: str, replacement: str) -> None:
        nonlocal text
        text, count = pattern.subn(replacement, text)
        if count:
            categories[category] = categories.get(category, 0) + count

    replace(PRIVATE_KEY, "private_key", "[REDACTED PRIVATE KEY]")
    replace(SENSITIVE_ASSIGNMENT, "credential", r"\g<prefix>[REDACTED]")
    replace(SENSITIVE_QUERY_VALUE, "credential", r"\1[REDACTED]")
    replace(URL_CREDENTIAL, "credential", r"\1[REDACTED]@")
    replace(BEARER_VALUE, "access_token", "Bearer [REDACTED]")
    replace(JWT_VALUE, "access_token", "[REDACTED TOKEN]")
    replace(KNOWN_ACCESS_TOKEN, "access_token", "[REDACTED TOKEN]")
    replace(EMAIL_ADDRESS, "email_address", "[REDACTED EMAIL]")
    replace(US_SSN, "government_id", "[REDACTED ID]")

    def redact_card(match: re.Match[str]) -> str:
        if not _is_luhn_valid(match.group()):
            return match.group()
        categories["payment_card"] = categories.get("payment_card", 0) + 1
        return "[REDACTED CARD]"

    text = CREDIT_CARD_CANDIDATE.sub(redact_card, text)
    return text, categories


def redact_sensitive_text(text: str) -> tuple[str, list[str]]:
    redacted, categories = redact_sensitive_text_with_report(text)
    return redacted, sorted(categories)
