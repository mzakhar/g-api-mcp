"""Utilities for parsing Gmail API message payloads into clean dicts."""

import base64
import re
from email.utils import parseaddr
from typing import Any

import html2text


def _decode_base64(data: str) -> str:
    """Decode URL-safe base64 data from Gmail API."""
    if not data:
        return ""
    padded = data + "=" * (4 - len(data) % 4)
    try:
        return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")
    except Exception:
        return ""


def get_header(headers: list[dict], name: str) -> str:
    """Extract a header value by name (case-insensitive)."""
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "")
    return ""


def get_all_headers(headers: list[dict], name: str) -> list[str]:
    """Extract all header values for a given name."""
    name_lower = name.lower()
    return [h.get("value", "") for h in headers if h.get("name", "").lower() == name_lower]


def _extract_body(payload: dict) -> tuple[str, str | None]:
    """
    Recursively extract plain text and HTML body from a MIME payload.
    Returns (text_body, html_body).
    """
    mime_type = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data", "")

    if mime_type == "text/plain":
        return _decode_base64(body_data), None
    if mime_type == "text/html":
        html = _decode_base64(body_data)
        return _html_to_text(html), html

    # Multipart: recurse into parts
    parts = payload.get("parts", [])
    text_body = ""
    html_body = None

    for part in parts:
        part_mime = part.get("mimeType", "")
        if part_mime == "text/plain" and not text_body:
            text_body = _decode_base64(part.get("body", {}).get("data", ""))
        elif part_mime == "text/html" and html_body is None:
            raw_html = _decode_base64(part.get("body", {}).get("data", ""))
            html_body = raw_html
            if not text_body:
                text_body = _html_to_text(raw_html)
        elif part_mime.startswith("multipart/"):
            sub_text, sub_html = _extract_body(part)
            if sub_text and not text_body:
                text_body = sub_text
            if sub_html and html_body is None:
                html_body = sub_html

    return text_body, html_body


def _html_to_text(html: str) -> str:
    """Convert HTML to plain text."""
    if not html:
        return ""
    h = html2text.HTML2Text()
    h.ignore_links = False
    h.ignore_images = True
    h.body_width = 0
    return h.handle(html).strip()


def _extract_attachments(payload: dict) -> list[dict]:
    """Extract attachment metadata from a payload (no data download here)."""
    attachments = []

    def _recurse(part: dict) -> None:
        filename = part.get("filename", "")
        body = part.get("body", {})
        attachment_id = body.get("attachmentId")
        if filename and attachment_id:
            attachments.append(
                {
                    "attachment_id": attachment_id,
                    "filename": filename,
                    "mime_type": part.get("mimeType", "application/octet-stream"),
                    "size_bytes": body.get("size", 0),
                }
            )
        for sub in part.get("parts", []):
            _recurse(sub)

    _recurse(payload)
    return attachments


def parse_address_list(raw: str) -> list[str]:
    """Parse a comma-separated address header into a list of email strings."""
    if not raw:
        return []
    return [addr for _, addr in [parseaddr(a.strip()) for a in raw.split(",")] if addr]


def parse_message(msg: dict, include_body: bool = True) -> dict:
    """
    Parse a Gmail API message object into a clean dict.

    Args:
        msg: Raw message dict from Gmail API (format='full' or 'metadata').
        include_body: Whether to extract and include body text.

    Returns:
        Clean message dict ready for MCP tool output.
    """
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])
    label_ids = msg.get("labelIds", [])

    subject = get_header(headers, "Subject")
    from_raw = get_header(headers, "From")
    to_raw = get_header(headers, "To")
    cc_raw = get_header(headers, "Cc")
    bcc_raw = get_header(headers, "Bcc")
    reply_to_raw = get_header(headers, "Reply-To")
    date_raw = get_header(headers, "Date")
    list_unsub = get_header(headers, "List-Unsubscribe")
    list_unsub_post = get_header(headers, "List-Unsubscribe-Post")
    message_id_header = get_header(headers, "Message-ID")

    result: dict[str, Any] = {
        "id": msg.get("id", ""),
        "thread_id": msg.get("threadId", ""),
        "message_id_header": message_id_header,
        "subject": subject,
        "from": from_raw,
        "to": parse_address_list(to_raw),
        "cc": parse_address_list(cc_raw),
        "bcc": parse_address_list(bcc_raw),
        "reply_to": reply_to_raw or None,
        "date": date_raw,
        "snippet": msg.get("snippet", ""),
        "labels": label_ids,
        "is_unread": "UNREAD" in label_ids,
        "is_inbox": "INBOX" in label_ids,
        "is_starred": "STARRED" in label_ids,
        "list_unsubscribe": list_unsub or None,
        "list_unsubscribe_post": list_unsub_post or None,
        "linked_calendar_events": [],  # populated by repositories layer if needed
    }

    attachments = _extract_attachments(payload)
    result["has_attachments"] = bool(attachments)
    result["attachments"] = attachments

    if include_body:
        text_body, html_body = _extract_body(payload)
        result["body_text"] = text_body
        result["body_html"] = html_body
    else:
        result["body_text"] = None
        result["body_html"] = None

    return result


def parse_thread(thread: dict, include_body: bool = True) -> dict:
    """Parse a Gmail API thread object."""
    messages = [parse_message(m, include_body=include_body) for m in thread.get("messages", [])]
    subject = messages[0]["subject"] if messages else ""
    participants: set[str] = set()
    for m in messages:
        participants.update(parse_address_list(m.get("from", "")))
        participants.update(m.get("to", []))

    return {
        "thread_id": thread.get("id", ""),
        "subject": subject,
        "message_count": len(messages),
        "participants": sorted(participants),
        "messages": messages,
    }
