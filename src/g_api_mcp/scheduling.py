"""Smart scheduling: free-slot finder for calendar_find_free_slots."""

from datetime import datetime, timedelta, timezone
from typing import Optional

import pytz

from ..utils.errors import MCPError
from .client import calendar_client


def _parse_dt(s: str, tz: pytz.BaseTzInfo) -> datetime:
    """Parse an ISO 8601 string into a timezone-aware datetime."""
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = tz.localize(dt)
    return dt.astimezone(tz)


def _merge_busy_intervals(
    intervals: list[tuple[datetime, datetime]],
    buffer: timedelta,
) -> list[tuple[datetime, datetime]]:
    """Merge overlapping/adjacent intervals and add buffer padding."""
    if not intervals:
        return []
    buffered = [(s - buffer, e + buffer) for s, e in intervals]
    buffered.sort(key=lambda x: x[0])
    merged = [buffered[0]]
    for start, end in buffered[1:]:
        if start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _is_in_working_hours(
    dt: datetime,
    wh_start: tuple[int, int],
    wh_end: tuple[int, int],
    working_days: list[int],
) -> bool:
    """Check if a datetime falls within working hours on a working day."""
    # ISO weekday: 1=Mon, 7=Sun
    if dt.isoweekday() not in working_days:
        return False
    t = (dt.hour, dt.minute)
    return wh_start <= t < wh_end


def _score_slot(
    start: datetime,
    wh_start: tuple[int, int],
    wh_end: tuple[int, int],
    preferred_time: str,
    existing_events: list[tuple[datetime, datetime]],
    working_days: list[int],
) -> float:
    """Score a candidate slot (0.0–1.0)."""
    hour = start.hour
    minute = start.minute

    # Time-of-day preference score
    midpoint = (wh_start[0] + wh_end[0]) / 2  # e.g. 13:00 for 9-17 window
    if preferred_time == "morning":
        pref_score = max(0.0, 1.0 - abs(hour - wh_start[0]) / max(midpoint - wh_start[0], 1))
    elif preferred_time == "afternoon":
        pref_score = max(0.0, 1.0 - abs(hour - midpoint) / max(wh_end[0] - midpoint, 1))
    else:
        # Prefer middle of the day (minimize distance from midpoint)
        pref_score = max(0.0, 1.0 - abs(hour + minute / 60 - midpoint) / max((wh_end[0] - wh_start[0]) / 2, 1))

    # Day balance: count events on this day
    day_events = sum(
        1 for s, e in existing_events
        if s.date() == start.date()
    )
    day_score = max(0.0, 1.0 - day_events * 0.15)

    # Cluster score: bonus for slots adjacent to existing meetings (nice back-to-back)
    # (subtle: not always desirable, weight low)
    cluster_score = 0.5  # neutral

    return 0.5 * pref_score + 0.3 * cluster_score + 0.2 * day_score


def find_free_slots(
    duration_minutes: int,
    participants: list[str],
    search_window_start: str,
    search_window_end: str,
    working_hours_start: str = "09:00",
    working_hours_end: str = "17:00",
    working_days: Optional[list[int]] = None,
    preferred_time: str = "any",
    buffer_minutes: int = 0,
    max_slots: int = 5,
    tz_str: str = "UTC",
) -> list[dict]:
    """Find available meeting slots respecting all participants' calendars."""
    tz = pytz.timezone(tz_str)
    wh_start_h, wh_start_m = map(int, working_hours_start.split(":"))
    wh_end_h, wh_end_m = map(int, working_hours_end.split(":"))
    wh_start = (wh_start_h, wh_start_m)
    wh_end = (wh_end_h, wh_end_m)
    w_days = working_days or [1, 2, 3, 4, 5]
    duration = timedelta(minutes=duration_minutes)
    buffer = timedelta(minutes=buffer_minutes)

    window_start = _parse_dt(search_window_start, tz)
    window_end = _parse_dt(search_window_end, tz)

    # Query freebusy for all participants
    freebusy_body = {
        "timeMin": window_start.isoformat(),
        "timeMax": window_end.isoformat(),
        "timeZone": tz_str,
        "items": [{"id": p} for p in participants],
    }
    fb_resp = calendar_client.get_freebusy(freebusy_body)

    # Collect all busy intervals
    all_busy: list[tuple[datetime, datetime]] = []
    for cal_data in fb_resp.get("calendars", {}).values():
        for b in cal_data.get("busy", []):
            s = _parse_dt(b["start"], tz)
            e = _parse_dt(b["end"], tz)
            all_busy.append((s, e))

    merged_busy = _merge_busy_intervals(all_busy, buffer)

    # Slide window across search range in 30-min increments
    slots = []
    cursor = window_start
    step = timedelta(minutes=30)

    while cursor + duration <= window_end and len(slots) < max_slots:
        slot_end = cursor + duration

        # Check working hours for start time
        if not _is_in_working_hours(cursor, wh_start, wh_end, w_days):
            cursor += step
            continue

        # Check that entire slot is within working hours
        slot_end_time = (slot_end.hour, slot_end.minute)
        if slot_end_time > wh_end and slot_end.date() == cursor.date():
            # Skip to next working day start
            next_day = (cursor + timedelta(days=1)).replace(
                hour=wh_start_h, minute=wh_start_m, second=0, microsecond=0
            )
            cursor = next_day
            continue

        # Check for conflicts with busy intervals
        conflict = False
        for busy_start, busy_end in merged_busy:
            if cursor < busy_end and slot_end > busy_start:
                conflict = True
                # Jump past this busy period
                cursor = busy_end
                break

        if not conflict:
            score = _score_slot(
                cursor, wh_start, wh_end, preferred_time, all_busy, w_days
            )
            slots.append({
                "start": cursor.isoformat(),
                "end": slot_end.isoformat(),
                "score": round(score, 3),
                "day_of_week": cursor.strftime("%A"),
                "notes": None,
            })
            cursor += step  # advance past found slot to find next candidate
        # If conflict, cursor was advanced past busy period above

    # Sort by score descending, return top N
    slots.sort(key=lambda s: s["score"], reverse=True)
    return slots[:max_slots]
