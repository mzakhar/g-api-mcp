"""SQLite database initialization and schema migrations."""

import sqlite3
import sys
from pathlib import Path

from ..config import DATA_DIR, DB_PATH

_SCHEMA = """
-- Sender engagement tracking and VIP list
CREATE TABLE IF NOT EXISTS sender_stats (
    email               TEXT PRIMARY KEY,
    display_name        TEXT,
    total_received      INTEGER NOT NULL DEFAULT 0,
    total_opened        INTEGER NOT NULL DEFAULT 0,
    total_replied       INTEGER NOT NULL DEFAULT 0,
    quick_archived      INTEGER NOT NULL DEFAULT 0,
    trashed_unread      INTEGER NOT NULL DEFAULT 0,
    starred_count       INTEGER NOT NULL DEFAULT 0,
    engagement_score    REAL    NOT NULL DEFAULT 0.5,
    first_seen          TEXT,
    last_email_date     TEXT,
    is_vip              INTEGER NOT NULL DEFAULT 0,
    vip_added_at        TEXT,
    vip_notes           TEXT,
    updated_at          TEXT
);

-- Unsubscribe operation tracking
CREATE TABLE IF NOT EXISTS unsubscribe_ops (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_email        TEXT    NOT NULL,
    initiated_at        TEXT    NOT NULL,
    method              TEXT,
    status              TEXT    NOT NULL DEFAULT 'pending',
    completed_at        TEXT,
    unsubscribe_url     TEXT,
    unsubscribe_email   TEXT,
    archived_count      INTEGER NOT NULL DEFAULT 0,
    filter_created      INTEGER NOT NULL DEFAULT 0,
    error_message       TEXT
);

-- Cached message importance scores
CREATE TABLE IF NOT EXISTS message_scores (
    message_id          TEXT PRIMARY KEY,
    thread_id           TEXT,
    importance_score    REAL    NOT NULL DEFAULT 0.0,
    vip_signal          REAL    NOT NULL DEFAULT 0.0,
    thread_signal       REAL    NOT NULL DEFAULT 0.0,
    urgency_signal      REAL    NOT NULL DEFAULT 0.0,
    deadline_signal     REAL    NOT NULL DEFAULT 0.0,
    engagement_signal   REAL    NOT NULL DEFAULT 0.0,
    recency_signal      REAL    NOT NULL DEFAULT 0.0,
    ai_scanned          INTEGER NOT NULL DEFAULT 0,
    computed_at         TEXT    NOT NULL,
    expires_at          TEXT    NOT NULL
);

-- Email <-> Calendar event links
CREATE TABLE IF NOT EXISTS email_event_links (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id          TEXT    NOT NULL,
    event_id            TEXT    NOT NULL,
    calendar_id         TEXT    NOT NULL DEFAULT 'primary',
    link_type           TEXT    NOT NULL DEFAULT 'related',
    created_at          TEXT    NOT NULL,
    UNIQUE(message_id, event_id)
);

-- AI-learned category patterns
CREATE TABLE IF NOT EXISTS category_patterns (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_type        TEXT    NOT NULL,
    pattern_value       TEXT    NOT NULL,
    category_name       TEXT    NOT NULL,
    label_id            TEXT,
    confidence          REAL    NOT NULL DEFAULT 1.0,
    match_count         INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT    NOT NULL,
    last_matched        TEXT,
    UNIQUE(pattern_type, pattern_value, category_name)
);

-- Persistent key-value server settings
CREATE TABLE IF NOT EXISTS config (
    key                 TEXT PRIMARY KEY,
    value               TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);
"""

_DEFAULT_CONFIG = {
    "working_hours_start": "09:00",
    "working_hours_end": "17:00",
    "working_days": "1,2,3,4,5",
    "default_timezone": "America/New_York",
    "auto_unsubscribe_threshold": "0.2",
    "importance_min_display": "0.4",
}


def get_connection() -> sqlite3.Connection:
    """Return a sqlite3 connection with row_factory set."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    """Create tables and seed default config. Idempotent."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_connection()
    try:
        conn.executescript(_SCHEMA)

        # Seed default config values (INSERT OR IGNORE)
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()
        for key, value in _DEFAULT_CONFIG.items():
            conn.execute(
                "INSERT OR IGNORE INTO config (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )
        conn.commit()
        print("[db] Database initialized.", file=sys.stderr)
    finally:
        conn.close()
