from __future__ import annotations

import contextlib
import hashlib
import hmac
import secrets
import string
import threading
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.catalog import STATIONS, STATION_BY_ID, resolve_station_id
from app.config import settings, venue_now, venue_today
from app.models import Booking, BookingItem
from app.schemas import (
    AvailabilityResponse,
    BookingCreateRequest,
    BookingUpdateRequest,
    EstimateLine,
    Item,
    PriceEstimate,
    StationAvailability,
    _venue_max_minutes,
)

_REF_ALPHABET = string.ascii_uppercase + string.digits

_PROCESS_LOCK = threading.Lock()


class BookingError(Exception):
    """Base error for booking domain issues."""


class InvalidStationError(BookingError):
    """Raised when a requested station does not exist."""


class CapacityExceededError(BookingError):
    """Raised when a time slot does not have enough available stations."""


class BookingWindowError(BookingError):
    """Raised when a booking window falls outside venue operating hours."""


class BookingNotFoundError(BookingError):
    """Raised when a booking reference code cannot be found."""


class BookingStateError(BookingError):
    """Raised when a state transition is invalid (e.g., editing a cancelled booking)."""


class BookingManagementTokenError(BookingError):
    """Raised when the customer management capability is invalid or expired."""


def _to_operating_minutes(value: time) -> int:
    """Convert a venue-local time into minutes since venue open, wrapping past midnight."""
    minutes = value.hour * 60 + value.minute
    if value.hour < settings.open_hour:
        minutes += 24 * 60
    return minutes - settings.open_hour * 60


def _absolute_window(
    requested_date: date, start_time: time, duration_hours: int
) -> tuple[datetime, datetime]:
    """Absolute start/end datetimes for a booking window.

    ``requested_date`` is the label of the operating day (which runs from 1:00 PM
    on that calendar date to 3:00 AM the next calendar date). Times before the
    opening hour therefore belong to the *next* calendar day.
    """
    day_offset = 1 if start_time.hour < settings.open_hour else 0
    start = datetime.combine(
        requested_date + timedelta(days=day_offset), start_time
    )
    return start, start + timedelta(hours=duration_hours)


def booking_start_is_past(booking: Booking, now: datetime | None = None) -> bool:
    current_time = now or venue_now().replace(tzinfo=None)
    start, _ = _absolute_window(
        booking.requested_date, booking.start_time, booking.duration_hours
    )
    return start <= current_time


def _validate_window(requested_date: date, start_time: time, duration_hours: int) -> None:
    """Reject windows outside venue hours or already in the past."""
    start_minutes = _to_operating_minutes(start_time)
    if start_minutes < 0 or start_minutes + duration_hours * 60 > _venue_max_minutes():
        raise BookingWindowError(
            "Bookings must start between 1:00 PM and 3:00 AM and end by the 3:00 AM closing time."
        )

    now = venue_now().replace(tzinfo=None)
    if requested_date < now.date():
        raise BookingWindowError("Requested date cannot be in the past.")
    start_dt, _ = _absolute_window(requested_date, start_time, duration_hours)
    if start_dt <= now:
        raise BookingWindowError("Requested start time has already passed.")


def _generate_reference_code(db: Session) -> str:
    for _ in range(10):
        suffix = "".join(secrets.choice(_REF_ALPHABET) for _ in range(12))
        code = f"GA-{suffix}"
        existing = db.scalar(
            select(Booking.id).where(Booking.reference_code == code)
        )
        if existing is None:
            return code
    return f"GA-{secrets.token_hex(6).upper()}"


def normalize_phone_digits(value: str) -> str:
    """Return only phone digits for exact stored-number comparisons."""
    return "".join(ch for ch in value if ch.isdigit())


def issue_management_token() -> tuple[str, str]:
    """Create a one-time high-entropy customer capability and its stored digest."""
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    return token, token_hash


def _management_token_expiry(requested_date: date) -> datetime:
    return datetime.combine(
        requested_date + timedelta(days=30),
        time.max,
        tzinfo=timezone.utc,
    )


def _verify_management_token(booking: Booking, token: str) -> None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires_at = booking.management_token_expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if (
        booking.management_token_hash is None
        or expires_at is None
        or expires_at <= datetime.now(timezone.utc)
        or not hmac.compare_digest(booking.management_token_hash, token_hash)
    ):
        raise BookingManagementTokenError(
            "A valid, unexpired reservation management key is required."
        )


