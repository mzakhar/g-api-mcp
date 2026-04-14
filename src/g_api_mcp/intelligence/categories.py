"""AI-driven email category detection (3-phase pipeline).

Phase 1: DB pattern lookup — match sender email/domain against category_patterns table.
Phase 2: Heuristic rules — built-in taxonomy via header signals, subject regex, sender patterns.
Phase 3: LLM-assisted (opt-in) — returns a prompt string for the host Claude to evaluate;
         result is written back to category_patterns for future use.
"""

import re
from typing import Optional

from ..state import repositories
from ..state.models import CategoryPattern

# ---------------------------------------------------------------------------
# Built-in category taxonomy
# ---------------------------------------------------------------------------

_HEURISTIC_CATEGORIES: dict[str, dict] = {
    "Newsletters": {
        "header_signals": ["list-unsubscribe", "list-id", "x-mailer-lid"],
        "subject_patterns": [
            r"\bnewsletter\b", r"\bdigest\b", r"\bweekly\s+round.?up\b",
            r"\bunsubscribe\b", r"\bweekly\s+update\b", r"\bmonthly\s+update\b",
        ],
        "sender_patterns": [
            r"news(letter)?@", r"digest@", r"updates@", r"noreply@.*\.(com|org|io)$",
        ],
    },
    "Receipts": {
        "header_signals": [],
        "subject_patterns": [
            r"\b(order|purchase)\s+confirm", r"\breceipt\b", r"\binvoice\b",
            r"\byour\s+(order|purchase|subscription)\b", r"\bpayment\s+confirm",
            r"\bcharge\s+of\b", r"\btransaction\s+confirm", r"\bship(ping|ped)\b",
        ],
        "sender_patterns": [
            r"orders?@", r"billing@", r"receipts?@", r"noreply@.*shop",
            r"@(amazon|ebay|etsy|shopify|stripe|paypal|square|venmo|zelle)\.",
        ],
    },
    "Notifications": {
        "header_signals": ["x-github-reason", "x-gitlab-project", "x-jira-", "x-pagerduty"],
        "subject_patterns": [
            r"\b(pull request|pr\s+#\d+|merged|commit|pipeline|build)\b",
            r"\bnotif(ication|ied)\b", r"\balert\b", r"\bincident\b",
        ],
        "sender_patterns": [
            r"notifications?@github\.", r"@gitlab\.", r"noreply@github\.",
            r"notifications?@jira\.", r"alerts?@", r"no-?reply@",
        ],
    },
    "Finance": {
        "header_signals": [],
        "subject_patterns": [
            r"\b(bank\s+)?statement\b", r"\baccount\s+balance\b",
            r"\b(wire\s+)?transfer\b", r"\bach\s+", r"\bdebit\b",
            r"\bcredit\s+card\b", r"\btax\s+(return|form|document)\b",
            r"\bw-?2\b", r"\b1099\b",
        ],
        "sender_patterns": [
            r"@(chase|wellsfargo|bankofamerica|bofa|schwab|fidelity|vanguard|tdameritrade)\.",
            r"@(irs\.gov|treasury\.gov)", r"no-?reply@.*bank",
        ],
    },
    "Travel": {
        "header_signals": [],
        "subject_patterns": [
            r"\bitinerary\b", r"\bbooking\s+confirm", r"\bflight\s+(confirm|detail|update)\b",
            r"\bhotel\s+(reserv|confirm|booking)\b", r"\bcheck.?in\b",
            r"\bboarding\s+pass\b", r"\breservation\b", r"\btrip\s+(detail|confirm)\b",
        ],
        "sender_patterns": [
            r"@(delta|united|american|southwest|jetblue|alaska|spirit)\.",
            r"@(marriott|hilton|hyatt|ihg|airbnb|vrbo|booking|expedia|hotels)\.",
            r"reservations?@", r"bookings?@",
        ],
    },
    "Social": {
        "header_signals": [],
        "subject_patterns": [
            r"\bconnected on\b", r"\binvitation to connect\b", r"\bfollowed you\b",
            r"\bcommented on\b", r"\bmentioned you\b",
        ],
        "sender_patterns": [
            r"@(linkedin|twitter|x\.com|facebook|instagram|pinterest|tiktok|snapchat|meetup|eventbrite)\.",
            r"notifications?@linkedin\.", r"noreply@twitter\.", r"noreply@facebook\.",
        ],
    },
    "Marketing": {
        "header_signals": ["x-campaignid", "x-sg-eid", "x-mailgun-tag"],
        "subject_patterns": [
            r"\b(sale|deal|offer|discount|promo|coupon|limited\s+time)\b",
            r"\b\d+%\s+off\b", r"\bfree\s+shipping\b", r"\bblack\s+friday\b",
            r"\bcyber\s+monday\b", r"\bflash\s+sale\b",
        ],
        "sender_patterns": [
            r"marketing@", r"promo@", r"deals@", r"offers@",
            r"@(mailchimp|sendgrid|klaviyo|hubspot|constant.contact)\.",
        ],
    },
    "Calendar/Meetings": {
        "header_signals": ["content-type: text/calendar"],
        "subject_patterns": [
            r"\binvit(ation|ed)\b", r"\bmeeting\s+(request|invite)\b",
            r"\bschedule(d)?\s+a\s+meeting\b", r"\baccepted\b.*\binvitation\b",
            r"\bdeclined\b.*\binvitation\b", r"\bcalendar\s+invite\b",
        ],
        "sender_patterns": [
            r"calendar-notification@google\.", r"invites@calendar\.",
            r"no-?reply@.*calendar",
        ],
    },
}


