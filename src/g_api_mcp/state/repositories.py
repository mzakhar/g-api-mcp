"""Data access layer — CRUD for all local state entities."""

from datetime import datetime, timezone
from typing import Optional

from .database import get_connection
from .models import (
    CategoryPattern,
    EmailEventLink,
    MessageScore,
    SenderStats,
    UnsubscribeOp,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def get_config(key: str, default: str = "") -> str:
    conn = get_connection()
    try:
        row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_config(key: str, value: str) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, _now()),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Sender Stats
# ---------------------------------------------------------------------------

def get_sender(email: str) -> Optional[SenderStats]:
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM sender_stats WHERE email = ?", (email,)).fetchone()
        if not row:
            return None
        return SenderStats(**dict(row), is_vip=bool(row["is_vip"]))
    finally:
        conn.close()


def upsert_sender(stats: SenderStats) -> None:
    stats.updated_at = _now()
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO sender_stats
               (email, display_name, total_received, total_opened, total_replied,
                quick_archived, trashed_unread, starred_count, engagement_score,
                first_seen, last_email_date, is_vip, vip_added_at, vip_notes, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(email) DO UPDATE SET
                 display_name=excluded.display_name,
                 total_received=excluded.total_received,
                 total_opened=excluded.total_opened,
                 total_replied=excluded.total_replied,
                 quick_archived=excluded.quick_archived,
                 trashed_unread=excluded.trashed_unread,
                 starred_count=excluded.starred_count,
                 engagement_score=excluded.engagement_score,
                 last_email_date=excluded.last_email_date,
                 is_vip=excluded.is_vip,
                 vip_added_at=excluded.vip_added_at,
                 vip_notes=excluded.vip_notes,
                 updated_at=excluded.updated_at""",
            (
                stats.email, stats.display_name, stats.total_received, stats.total_opened,
                stats.total_replied, stats.quick_archived, stats.trashed_unread,
                stats.starred_count, stats.engagement_score, stats.first_seen,
                stats.last_email_date, int(stats.is_vip), stats.vip_added_at,
                stats.vip_notes, stats.updated_at,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_top_senders(
    n: int = 20,
    sort_by: str = "engagement_score",
    max_engagement: Optional[float] = None,
    min_received: int = 0,
) -> list[SenderStats]:
    valid_sorts = {"engagement_score", "total_received", "last_email_date"}
    col = sort_by if sort_by in valid_sorts else "engagement_score"
    conditions = ["total_received >= ?"]
    params: list = [min_received]
    if max_engagement is not None:
        conditions.append("engagement_score <= ?")
        params.append(max_engagement)
    where = " AND ".join(conditions)
    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM sender_stats WHERE {where} ORDER BY {col} DESC LIMIT ?",
            (*params, n),
        ).fetchall()
        return [SenderStats(**dict(r), is_vip=bool(r["is_vip"])) for r in rows]
    finally:
        conn.close()


def get_vip_senders() -> list[SenderStats]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM sender_stats WHERE is_vip = 1 ORDER BY vip_added_at DESC"
        ).fetchall()
        return [SenderStats(**dict(r), is_vip=True) for r in rows]
    finally:
        conn.close()


def set_vip(email: str, is_vip: bool, notes: Optional[str] = None) -> None:
    conn = get_connection()
    try:
        now = _now()
        existing = conn.execute(
            "SELECT email FROM sender_stats WHERE email = ?", (email,)
        ).fetchone()
        if existing:
            if is_vip:
                conn.execute(
                    "UPDATE sender_stats SET is_vip=1, vip_added_at=?, vip_notes=?, updated_at=? WHERE email=?",
                    (now, notes, now, email),
                )
            else:
                conn.execute(
                    "UPDATE sender_stats SET is_vip=0, vip_added_at=NULL, vip_notes=NULL, updated_at=? WHERE email=?",
                    (now, email),
                )
        elif is_vip:
            conn.execute(
                "INSERT INTO sender_stats (email, is_vip, vip_added_at, vip_notes, updated_at) VALUES (?, 1, ?, ?, ?)",
                (email, now, notes, now),
            )
        conn.commit()
    finally:
        conn.close()


def is_vip(email: str) -> bool:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT is_vip FROM sender_stats WHERE email = ?", (email,)
        ).fetchone()
        return bool(row["is_vip"]) if row else False
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Message Scores
# ---------------------------------------------------------------------------

def get_message_score(message_id: str) -> Optional[MessageScore]:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM message_scores WHERE message_id = ?", (message_id,)
        ).fetchone()
        if not row:
            return None
        return MessageScore(**dict(row), ai_scanned=bool(row["ai_scanned"]))
    finally:
        conn.close()


def save_message_score(score: MessageScore) -> None:
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO message_scores
               (message_id, thread_id, importance_score, vip_signal, thread_signal,
                urgency_signal, deadline_signal, engagement_signal, recency_signal,
                ai_scanned, computed_at, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(message_id) DO UPDATE SET
                 importance_score=excluded.importance_score,
                 vip_signal=excluded.vip_signal,
                 thread_signal=excluded.thread_signal,
                 urgency_signal=excluded.urgency_signal,
                 deadline_signal=excluded.deadline_signal,
                 engagement_signal=excluded.engagement_signal,
                 recency_signal=excluded.recency_signal,
                 ai_scanned=excluded.ai_scanned,
                 computed_at=excluded.computed_at,
                 expires_at=excluded.expires_at""",
            (
                score.message_id, score.thread_id, score.importance_score,
                score.vip_signal, score.thread_signal, score.urgency_signal,
                score.deadline_signal, score.engagement_signal, score.recency_signal,
                int(score.ai_scanned), score.computed_at, score.expires_at,
            ),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Email <-> Calendar Links
# ---------------------------------------------------------------------------

def link_email_to_event(
    message_id: str,
    event_id: str,
    calendar_id: str = "primary",
    link_type: str = "related",
) -> EmailEventLink:
    now = _now()
    link = EmailEventLink(
        message_id=message_id,
        event_id=event_id,
        calendar_id=calendar_id,
        link_type=link_type,
        created_at=now,
    )
    conn = get_connection()
    try:
        cur = conn.execute(
            """INSERT INTO email_event_links (message_id, event_id, calendar_id, link_type, created_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(message_id, event_id) DO UPDATE SET
                 link_type=excluded.link_type""",
            (message_id, event_id, calendar_id, link_type, now),
        )
        conn.commit()
        link.id = cur.lastrowid
        return link
    finally:
        conn.close()


def get_links_for_message(message_id: str) -> list[EmailEventLink]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM email_event_links WHERE message_id = ?", (message_id,)
        ).fetchall()
        return [EmailEventLink(**dict(r)) for r in rows]
    finally:
        conn.close()