def normalize_items(items: list[Item]) -> list[Item]:
    """Resolve station aliases and merge duplicate stations into single lines."""
    merged: dict[str, int] = {}
    for item in items:
        station_id = resolve_station_id(item.name)
        if station_id is None:
            raise InvalidStationError(
                f"'{item.name}' is not an available booking station."
            )
        new_qty = merged.get(station_id, 0) + item.quantity
        if new_qty > 20:
            raise InvalidStationError(
                f"Maximum quantity for '{station_id}' is 20 per booking."
            )
        merged[station_id] = new_qty
    return [Item(name=station_id, quantity=qty) for station_id, qty in merged.items()]


def calculate_estimate(items: list[Item], duration_hours: int) -> PriceEstimate:
    """Compute an itemized PKR price estimate from canonical station rates."""
    normalized = normalize_items(items)
    lines: list[EstimateLine] = []
    for item in normalized:
        station = STATION_BY_ID[item.name]
        lines.append(
            EstimateLine(
                name=station.id,
                display_name=station.display_name,
                quantity=item.quantity,
                rate=station.rate,
                billing_unit=station.billing_unit,
                line_total=station.rate
                * item.quantity
                * (duration_hours if station.billing_unit == "hour" else 1),
            )
        )
    return PriceEstimate(
        currency=settings.currency,
        lines=lines,
        total=sum(line.line_total for line in lines),
    )


@contextlib.contextmanager
def _booking_write_lock(db: Session, key: str):
    """Serialize capacity checks per calendar date to avoid double-booking races.

    On PostgreSQL this takes a transaction-scoped advisory lock keyed on the
    booking date; on other dialects (SQLite in tests) an in-process lock is used.
    """
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})
        yield
    else:
        with _PROCESS_LOCK:
            yield


def _reserved_counts_for_window(
    db: Session,
    requested_date: date,
    start_time: time,
    duration_hours: int,
    *,
    exclude_booking_id: int | None = None,
) -> dict[str, int]:
    """Reserved station counts for every booking overlapping the target window.

    Overlap is compared on absolute datetimes so bookings that cross midnight
    (e.g. 11:30 PM – 1:30 AM) correctly block early-morning windows of the same
    operating day.
    """
    window_start, window_end = _absolute_window(requested_date, start_time, duration_hours)
    query = select(Booking).where(
        Booking.requested_date == requested_date,
        Booking.status == "confirmed",
    )
    if exclude_booking_id is not None:
        query = query.where(Booking.id != exclude_booking_id)

    reserved: dict[str, int] = {}
    for booking in db.scalars(query).all():
        booking_start, booking_end = _absolute_window(
            booking.requested_date, booking.start_time, booking.duration_hours
        )
        if window_start < booking_end and booking_start < window_end:
            for line in booking.items:
                reserved[line.station_id] = (
                    reserved.get(line.station_id, 0) + line.quantity
                )
    return reserved


def check_availability(
    db: Session,
    requested_date: date,
    start_time: time,
    duration_hours: int,
) -> AvailabilityResponse:
    """Return remaining unit counts for every station in a time window."""
    _validate_window(requested_date, start_time, duration_hours)
    reserved = _reserved_counts_for_window(
        db, requested_date, start_time, duration_hours
    )
    stations = [
        StationAvailability(
            station_id=station.id,
            display_name=station.display_name,
            capacity=station.capacity,
            reserved=reserved.get(station.id, 0),
            available=max(0, station.capacity - reserved.get(station.id, 0)),
        )
        for station in STATIONS
    ]
    return AvailabilityResponse(
        requested_date=requested_date,
        start_time=start_time,
        duration_hours=duration_hours,
        stations=stations,
    )


def _validate_capacity(
    db: Session,
    requested_date: date,
    start_time: time,
    duration_hours: int,
    items: list[tuple[str, int]],
    *,
    exclude_booking_id: int | None = None,
) -> None:
    reserved = _reserved_counts_for_window(
        db,
        requested_date,
        start_time,
        duration_hours,
        exclude_booking_id=exclude_booking_id,
    )
    for station_id, quantity in items:
        station = STATION_BY_ID[station_id]
        already_booked = reserved.get(station_id, 0)
        remaining = max(0, station.capacity - already_booked)
        if quantity > remaining:
            raise CapacityExceededError(
                f"Only {remaining} {station.display_name} unit(s) available for "
                f"{requested_date.isoformat()} at {start_time.strftime('%H:%M')} "
                f"(you requested {quantity})."
            )


