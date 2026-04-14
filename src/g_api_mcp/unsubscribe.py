"""Auto-unsubscribe engine.

Method priority (per spec):
  1. List-Unsubscribe-Post + One-Click  → RFC 8058 HTTP POST
  2. HTTPS URL in List-Unsubscribe      → HTTP GET
  3. mailto: in List-Unsubscribe        → send email via Gmail API
  4. No header                          → flag as no_header, suggest archive filter

Post-unsubscribe:
  - Optionally archive all existing messages from sender (batch label remove INBOX)
  - Optionally create a skip-inbox filter for future messages
"""

import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import httpx

from ..state import repositories
from ..state.models import UnsubscribeOp


# ---------------------------------------------------------------------------
# Header parsing
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"<(https?://[^>]+)>")
_MAILTO_RE = re.compile(r"<mailto:([^>]+)>")


@dataclass
class UnsubscribeInfo:
    sender_email: str
    has_header: bool
    method: str          # 'http_post' | 'http_get' | 'mailto' | 'none'
    url: Optional[str]
    mailto_addr: Optional[str]
    is_one_click: bool


def parse_unsubscribe_headers(
    list_unsub: Optional[str],
    list_unsub_post: Optional[str],
    sender_email: str,
) -> UnsubscribeInfo:
    """Parse List-Unsubscribe headers into an UnsubscribeInfo."""
    if not list_unsub:
        return UnsubscribeInfo(
            sender_email=sender_email,
            has_header=False,
            method="none",
            url=None,
            mailto_addr=None,
            is_one_click=False,
        )

    # Extract HTTPS URLs and mailto from the header value
    urls = _URL_RE.findall(list_unsub)
    https_urls = [u for u in urls if u.startswith("https://")]
    mailto_matches = _MAILTO_RE.findall(list_unsub)

    is_one_click = bool(
        list_unsub_post
        and "one-click" in list_unsub_post.lower()
    )

    # Priority: one-click POST > HTTPS GET > mailto
    if is_one_click and https_urls:
        return UnsubscribeInfo(
            sender_email=sender_email,
            has_header=True,
            method="http_post",
            url=https_urls[0],
            mailto_addr=None,
            is_one_click=True,
        )
    elif https_urls:
        return UnsubscribeInfo(
            sender_email=sender_email,
            has_header=True,
            method="http_get",
            url=https_urls[0],
            mailto_addr=None,
            is_one_click=False,
        )
    elif mailto_matches:
        return UnsubscribeInfo(
            sender_email=sender_email,
            has_header=True,
            method="mailto",
            url=None,
            mailto_addr=mailto_matches[0],
            is_one_click=False,
        )
    else:
        # Header exists but no parseable URL/mailto
        return UnsubscribeInfo(
            sender_email=sender_email,
            has_header=True,
            method="none",
            url=None,
            mailto_addr=None,
            is_one_click=False,
        )


# ---------------------------------------------------------------------------
# HTTP unsubscribe methods
# ---------------------------------------------------------------------------

