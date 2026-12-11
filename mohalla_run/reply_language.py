"""Explicit customer language preferences for outbound drafts."""
import re


def requested_language(text):
    match = re.fullmatch(
        r"(?:please\s+)?(?:(?:talk|speak|reply|respond|answer)(?:\s+to me)?\s+"
        r"(?:in\s+)?|switch\s+to\s+)?(english|roman urdu)(?:\s+please)?[.!?]*",
        text.strip(), re.IGNORECASE,
    )
    if match:
        return "en" if match.group(1).lower() == "english" else "roman"
    return None


def prefers_english(connection, customer_id):
    row = connection.execute(
        "SELECT language FROM customer_reply_preferences WHERE customer_id=?", (customer_id,)
    ).fetchone()
    return row is not None and row["language"] == "en"


def save_language(connection, customer_id, language):
    connection.execute(
        "INSERT INTO customer_reply_preferences(customer_id, language) VALUES (?, ?) "
        "ON CONFLICT(customer_id) DO UPDATE SET language=excluded.language",
        (customer_id, language),
    )


def reports_repetition(text):
    return bool(re.search(
        r"\bsame (?:message|reply|response)\b|\b(?:you(?:'re| are) )?keep(?:s)? repeating\b",
        text, re.IGNORECASE,
    ))
