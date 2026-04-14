"""Importance scoring engine for Gmail messages.

Computes a weighted score (0.0–1.0) from six signals:
    vip        (0.35)  — sender is in VIP list
    thread     (0.20)  — user has replied in this thread
    urgency    (0.20)  — keyword scan for urgent language
    deadline   (0.10)  — date/deadline patterns within 7 days
    engagement (0.10)  — historical sender engagement score
    recency    (0.05)  — exponential decay since receipt

Scores are cached in message_scores table with a 4-hour TTL.
"""

import math
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

from ..config import IMPORTANCE_WEIGHTS, SCORE_CACHE_TTL
from ..state import repositories
from ..state.models import MessageScore

# ---------------------------------------------------------------------------
# Urgency keyword tiers
# ---------------------------------------------------------------------------

_TIER1 = re.compile(
    r"\b(urgent|asap|a\.s\.a\.p|emergency|critical|immediately|right away)\b",
    re.IGNORECASE,
)
_TIER2 = re.compile(
    r"\b(action required|action needed|deadline|response needed|time.?sensitive"
    r"|by end of day|by eod|please respond|waiting on you|need your (input|approval|sign.?off)"
    r"|time is running out|last chance)\b",
    re.IGNORECASE,
)
_TIER3 = re.compile(
    r"\b(follow.?up|reminder|important|please review|heads.?up|fyi|ping|checking in)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Deadline detection
# ---------------------------------------------------------------------------

_WEEKDAY_NAMES = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}

_DATE_PATTERN = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}\s+\w+\s+\d{4})\b",
    re.IGNORECASE,
)
_TODAY_TOMORROW = re.compile(r"\b(today|tonight|tomorrow)\b", re.IGNORECASE)
_THIS_WEEKDAY = re.compile(
    r"\b(this\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.IGNORECASE,
)
_BY_PATTERN = re.compile(
    r"\b(by|before|due|on|until)\s+([\w\s,]+?\d{4}|\w+day|\w+)\b",
    re.IGNORECASE,
)
_EOD_PATTERN = re.compile(r"\b(eod|cob|close of business|end of (day|week|month))\b", re.IGNORECASE)


def _compute_urgency_signal(subject: str, snippet: str) -> float:
    text = f"{subject} {snippet}"
    score = 0.0
    score += min(1.0, len(_TIER1.findall(text)) * 0.4)
    score += min(0.6, len(_TIER2.findall(text)) * 0.2)
    score += min(0.3, len(_TIER3.findall(text)) * 0.1)
    return min(1.0, score)


def _compute_deadline_signal(subject: str, snippet: str, msg_date: Optional[datetime]) -> float:
    text = f"{subject} {snippet}"
    now = msg_date or datetime.now(timezone.utc)

    # today/tomorrow
    if _TODAY_TOMORROW.search(text):
        return 1.0

    # EOD / COB
    if _EOD_PATTERN.search(text):
        return 1.0

    # This weekday
    match = _THIS_WEEKDAY.search(text)
    if match:
        weekday_name = match.group(2).lower()
        target_wd = _WEEKDAY_NAMES.get(weekday_name)
        if target_wd is not None:
            days_ahead = (target_wd - now.weekday()) % 7
            if days_ahead == 0:
                days_ahead = 7  # "this friday" when it's Friday means next week
            delta_days = days_ahead
            if delta_days <= 2:
                return 1.0
            if delta_days <= 7:
                return 0.6
            return 0.3

    # Explicit dates
    for m in _DATE_PATTERN.finditer(text):
        raw = m.group(1)
        try:
            from dateutil import parser as dateparser  # type: ignore
            dt = dateparser.parse(raw, default=now.replace(tzinfo=None))
            if dt:
                dt = dt.replace(tzinfo=timezone.utc)
                delta = (dt - now).days
                if 0 <= delta <= 2:
                    return 1.0
                if 0 <= delta <= 7:
                    return 0.6
        except Exception:
            pass

    # by/before/due patterns
    if _BY_PATTERN.search(text):
        return 0.3

    return 0.0


def _compute_recency_signal(msg_date: Optional[datetime]) -> float:
    """Exponential decay: score = exp(-hours_since_received / 24)."""
    if not msg_date:
        return 0.5
    now = datetime.now(timezone.utc)
    hours = max(0.0, (now - msg_date).total_seconds() / 3600)
    return math.exp(-hours / 24.0)


def _parse_message_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        return parsedate_to_datetime(date_str).astimezone(timezone.utc)
    except Exception:
        try:
            from dateutil import parser as dp  # type: ignore
            return dp.parse(date_str).astimezone(timezone.utc)
        except Exception:
            return None