def get_links_for_event(event_id: str) -> list[EmailEventLink]:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM email_event_links WHERE event_id = ?", (event_id,)
        ).fetchall()
        return [EmailEventLink(**dict(r)) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Unsubscribe Operations
# ---------------------------------------------------------------------------

def create_unsubscribe_op(sender_email: str, method: Optional[str] = None) -> UnsubscribeOp:
    now = _now()
    op = UnsubscribeOp(sender_email=sender_email, initiated_at=now, method=method)
    conn = get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO unsubscribe_ops (sender_email, initiated_at, method, status) VALUES (?, ?, ?, 'pending')",
            (sender_email, now, method),
        )
        conn.commit()
        op.id = cur.lastrowid
        return op
    finally:
        conn.close()


def update_unsubscribe_op(op: UnsubscribeOp) -> None:
    conn = get_connection()
    try:
        conn.execute(
            """UPDATE unsubscribe_ops SET
               method=?, status=?, completed_at=?, unsubscribe_url=?,
               unsubscribe_email=?, archived_count=?, filter_created=?, error_message=?
               WHERE id=?""",
            (
                op.method, op.status, op.completed_at, op.unsubscribe_url,
                op.unsubscribe_email, op.archived_count, int(op.filter_created),
                op.error_message, op.id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_unsubscribe_ops(
    sender_email: Optional[str] = None,
    status_filter: str = "all",
) -> list[UnsubscribeOp]:
    conn = get_connection()
    try:
        query = "SELECT * FROM unsubscribe_ops WHERE 1=1"
        params: list = []
        if sender_email:
            query += " AND sender_email = ?"
            params.append(sender_email)
        if status_filter != "all":
            query += " AND status = ?"
            params.append(status_filter)
        query += " ORDER BY initiated_at DESC"
        rows = conn.execute(query, params).fetchall()
        return [
            UnsubscribeOp(**{**dict(r), "filter_created": bool(r["filter_created"])})
            for r in rows
        ]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Category Patterns
# ---------------------------------------------------------------------------

def get_category_pattern(pattern_type: str, pattern_value: str) -> Optional[CategoryPattern]:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM category_patterns WHERE pattern_type=? AND pattern_value=?",
            (pattern_type, pattern_value),
        ).fetchone()
        return CategoryPattern(**dict(row)) if row else None
    finally:
        conn.close()


def save_category_pattern(pattern: CategoryPattern) -> None:
    now = _now()
    if not pattern.created_at:
        pattern.created_at = now
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO category_patterns
               (pattern_type, pattern_value, category_name, label_id, confidence, match_count, created_at, last_matched)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(pattern_type, pattern_value, category_name) DO UPDATE SET
                 confidence=excluded.confidence,
                 match_count=match_count+1,
                 last_matched=excluded.last_matched""",
            (
                pattern.pattern_type, pattern.pattern_value, pattern.category_name,
                pattern.label_id, pattern.confidence, pattern.match_count,
                pattern.created_at, now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
