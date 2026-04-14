"""Sender engagement pattern learning via Exponential Moving Average (EMA).

Engagement score (0.0–1.0) for each sender is updated on every recorded interaction.
New senders start at 0.5 (neutral). Scores drift 5%/day toward 0.5 when idle.

Formula:
    new_score = clamp(ALPHA * (current + delta) + (1 - ALPHA) * current, 0.0, 1.0)
"""

import sys
from datetime import datetime, timezone
from typing import Optional

from ..config import ENGAGEMENT_ALPHA, ENGAGEMENT_DECAY_PER_DAY
from ..state import repositories
from ..state.models import SenderStats

# Engagement event weights
WEIGHTS: dict[str, float] = {
    "replied":        +0.25,
    "starred":        +0.20,
    "opened":         +0.10,
    "clicked_link":   +0.05,
    "quick_archived": -0.10,
    "trashed_unread": -0.20,
}


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _ema_update(current: float, delta: float) -> float:
    raw = current + delta
    return _clamp(ENGAGEMENT_ALPHA * raw + (1 - ENGAGEMENT_ALPHA) * current)


def _apply_idle_decay(score: float, last_date_str: Optional[str]) -> float:
    """Drift score toward 0.5 based on days since last interaction."""
    if not last_date_str:
        return score
    try:
        last = datetime.fromisoformat(last_date_str)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        days_idle = max(0.0, (datetime.now(timezone.utc) - last).total_seconds() / 86400)
        # Each idle day: score moves 5% toward 0.5
        for _ in range(int(days_idle)):
            score = score + ENGAGEMENT_DECAY_PER_DAY * (0.5 - score)
        return _clamp(score)
    except Exception:
        return score


def record_engagement(
    sender_email: str,
    engagement_type: str,
    display_name: Optional[str] = None,
    email_date: Optional[str] = None,
) -> tuple[float, float]:
    """
    Record a user engagement event and update the sender's score.

    Args:
        sender_email: The sender's email address.
        engagement_type: One of: opened, replied, starred, clicked_link,
                         quick_archived, trashed_unread.
        display_name: Display name for new senders.
        email_date: Date string of the email (for updating last_email_date).

    Returns:
        (old_score, new_score) tuple.
    """
    delta = WEIGHTS.get(engagement_type, 0.0)
    if engagement_type not in WEIGHTS:
        print(
            f"[patterns] Unknown engagement type '{engagement_type}', ignoring.",
            file=sys.stderr,
        )

    now_str = datetime.now(timezone.utc).isoformat()
    sender = repositories.get_sender(sender_email)

    if sender is None:
        sender = SenderStats(
            email=sender_email,
            display_name=display_name,
            engagement_score=0.5,
            first_seen=now_str,
            last_email_date=email_date or now_str,
        )

    # Apply idle decay before recording new event
    old_score = _apply_idle_decay(sender.engagement_score, sender.updated_at)
    new_score = _ema_update(old_score, delta)

    # Update counters
    if engagement_type == "opened":
        sender.total_opened += 1
    elif engagement_type == "replied":
        sender.total_replied += 1
    elif engagement_type == "quick_archived":
        sender.quick_archived += 1
    elif engagement_type == "trashed_unread":
        sender.trashed_unread += 1
    elif engagement_type == "starred":
        sender.starred_count += 1

    sender.engagement_score = new_score
    if email_date:
        sender.last_email_date = email_date
    if display_name and not sender.display_name:
        sender.display_name = display_name

    repositories.upsert_sender(sender)
    return old_score, new_score


def ensure_sender(
    sender_email: str,
    display_name: Optional[str] = None,
    email_date: Optional[str] = None,
) -> SenderStats:
    """
    Ensure a sender exists in the DB with an updated received count.
    Call this when a new email arrives from a sender.
    """
    now_str = datetime.now(timezone.utc).isoformat()
    sender = repositories.get_sender(sender_email)

    if sender is None:
        sender = SenderStats(
            email=sender_email,
            display_name=display_name,
            total_received=1,
            engagement_score=0.5,
            first_seen=now_str,
            last_email_date=email_date or now_str,
        )
    else:
        sender.total_received += 1
        if email_date:
            sender.last_email_date = email_date
        if display_name and not sender.display_name:
            sender.display_name = display_name
        # Apply idle decay
        sender.engagement_score = _apply_idle_decay(
            sender.engagement_score, sender.updated_at
        )

    repositories.upsert_sender(sender)
    return sender
