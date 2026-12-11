"""Delivery slots: hour-long windows in shop-local time (PKT, UTC+5)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from .reference import Reference

SLOT_FMT = "%Y-%m-%dT%H:%M"


def slot_key(dt: datetime) -> str:
    return dt.strftime(SLOT_FMT)


def parse_slot(key: str, tz) -> datetime:
    return datetime.strptime(key, SLOT_FMT).replace(tzinfo=tz)


def resolve_slot(ref: Reference, now: datetime, day_offset: Optional[int], hour: Optional[int],
                 minute: int = 0, asap: bool = False) -> Tuple[Optional[str], List[str], Optional[str]]:
    """Return (slot_key, notes, issue_code). issue_code blocks confirmation."""
    notes: List[str] = []
    first, last = ref.first_slot_hour, ref.last_slot_hour
    if asap and hour is None:
        candidate = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        if candidate.hour < first:
            candidate = candidate.replace(hour=first)
        if candidate.hour > last or candidate.date() != now.date():
            candidate = (now + timedelta(days=1)).replace(hour=first, minute=0, second=0, microsecond=0)
        notes.append("customer asked for the earliest slot")
        return slot_key(candidate), notes, None
    if hour is None:
        return None, notes, "missing_time"
    if not (first <= hour <= last):
        return None, notes, "outside_hours"
    base = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    start = base + timedelta(days=day_offset or 0)
    if start + timedelta(hours=1) <= now:
        if day_offset is None:
            start = start + timedelta(days=1)
            notes.append("requested time has passed today - moved to tomorrow")
        else:
            return None, notes, "time_passed"
    return slot_key(start), notes, None


def slot_label(key: Optional[str], now: datetime) -> Optional[str]:
    if not key:
        return None
    start = parse_slot(key, now.tzinfo)
    end = start + timedelta(hours=1)
    days = (start.date() - now.date()).days
    day = {0: "Today", 1: "Tomorrow"}.get(days, start.strftime("%a %d %b"))
    return f"{day} {_h(start)}-{_h(end)}"


def slot_label_roman(key: Optional[str], now: datetime) -> Optional[str]:
    if not key:
        return None
    start = parse_slot(key, now.tzinfo)
    end = start + timedelta(hours=1)
    days = (start.date() - now.date()).days
    day = {0: "aaj", 1: "kal"}.get(days, start.strftime("%d %b"))
    return f"{day} {_h(start)}-{_h(end)}"


def slot_to_roman_request(key: str, now: datetime) -> str:
    """Text a customer would type for this slot, e.g. 'aaj shaam 6 baje' (used by demo seeding)."""
    start = parse_slot(key, now.tzinfo)
    days = (start.date() - now.date()).days
    day = {0: "aaj", 1: "kal"}.get(days, "aaj")
    h = start.hour
    period = "subah" if h < 12 else "dopahar" if h < 16 else "shaam" if h < 20 else "raat"
    return f"{day} {period} {h % 12 or 12} baje"


def _h(dt: datetime) -> str:
    suffix = "AM" if dt.hour < 12 else "PM"
    return f"{dt.hour % 12 or 12} {suffix}"