def _compute_thread_signal(thread_id: Optional[str], authenticated_email: Optional[str]) -> float:
    """Check how many times user has replied in this thread (via sent messages)."""
    if not thread_id or not authenticated_email:
        return 0.0
    try:
        from ..gmail.client import gmail_client
        thread = gmail_client.get_thread(thread_id)
        messages = thread.get("messages", [])
        reply_count = 0
        for msg in messages:
            payload = msg.get("payload", {})
            headers = payload.get("headers", [])
            from_val = next(
                (h["value"] for h in headers if h["name"].lower() == "from"), ""
            )
            if authenticated_email.lower() in from_val.lower():
                reply_count += 1
        # Remove 1 if this is the original sent message (not a reply in context)
        # Score: 0 replies = 0, 1 reply = 0.5, 2+ = 1.0
        return min(1.0, reply_count * 0.5)
    except Exception:
        return 0.0


def score_message(
    msg: dict,
    authenticated_email: Optional[str] = None,
    force_ai_scan: bool = False,
) -> MessageScore:
    """
    Compute the importance score for a parsed message dict.

    Args:
        msg: Parsed message dict (from email_parser.parse_message).
        authenticated_email: The user's own email (for thread reply detection).
        force_ai_scan: If True, use AI deadline/urgency detection (returns prompt info).

    Returns:
        MessageScore with all signal values and composite score.
    """
    message_id = msg.get("id", "")
    thread_id = msg.get("thread_id")
    subject = msg.get("subject", "")
    snippet = msg.get("snippet", "")
    date_str = msg.get("date", "")
    from_field = msg.get("from", "")

    # Extract sender email
    from ..utils.email_parser import parse_address_list
    sender_emails = parse_address_list(from_field)
    sender_email = sender_emails[0] if sender_emails else from_field

    msg_date = _parse_message_date(date_str)

    # VIP signal
    vip_signal = 1.0 if repositories.is_vip(sender_email) else 0.0

    # Thread signal (lazily compute; skip if no thread)
    thread_signal = 0.0
    if thread_id and authenticated_email:
        try:
            thread_signal = _compute_thread_signal(thread_id, authenticated_email)
        except Exception as e:
            print(f"[importance] thread signal error: {e}", file=sys.stderr)

    # Urgency signal
    urgency_signal = _compute_urgency_signal(subject, snippet)

    # Deadline signal
    deadline_signal = _compute_deadline_signal(subject, snippet, msg_date)

    # Engagement signal — use sender's historical score from DB
    sender = repositories.get_sender(sender_email)
    engagement_signal = sender.engagement_score if sender else 0.5

    # Recency signal
    recency_signal = _compute_recency_signal(msg_date)

    # Weighted sum
    w = IMPORTANCE_WEIGHTS
    score = (
        w["vip"] * vip_signal
        + w["thread"] * thread_signal
        + w["urgency"] * urgency_signal
        + w["deadline"] * deadline_signal
        + w["engagement"] * engagement_signal
        + w["recency"] * recency_signal
    )
    score = max(0.0, min(1.0, score))

    now = datetime.now(timezone.utc)
    ms = MessageScore(
        message_id=message_id,
        thread_id=thread_id,
        importance_score=score,
        vip_signal=vip_signal,
        thread_signal=thread_signal,
        urgency_signal=urgency_signal,
        deadline_signal=deadline_signal,
        engagement_signal=engagement_signal,
        recency_signal=recency_signal,
        ai_scanned=False,
        computed_at=now.isoformat(),
        expires_at=(now + timedelta(seconds=SCORE_CACHE_TTL)).isoformat(),
    )
    repositories.save_message_score(ms)
    return ms


def get_cached_score(message_id: str) -> Optional[MessageScore]:
    """Return a cached score if it hasn't expired, else None."""
    ms = repositories.get_message_score(message_id)
    if not ms:
        return None
    now = datetime.now(timezone.utc)
    try:
        expires = datetime.fromisoformat(ms.expires_at)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if now < expires:
            return ms
    except Exception:
        pass
    return None


def get_importance_reasons(ms: MessageScore) -> list[str]:
    """Produce human-readable reasons for an importance score."""
    reasons = []
    w = IMPORTANCE_WEIGHTS
    if ms.vip_signal >= 0.9:
        reasons.append("VIP sender")
    if ms.thread_signal >= 0.5:
        reasons.append("Active thread you've replied to")
    if ms.urgency_signal >= 0.4:
        reasons.append("Urgency language detected")
    if ms.deadline_signal >= 0.6:
        reasons.append("Deadline within 48 hours")
    elif ms.deadline_signal >= 0.3:
        reasons.append("Deadline within 7 days")
    if ms.engagement_signal >= 0.7:
        reasons.append("High-engagement sender")
    if not reasons and ms.importance_score >= 0.4:
        reasons.append("Combination of moderate signals")
    return reasons