# ---------------------------------------------------------------------------
# Classifier
# ---------------------------------------------------------------------------

def _check_headers(raw_headers: list[dict], signals: list[str]) -> bool:
    """Check if any header names contain the given signal strings."""
    header_names = {h.get("name", "").lower() for h in raw_headers}
    return any(sig.lower() in " ".join(header_names) for sig in signals)


def _check_subject(subject: str, patterns: list[str]) -> bool:
    return any(re.search(p, subject, re.IGNORECASE) for p in patterns)


def _check_sender(sender: str, patterns: list[str]) -> bool:
    return any(re.search(p, sender, re.IGNORECASE) for p in patterns)


def classify_message(
    msg: dict,
    raw_headers: Optional[list[dict]] = None,
) -> tuple[str, float]:
    """
    Classify a parsed message into a category.

    Returns:
        (category_name, confidence) — confidence in [0.0, 1.0].
        Returns ('Personal', 0.3) if no category matches.
    """
    subject = msg.get("subject", "")
    from_field = msg.get("from", "")
    snippet = msg.get("snippet", "")
    headers = raw_headers or []

    # Phase 1: DB pattern lookup
    from ..utils.email_parser import parse_address_list
    sender_emails = parse_address_list(from_field)
    sender_email = sender_emails[0] if sender_emails else from_field
    sender_domain = sender_email.split("@")[-1] if "@" in sender_email else ""

    for pattern_type, pattern_value in [
        ("sender_email", sender_email),
        ("sender_domain", sender_domain),
        ("subject_regex", subject),
    ]:
        pattern = repositories.get_category_pattern(pattern_type, pattern_value)
        if pattern and pattern.confidence >= 0.7:
            return pattern.category_name, min(1.0, pattern.confidence)

    # Phase 2: heuristic rules
    best_category = "Personal"
    best_score = 0.0

    for category, rules in _HEURISTIC_CATEGORIES.items():
        match_score = 0.0

        if rules["header_signals"] and _check_headers(headers, rules["header_signals"]):
            match_score += 0.5

        if rules["subject_patterns"] and _check_subject(subject, rules["subject_patterns"]):
            match_score += 0.4

        if rules["sender_patterns"] and _check_sender(sender_email, rules["sender_patterns"]):
            match_score += 0.4

        match_score = min(1.0, match_score)
        if match_score > best_score:
            best_score = match_score
            best_category = category

    if best_score >= 0.4:
        # Persist the pattern for future fast lookup
        if sender_domain and best_score >= 0.6:
            repositories.save_category_pattern(
                CategoryPattern(
                    pattern_type="sender_domain",
                    pattern_value=sender_domain,
                    category_name=best_category,
                    confidence=best_score,
                )
            )
        return best_category, best_score

    return "Personal", 0.3


def build_llm_classification_prompt(msg: dict) -> str:
    """Build a prompt for LLM-assisted category classification.

    The host Claude should evaluate this and call gmail_categorize_messages
    with the result. Only send subject, sender name/domain, and snippet —
    never the full body.
    """
    subject = msg.get("subject", "")
    from_field = msg.get("from", "")
    snippet = (msg.get("snippet") or "")[:120]
    message_id = msg.get("id", "")

    from ..utils.email_parser import parse_address_list
    sender_emails = parse_address_list(from_field)
    sender_email = sender_emails[0] if sender_emails else from_field
    sender_domain = sender_email.split("@")[-1] if "@" in sender_email else sender_email

    categories = list(_HEURISTIC_CATEGORIES.keys()) + ["Personal", "Work", "Other"]

    return (
        f"Classify this email into one category. Message ID: {message_id}\n\n"
        f"From: {from_field} (domain: {sender_domain})\n"
        f"Subject: {subject}\n"
        f"Preview: {snippet}\n\n"
        f"Available categories: {', '.join(categories)}\n\n"
        "Reply with ONLY: <category_name> | <confidence 0.0-1.0>\n"
        "Example: Newsletters | 0.92"
    )
