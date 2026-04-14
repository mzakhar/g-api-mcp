"""Dataclass models for local state entities."""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SenderStats:
    email: str
    display_name: Optional[str] = None
    total_received: int = 0
    total_opened: int = 0
    total_replied: int = 0
    quick_archived: int = 0
    trashed_unread: int = 0
    starred_count: int = 0
    engagement_score: float = 0.5
    first_seen: Optional[str] = None
    last_email_date: Optional[str] = None
    is_vip: bool = False
    vip_added_at: Optional[str] = None
    vip_notes: Optional[str] = None
    updated_at: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "email": self.email,
            "display_name": self.display_name,
            "total_received": self.total_received,
            "total_opened": self.total_opened,
            "total_replied": self.total_replied,
            "quick_archived": self.quick_archived,
            "trashed_unread": self.trashed_unread,
            "starred_count": self.starred_count,
            "engagement_score": round(self.engagement_score, 4),
            "first_seen": self.first_seen,
            "last_email_date": self.last_email_date,
            "is_vip": self.is_vip,
            "vip_added_at": self.vip_added_at,
            "vip_notes": self.vip_notes,
            "updated_at": self.updated_at,
        }


@dataclass
class UnsubscribeOp:
    sender_email: str
    initiated_at: str
    id: Optional[int] = None
    method: Optional[str] = None
    status: str = "pending"
    completed_at: Optional[str] = None
    unsubscribe_url: Optional[str] = None
    unsubscribe_email: Optional[str] = None
    archived_count: int = 0
    filter_created: bool = False
    error_message: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "sender_email": self.sender_email,
            "initiated_at": self.initiated_at,
            "method": self.method,
            "status": self.status,
            "completed_at": self.completed_at,
            "unsubscribe_url": self.unsubscribe_url,
            "unsubscribe_email": self.unsubscribe_email,
            "archived_count": self.archived_count,
            "filter_created": self.filter_created,
            "error_message": self.error_message,
        }


@dataclass
class MessageScore:
    message_id: str
    thread_id: Optional[str] = None
    importance_score: float = 0.0
    vip_signal: float = 0.0
    thread_signal: float = 0.0
    urgency_signal: float = 0.0
    deadline_signal: float = 0.0
    engagement_signal: float = 0.0
    recency_signal: float = 0.0
    ai_scanned: bool = False
    computed_at: str = ""
    expires_at: str = ""

    def to_dict(self) -> dict:
        return {
            "message_id": self.message_id,
            "importance_score": round(self.importance_score, 4),
            "breakdown": {
                "vip": round(self.vip_signal, 4),
                "thread": round(self.thread_signal, 4),
                "urgency": round(self.urgency_signal, 4),
                "deadline": round(self.deadline_signal, 4),
                "engagement": round(self.engagement_signal, 4),
                "recency": round(self.recency_signal, 4),
            },
            "ai_scanned": self.ai_scanned,
            "computed_at": self.computed_at,
            "expires_at": self.expires_at,
        }


@dataclass
class EmailEventLink:
    message_id: str
    event_id: str
    calendar_id: str = "primary"
    link_type: str = "related"
    created_at: str = ""
    id: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "message_id": self.message_id,
            "event_id": self.event_id,
            "calendar_id": self.calendar_id,
            "link_type": self.link_type,
            "created_at": self.created_at,
        }


@dataclass
class CategoryPattern:
    pattern_type: str
    pattern_value: str
    category_name: str
    confidence: float = 1.0
    match_count: int = 0
    label_id: Optional[str] = None
    created_at: str = ""
    last_matched: Optional[str] = None
    id: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "pattern_type": self.pattern_type,
            "pattern_value": self.pattern_value,
            "category_name": self.category_name,
            "label_id": self.label_id,
            "confidence": round(self.confidence, 4),
            "match_count": self.match_count,
        }