def create_booking(
    db: Session,
    payload: BookingCreateRequest,
    *,
    management_token_hash: str,
) -> Booking:
    """Validate station capacity and persist a confirmed booking."""
    with _booking_write_lock(db, f"booking:{payload.requested_date.isoformat()}"):
        _validate_window(
            payload.requested_date, payload.start_time, payload.duration_hours
        )
        estimate = calculate_estimate(payload.items, payload.duration_hours)
        _validate_capacity(
            db,
            payload.requested_date,
            payload.start_time,
            payload.duration_hours,
            [(line.name, line.quantity) for line in estimate.lines],
        )

        booking = Booking(
            reference_code=_generate_reference_code(db),
            customer_name=payload.customer_name,
            phone=normalize_phone_digits(payload.phone),
            requested_date=payload.requested_date,
            start_time=payload.start_time,
            duration_hours=payload.duration_hours,
            status="confirmed",
            notes=payload.notes,
            management_token_hash=management_token_hash,
            management_token_expires_at=_management_token_expiry(
                payload.requested_date
            ),
            currency=settings.currency,
            total_amount=estimate.total,
            items=[
                BookingItem(
                    station_id=line.name,
                    station_name=line.display_name,
                    quantity=line.quantity,
                    unit_price=line.rate,
                    line_total=line.line_total,
                )
                for line in estimate.lines
            ],
        )
        db.add(booking)
        db.commit()
        db.refresh(booking)
        return booking


def list_bookings(
    db: Session,
    *,
    phone: str | None = None,
    reference_code: str | None = None,
    status: str | None = None,
    requested_date: date | None = None,
    limit: int = 50,
    max_limit: int = 200,
) -> list[Booking]:
    """Query bookings with optional filters, newest first.

    Phone filters are available to the authenticated admin console and only match
    the complete normalized number.
    """
    query = select(Booking)
    if reference_code:
        query = query.where(Booking.reference_code == reference_code.strip().upper())
    if status in {"confirmed", "cancelled"}:
        query = query.where(Booking.status == status)
    if requested_date is not None:
        query = query.where(Booking.requested_date == requested_date)

    query = query.order_by(Booking.created_at.desc())
    bookings = list(db.scalars(query).all())

    if status in {"completed", "upcoming"}:
        now = venue_now().replace(tzinfo=None)
        bookings = [
            booking
            for booking in bookings
            if booking.status == "confirmed"
            and (
                booking_start_is_past(booking, now)
                if status == "completed"
                else not booking_start_is_past(booking, now)
            )
        ]

    if phone:
        target = normalize_phone_digits(phone)
        if not target:
            return []
        bookings = [
            b for b in bookings if normalize_phone_digits(b.phone) == target
        ]

    return bookings[: max(1, min(limit, max_limit))]


def get_booking_by_reference(db: Session, reference_code: str) -> Booking:
    code = reference_code.strip().upper()
    booking = db.scalar(select(Booking).where(Booking.reference_code == code))
    if booking is None:
        raise BookingNotFoundError(f"Booking '{code}' was not found.")
    return booking


def update_booking(
    db: Session, reference_code: str, payload: BookingUpdateRequest
) -> Booking:
    """Reschedule or update notes on an active booking."""
    booking = get_booking_by_reference(db, reference_code)
    _verify_management_token(booking, payload.management_token)
    if booking.status == "cancelled":
        raise BookingStateError("Cancelled bookings cannot be modified.")

    new_date = payload.requested_date or booking.requested_date
    new_time = payload.start_time or booking.start_time
    new_duration = payload.duration_hours or booking.duration_hours

    with _booking_write_lock(db, f"booking:{new_date.isoformat()}"):
        _validate_window(new_date, new_time, new_duration)

        if (
            new_date != booking.requested_date
            or new_time != booking.start_time
            or new_duration != booking.duration_hours
        ):
            _validate_capacity(
                db,
                new_date,
                new_time,
                new_duration,
                [(item.station_id, item.quantity) for item in booking.items],
                exclude_booking_id=booking.id,
            )
            estimate = calculate_estimate(
                [
                    Item(name=item.station_id, quantity=item.quantity)
                    for item in booking.items
                ],
                new_duration,
            )
            estimate_lines = {line.name: line for line in estimate.lines}
            for item in booking.items:
                item.line_total = estimate_lines[item.station_id].line_total
            booking.total_amount = estimate.total
            booking.requested_date = new_date
            booking.start_time = new_time
            booking.duration_hours = new_duration
            booking.management_token_expires_at = _management_token_expiry(new_date)

    if "notes" in payload.model_fields_set:
        booking.notes = payload.notes

    booking.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(booking)
    return booking


def cancel_booking(
    db: Session,
    reference_code: str,
    management_token: str | None = None,
) -> Booking:
    """Cancel a confirmed booking and release its station capacity."""
    booking = get_booking_by_reference(db, reference_code)
    if management_token is not None:
        _verify_management_token(booking, management_token)
    if booking.status == "cancelled":
        return booking
    booking.status = "cancelled"
    booking.management_token_hash = None
    booking.management_token_expires_at = None
    booking.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(booking)
    return booking