def _http_post_unsubscribe(url: str) -> tuple[bool, str]:
    """RFC 8058 one-click HTTP POST."""
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = client.post(
                url,
                data={"List-Unsubscribe": "One-Click"},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        if resp.status_code in (200, 201, 202, 204):
            return True, f"HTTP POST {resp.status_code}"
        return False, f"HTTP POST returned {resp.status_code}"
    except httpx.TimeoutException:
        return False, "HTTP POST timed out after 15s"
    except Exception as e:
        return False, f"HTTP POST error: {e}"


def _http_get_unsubscribe(url: str) -> tuple[bool, str]:
    """HTTP GET to unsubscribe URL."""
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = client.get(url)
        if resp.status_code in (200, 201, 202, 204):
            return True, f"HTTP GET {resp.status_code}"
        return False, f"HTTP GET returned {resp.status_code}"
    except httpx.TimeoutException:
        return False, "HTTP GET timed out after 15s"
    except Exception as e:
        return False, f"HTTP GET error: {e}"


def _mailto_unsubscribe(mailto_addr: str, gmail_svc) -> tuple[bool, str]:
    """Send an unsubscribe email via Gmail API."""
    import base64
    from email.mime.text import MIMEText

    try:
        # Parse addr and subject from mailto (e.g. unsub@example.com?subject=Unsubscribe)
        parts = mailto_addr.split("?", 1)
        addr = parts[0].strip()
        subject = "Unsubscribe"
        if len(parts) > 1:
            for param in parts[1].split("&"):
                if param.lower().startswith("subject="):
                    subject = param.split("=", 1)[1]
                    break

        msg = MIMEText("")
        msg["To"] = addr
        msg["Subject"] = subject
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        gmail_svc.users().messages().send(userId="me", body={"raw": raw}).execute()
        return True, f"Unsubscribe email sent to {addr}"
    except Exception as e:
        return False, f"Mailto unsubscribe error: {e}"


# ---------------------------------------------------------------------------
# Post-unsubscribe actions
# ---------------------------------------------------------------------------

def _archive_sender_messages(sender_email: str, gmail_client) -> int:
    """Remove all messages from this sender from the inbox."""
    try:
        resp = gmail_client.list_messages(
            query=f"from:{sender_email} in:inbox", max_results=100
        )
        ids = [m["id"] for m in resp.get("messages", [])]
        if not ids:
            return 0

        # Process in batches
        from ..config import GMAIL_MAX_BATCH
        archived = 0
        for i in range(0, len(ids), GMAIL_MAX_BATCH):
            batch = ids[i : i + GMAIL_MAX_BATCH]
            gmail_client.batch_modify_messages(batch, remove_labels=["INBOX"])
            archived += len(batch)
        return archived
    except Exception as e:
        print(f"[unsubscribe] Archive error for {sender_email}: {e}", file=sys.stderr)
        return 0


def _create_skip_inbox_filter(sender_email: str, gmail_client) -> bool:
    """Create a Gmail filter that auto-archives future messages from this sender."""
    try:
        gmail_client.create_filter({
            "criteria": {"from": sender_email},
            "action": {"removeLabelIds": ["INBOX"]},
        })
        return True
    except Exception as e:
        print(f"[unsubscribe] Filter creation error for {sender_email}: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------

def execute_unsubscribe(
    info: UnsubscribeInfo,
    also_archive_existing: bool = True,
    create_block_filter: bool = False,
    gmail_client=None,
) -> dict:
    """
    Execute unsubscription for one sender.

    Returns a result dict with status, method_used, archived_count, etc.
    """
    from ..auth import get_gmail_service
    if gmail_client is None:
        from .client import gmail_client as _gc
        gmail_client = _gc

    op = repositories.create_unsubscribe_op(
        sender_email=info.sender_email,
        method=info.method,
    )

    result: dict = {
        "sender_email": info.sender_email,
        "method_used": None,
        "status": "failed",
        "archived_count": 0,
        "filter_created": False,
        "error": None,
    }

    if not info.has_header or info.method == "none":
        op.status = "no_header"
        op.error_message = "No List-Unsubscribe header found."
        repositories.update_unsubscribe_op(op)
        result["status"] = "no_header"
        result["error"] = op.error_message
        return result

    # Execute the unsubscribe
    success = False
    message = ""

    if info.method == "http_post" and info.url:
        op.unsubscribe_url = info.url
        success, message = _http_post_unsubscribe(info.url)
        result["method_used"] = "http_post"

    elif info.method == "http_get" and info.url:
        op.unsubscribe_url = info.url
        success, message = _http_get_unsubscribe(info.url)
        result["method_used"] = "http_get"

    elif info.method == "mailto" and info.mailto_addr:
        op.unsubscribe_email = info.mailto_addr
        try:
            svc = get_gmail_service()
            success, message = _mailto_unsubscribe(info.mailto_addr, svc)
        except Exception as e:
            success, message = False, str(e)
        result["method_used"] = "mailto"

    now = datetime.now(timezone.utc).isoformat()
    if success:
        op.status = "completed"
        op.completed_at = now
        result["status"] = "success"

        # Post-unsubscribe: archive existing
        if also_archive_existing:
            archived = _archive_sender_messages(info.sender_email, gmail_client)
            op.archived_count = archived
            result["archived_count"] = archived

        # Post-unsubscribe: create block filter
        if create_block_filter:
            created = _create_skip_inbox_filter(info.sender_email, gmail_client)
            op.filter_created = created
            result["filter_created"] = created

    else:
        op.status = "failed"
        op.error_message = message
        result["error"] = message

    repositories.update_unsubscribe_op(op)
    return result


# ---------------------------------------------------------------------------
# Candidate detection helpers
# ---------------------------------------------------------------------------

def get_most_recent_message_for_sender(sender_email: str, gmail_client) -> Optional[dict]:
    """Return the most recent message from a sender to extract headers."""
    try:
        resp = gmail_client.list_messages(
            query=f"from:{sender_email}", max_results=1
        )
        msgs = resp.get("messages", [])
        if not msgs:
            return None
        return gmail_client.get_message(msgs[0]["id"], msg_format="metadata")
    except Exception:
        return None
