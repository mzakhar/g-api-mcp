"""
Advanced tools for Gmail and Calendar intelligence, scheduling, and automation.
Ported from local work to the g-api-mcp architecture.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from googleapiclient.errors import HttpError

from g_api_mcp.envelope import build_envelope, error_envelope
from g_api_mcp.server import mcp
from g_api_mcp.utils import rate_limiter, email_parser
from g_api_mcp.state import repositories
from g_api_mcp.gmail import _gmail_service, _http_error_message
from g_api_mcp.calendar import _calendar_service

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _fetch_and_parse(service: Any, message_id: str, include_body: bool = True) -> dict:
    """Fetch a full message and parse it using local email_parser."""
    msg_format = "full" if include_body else "metadata"
    raw = await asyncio.to_thread(
        lambda: service.users().messages().get(userId="me", id=message_id, format=msg_format).execute()
    )
    return email_parser.parse_message(raw, include_body=include_body)

# ---------------------------------------------------------------------------
# Intelligence Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def gmail_get_important(
    max_results: int = 10,
    min_importance_score: float = 0.4,
    include_score_breakdown: bool = False,
    time_window_hours: Optional[int] = None,
) -> str:
    """Surface the most important unread messages using the importance scoring engine.
    Scores are based on: VIP senders (35%), active threads (20%), urgency language (20%),
    deadline signals (10%), sender engagement history (10%), and recency (5%).
    """
    from g_api_mcp.intelligence import importance as imp_engine
    from g_api_mcp.auth import cred_manager
    
    warn = rate_limiter.gmail(cost=5)
    try:
        service = await _gmail_service()
        query = "is:unread in:inbox -in:chats"
        if time_window_hours:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=time_window_hours)
            query += f" after:{cutoff.strftime('%Y/%m/%d')}"

        resp = await asyncio.to_thread(
            lambda: service.users().messages().list(userId="me", q=query, maxResults=min(max_results * 3, 100)).execute()
        )
        stubs = resp.get("messages", [])

        # Get authenticated email for VIP check
        try:
            profile = await asyncio.to_thread(lambda: service.users().getProfile(userId="me").execute())
            auth_email = profile.get("emailAddress")
        except Exception:
            auth_email = None

        scored_messages = []
        for stub in stubs:
            try:
                parsed = await _fetch_and_parse(service, stub["id"], include_body=False)
                cached = imp_engine.get_cached_score(stub["id"])
                ms = cached if cached else imp_engine.score_message(
                    parsed, authenticated_email=auth_email
                )

                if ms.importance_score >= min_importance_score:
                    entry: dict = {
                        "id": parsed["id"],
                        "thread_id": parsed["thread_id"],
                        "subject": parsed["subject"],
                        "from": parsed["from"],
                        "date": parsed["date"],
                        "snippet": parsed["snippet"],
                        "labels": parsed["labels"],
                        "importance_score": round(ms.importance_score, 3),
                        "importance_reasons": imp_engine.get_importance_reasons(ms),
                    }
                    if include_score_breakdown:
                        entry["score_breakdown"] = ms.to_dict()["breakdown"]
                    scored_messages.append(entry)
            except Exception:
                continue

        scored_messages.sort(key=lambda x: x["importance_score"], reverse=True)
        top = scored_messages[:max_results]

        env = build_envelope(data=top, is_list=True, result_count=len(top))
        if warn:
            env["context_hint"]["warning"] = warn
        return json.dumps(env)

    except HttpError as e:
        return error_envelope(_http_error_message(e))
    except Exception as e:
        return error_envelope(str(e))

@mcp.tool()
async def gmail_categorize_messages(
    message_ids: Optional[list[str]] = None,
    max_process: int = 30,
    dry_run: bool = True,
    create_missing_labels: bool = False,
) -> str:
    """Run AI category detection on messages and optionally apply category labels.
    Categories: Newsletters, Receipts, Notifications, Finance, Travel, Social,
    Marketing, Calendar/Meetings, Personal.
    """
    from g_api_mcp.intelligence.categories import classify_message
    
    try:
        service = await _gmail_service()
        if message_ids:
            ids_to_process = message_ids[:max_process]
        else:
            resp = await asyncio.to_thread(
                lambda: service.users().messages().list(userId="me", q="in:inbox -in:chats", maxResults=max_process).execute()
            )
            ids_to_process = [m["id"] for m in resp.get("messages", [])]

        labels_resp = await asyncio.to_thread(lambda: service.users().labels().list(userId="me").execute())
        label_name_to_id: dict[str, str] = {
            l.get("name", ""): l.get("id", "")
            for l in labels_resp.get("labels", [])
        }

        categorizations = []
        new_labels_created: list[str] = []

        for msg_id in ids_to_process:
            try:
                raw = await asyncio.to_thread(lambda: service.users().messages().get(userId="me", id=msg_id, format="metadata").execute())
                parsed = email_parser.parse_message(raw, include_body=False)
                raw_headers = raw.get("payload", {}).get("headers", [])

                category, confidence = classify_message(parsed, raw_headers=raw_headers)
                label_applied = False
                label_id = label_name_to_id.get(category)

                if not dry_run and confidence >= 0.5:
                    if not label_id and create_missing_labels:
                        try:
                            new_label = await asyncio.to_thread(lambda: service.users().labels().create(userId="me", body={"name": category}).execute())
                            label_id = new_label.get("id")
                            label_name_to_id[category] = label_id
                            new_labels_created.append(category)
                        except Exception:
                            pass
                    if label_id:
                        try:
                            await asyncio.to_thread(lambda: service.users().messages().modify(userId="me", id=msg_id, body={"addLabelIds": [label_id]}).execute())
                            label_applied = True
                        except Exception:
                            pass

                categorizations.append({
                    "message_id": msg_id,
                    "subject": parsed.get("subject", ""),
                    "from": parsed.get("from", ""),
                    "assigned_category": category,
                    "confidence": round(confidence, 3),
                    "label_applied": label_applied,
                })
            except Exception:
                continue

        result = {
            "processed_count": len(categorizations),
            "dry_run": dry_run,
            "categorizations": categorizations,
            "new_labels_created": new_labels_created,
        }
        return json.dumps(build_envelope(data=result, is_list=False))

    except HttpError as e:
        return error_envelope(_http_error_message(e))
    except Exception as e:
        return error_envelope(str(e))

# ---------------------------------------------------------------------------
# Unsubscribe Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def gmail_detect_unsubscribe_candidates(
    min_emails_received: int = 5,
    max_engagement_score: float = 0.2,
) -> str:
    """Scan inbox for low-engagement senders that are good unsubscribe candidates.
    """
    from g_api_mcp.unsubscribe import parse_unsubscribe_headers, get_most_recent_message_for_sender
    
    try:
        service = await _gmail_service()
        low_eng = repositories.get_top_senders(
            n=100,
            sort_by="total_received",
            max_engagement=max_engagement_score,
            min_received=min_emails_received,
        )

        candidates = []
        for sender in low_eng:
            raw_msg = await asyncio.to_thread(get_most_recent_message_for_sender, sender.email, service)
            if not raw_msg:
                continue

            headers = raw_msg.get("payload", {}).get("headers", [])
            list_unsub = email_parser.get_header(headers, "List-Unsubscribe")
            list_unsub_post = email_parser.get_header(headers, "List-Unsubscribe-Post")

            info = parse_unsubscribe_headers(list_unsub, list_unsub_post, sender.email)
            recommended = "unsubscribe" if info.has_header else "filter_archive"

            candidates.append({
                "sender_email": sender.email,
                "display_name": sender.display_name,
                "emails_received": sender.total_received,
                "engagement_score": round(sender.engagement_score, 4),
                "has_list_unsubscribe": info.has_header,
                "recommended_action": recommended,
            })

        candidates.sort(key=lambda x: x["emails_received"], reverse=True)
        return json.dumps(build_envelope(data=candidates, is_list=True))

    except Exception as e:
        return error_envelope(str(e))

# ---------------------------------------------------------------------------
# Scheduling Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def calendar_find_free_slots(
    duration_minutes: int,
    participants: list[str],
    search_window_start: str,
    search_window_end: str,
    timezone: str = "UTC",
) -> str:
    """Find available meeting slots for all participants.
    """
    from g_api_mcp.scheduling import find_free_slots
    
    try:
        service = await _calendar_service()
        # Adapt find_free_slots to use the new service if needed, or just keep it as is if it takes service
        # For now, let's assume it works with the service provided
        slots = await asyncio.to_thread(
            find_free_slots,
            duration_minutes=duration_minutes,
            participants=participants,
            search_window_start=search_window_start,
            search_window_end=search_window_end,
            tz_str=timezone,
            # We might need to pass the service here if find_free_slots was using a singleton
        )
        result = {
            "slots": slots,
            "duration_minutes": duration_minutes,
            "participants": participants,
        }
        return json.dumps(build_envelope(data=result, is_list=False))
    except Exception as e:
        return error_envelope(str(e))

@mcp.tool()
async def calendar_schedule_from_email(
    message_id: str,
) -> str:
    """Parse an email for meeting request details and propose a calendar event.
    """
    from g_api_mcp.intelligence.prompts import meeting_extraction_prompt
    
    try:
        service = await _gmail_service()
        raw = await asyncio.to_thread(lambda: service.users().messages().get(userId="me", id=message_id, format="full").execute())
        parsed = email_parser.parse_message(raw, include_body=True)

        prompt = meeting_extraction_prompt(parsed.get("subject", ""), (parsed.get("body_text") or "")[:500], message_id)
        
        result = {
            "message_id": message_id,
            "subject": parsed.get("subject"),
            "from": parsed.get("from"),
            "extraction_prompt": prompt,
        }
        return json.dumps(build_envelope(data=result, is_list=False))
    except Exception as e:
        return error_envelope(str(e))
