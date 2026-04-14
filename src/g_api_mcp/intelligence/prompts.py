"""LLM prompt templates for AI-assisted email intelligence features.

The server never calls an LLM directly. Instead, these prompts are returned
as part of tool results so the host Claude can reason about them and optionally
call the appropriate tool with results.
"""


def urgency_scan_prompt(subject: str, snippet: str, message_id: str) -> str:
    """Prompt for AI-assisted urgency/deadline detection."""
    return (
        f"Analyze this email excerpt for urgency and deadlines. Message ID: {message_id}\n\n"
        f"Subject: {subject}\n"
        f"Preview: {snippet[:200]}\n\n"
        "Answer TWO questions with short responses:\n"
        "1. URGENCY (0.0-1.0): How urgent is this? 0=not urgent, 1=extremely urgent.\n"
        "2. DEADLINE: Is there a specific deadline? If yes, what is it (YYYY-MM-DD or 'today'/'tomorrow'/weekday)? "
        "If no, reply 'none'.\n\n"
        "Format: URGENCY: 0.8 | DEADLINE: 2026-04-05"
    )


def meeting_extraction_prompt(subject: str, body_snippet: str, message_id: str) -> str:
    """Prompt for extracting meeting details from an email."""
    return (
        f"Extract meeting/event details from this email. Message ID: {message_id}\n\n"
        f"Subject: {subject}\n"
        f"Content: {body_snippet[:400]}\n\n"
        "If this email contains a meeting request or event invitation, extract:\n"
        "- TITLE: meeting/event name\n"
        "- DATE: YYYY-MM-DD (or 'unspecified')\n"
        "- TIME: HH:MM in 24h (or 'unspecified')\n"
        "- DURATION: minutes (or 'unspecified')\n"
        "- ATTENDEES: comma-separated emails (or 'unspecified')\n"
        "- CONFIDENCE: 0.0-1.0 (how confident this is actually a meeting request)\n\n"
        "If this is NOT a meeting request, reply: NOT_A_MEETING\n\n"
        "Format:\n"
        "TITLE: Weekly Sync\n"
        "DATE: 2026-04-07\n"
        "TIME: 14:00\n"
        "DURATION: 60\n"
        "ATTENDEES: alice@example.com, bob@example.com\n"
        "CONFIDENCE: 0.85"
    )


def inbox_optimization_prompt(
    uncategorized_senders: list[dict],
    existing_labels: list[str],
) -> str:
    """Prompt for AI-assisted inbox optimization suggestions."""
    sender_list = "\n".join(
        f"  - {s['sender']} ({s['count']} emails)" for s in uncategorized_senders[:15]
    )
    label_list = ", ".join(existing_labels[:20])

    return (
        "Help optimize this Gmail inbox. Suggest labels and filters for these high-volume "
        "senders that currently have no label applied.\n\n"
        f"Existing labels: {label_list}\n\n"
        f"Unlabeled high-volume senders:\n{sender_list}\n\n"
        "For each sender, suggest either:\n"
        "a) An existing label to apply (if it fits)\n"
        "b) A new label name to create\n"
        "c) 'skip inbox' if these emails should auto-archive\n\n"
        "Format one line per sender:\n"
        "<sender_email> | <label_or_action> | <rationale>"
    )
