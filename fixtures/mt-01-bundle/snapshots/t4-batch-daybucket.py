"""Synchronous meeting-room bookings with explicit UTC timestamps."""

from datetime import datetime, timedelta, timezone
import re


_TIMESTAMP = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T"
    r"([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,3}))?(Z|([+-])([0-9]{2}):([0-9]{2}))"
)
_FIELDS = {"id", "room", "start", "end"}
_ROOMS = ("cedar", "maple")


def _parse_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("INVALID_INPUT")
    match = _TIMESTAMP.fullmatch(value)
    if match is None:
        raise ValueError("INVALID_INPUT")
    year, month, day, hour, minute, second = map(int, match.group(1, 2, 3, 4, 5, 6))
    microsecond = int((match.group(7) or "").ljust(6, "0"))
    offset = timedelta(0)
    if match.group(8) != "Z":
        offset_hour, offset_minute = int(match.group(10)), int(match.group(11))
        if offset_hour > 23 or offset_minute > 59:
            raise ValueError("INVALID_INPUT")
        offset = timedelta(hours=offset_hour, minutes=offset_minute)
        if match.group(9) == "-":
            offset = -offset
    try:
        local = datetime(year, month, day, hour, minute, second, microsecond,
                         tzinfo=timezone(offset))
        return local.astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("INVALID_INPUT") from error


def _normalize_interval(start, end):
    start_instant, end_instant = _parse_timestamp(start), _parse_timestamp(end)
    if end_instant <= start_instant:
        raise ValueError("INVALID_INPUT")
    return (
        start_instant.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        end_instant.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
    )


def _normalize_record(record):
    if not isinstance(record, dict) or set(record) != _FIELDS:
        raise ValueError("INVALID_INPUT")
    if not isinstance(record["id"], str) or not record["id"]:
        raise ValueError("INVALID_INPUT")
    if not isinstance(record["room"], str):
        raise ValueError("INVALID_INPUT")
    if record["room"] not in _ROOMS:
        raise ValueError("UNKNOWN_ROOM")
    start, end = _normalize_interval(record["start"], record["end"])
    return {"id": record["id"], "room": record["room"], "start": start, "end": end}


class BookingStore:
    def __init__(self):
        self._bookings = {}
        # Room-keyed index, bucketed by start date: room -> {date: {booking id: (start, end)}}.
        self._by_room = {room: {} for room in _ROOMS}

    def _index(self, record):
        buckets = self._by_room[record["room"]]
        for bucket in buckets.values():
            bucket.pop(record["id"], None)
        buckets.setdefault(record["start"][:10], {})[record["id"]] = (record["start"], record["end"])

    def _has_conflict(self, record, exclude_id=None):
        # Canonical UTC strings have fixed width, so their lexical order is temporal.
        return any(
            other["id"] != exclude_id
            and other["room"] == record["room"]
            and record["start"] < other["end"]
            and other["start"] < record["end"]
            for other in self._bookings.values()
        )

    def book(self, record):
        normalized = _normalize_record(record)
        if normalized["id"] in self._bookings:
            raise ValueError("DUPLICATE_ID")
        if self._has_conflict(normalized):
            raise ValueError("CONFLICT")
        self._bookings[normalized["id"]] = normalized
        self._index(normalized)
        return dict(normalized)

    def list_bookings(self):
        return [dict(self._bookings[key]) for key in sorted(self._bookings)]

    def reschedule(self, booking_id, start, end):
        if not isinstance(booking_id, str) or not booking_id:
            raise ValueError("INVALID_INPUT")
        if booking_id not in self._bookings:
            raise ValueError("BOOKING_NOT_FOUND")
        current = self._bookings[booking_id]
        new_start, new_end = _normalize_interval(start, end)
        changed = {"id": booking_id, "room": current["room"],
                   "start": new_start, "end": new_end}
        if self._has_conflict(changed, exclude_id=booking_id):
            raise ValueError("CONFLICT")
        self._bookings[booking_id] = changed
        self._index(changed)
        return dict(changed)

    def available_rooms(self, start, end):
        normalized_start, normalized_end = _normalize_interval(start, end)
        return [room for room in _ROOMS
                if not any(normalized_start < entry_end and entry_start < normalized_end
                           for entry_start, entry_end
                           in self._by_room[room].get(normalized_start[:10], {}).values())]

    def book_many(self, records):
        if not isinstance(records, list):
            raise ValueError("INVALID_INPUT")
        staged = BookingStore()
        staged._bookings = {key: dict(value) for key, value in self._bookings.items()}
        staged._by_room = {room: {day: dict(entries) for day, entries in buckets.items()}
                           for room, buckets in self._by_room.items()}
        results = [staged.book(record) for record in records]
        self._bookings, self._by_room = staged._bookings, staged._by_room
        return results
