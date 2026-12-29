from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import settings, venue_today


def _operating_minutes(value: time) -> int:
    """Minutes since venue open time, wrapping times before open_hour to the next day."""
    minutes = value.hour * 60 + value.minute
    if value.hour < settings.open_hour:
        minutes += 24 * 60
    return minutes - settings.open_hour * 60


def _venue_max_minutes() -> int:
    open_minutes = settings.open_hour * 60
    close_minutes = settings.close_hour * 60
    if close_minutes <= open_minutes:
        close_minutes += 24 * 60
    return close_minutes - open_minutes


def _validate_window_fits_hours(start_time: time, duration_hours: int) -> None:
    """Reject bookings that would extend past venue closing time."""
    if _operating_minutes(start_time) + duration_hours * 60 > _venue_max_minutes():
        raise ValueError("Booking must end by the venue closing time.")


def _is_valid_start_time(value: time) -> bool:
    return value.hour >= settings.open_hour or value.hour < settings.close_hour


def _clean_phone(value: str) -> str:
    phone = value.strip()
    digits = "".join(character for character in phone if character.isdigit())
    if not 7 <= len(digits) <= 15:
        raise ValueError("Phone number must contain 7 to 15 digits.")
    return digits


class Item(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    quantity: int = Field(ge=1, le=20)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = " ".join(value.strip().lower().split())
        if not cleaned:
            raise ValueError("Item name cannot be blank.")
        return cleaned


class StationInfo(BaseModel):
    id: str
    display_name: str
    rate: int
    currency: Literal["PKR"] = "PKR"
    billing_unit: str
    capacity: int
    description: str
    accent: str
    tagline: str


class GameTitleInfo(BaseModel):
    title: str
    genre: str
    platforms: list[str]


class GameCatalog(BaseModel):
    venue_name: str
    currency: Literal["PKR"] = "PKR"
    opening_hours: str
    open_hour: int
    close_hour: int
    games: list[StationInfo]
    game_titles: list[str]
    game_library: list[GameTitleInfo]


class EstimateLine(BaseModel):
    name: str
    display_name: str
    quantity: int
    rate: int
    billing_unit: str
    line_total: int


class PriceEstimate(BaseModel):
    currency: Literal["PKR"] = "PKR"
    lines: list[EstimateLine]
    total: int


class EstimateRequest(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=20)
    duration_hours: int = Field(default=1, ge=1, le=12)


class AvailabilityRequest(BaseModel):
    requested_date: date
    start_time: time
    duration_hours: int = Field(default=1, ge=1, le=12)

    @field_validator("requested_date")
    @classmethod
    def validate_requested_date(cls, value: date) -> date:
        if value < venue_today():
            raise ValueError("Requested date cannot be in the past.")
        return value

    @field_validator("start_time")
    @classmethod
    def validate_start_time(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("Use venue-local time without a timezone offset.")
        if not _is_valid_start_time(value):
            raise ValueError("Start time must be between 1:00 PM and 3:00 AM.")
        return value

    @model_validator(mode="after")
    def validate_window_within_venue_hours(self) -> "AvailabilityRequest":
        _validate_window_fits_hours(self.start_time, self.duration_hours)
        return self


class StationAvailability(BaseModel):
    station_id: str
    display_name: str
    capacity: int
    reserved: int
    available: int


class AvailabilityResponse(BaseModel):
    requested_date: date
    start_time: time
    duration_hours: int
    stations: list[StationAvailability]


class BookingCreateRequest(BaseModel):
    customer_name: str = Field(min_length=1, max_length=100)
    phone: str = Field(min_length=7, max_length=25)
    requested_date: date
    start_time: time
    duration_hours: int = Field(default=1, ge=1, le=12)
    items: list[Item] = Field(min_length=1, max_length=20)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("customer_name")
    @classmethod
    def validate_customer_name(cls, value: str) -> str:
        name = " ".join(value.strip().split())
        if not name:
            raise ValueError("Customer name cannot be blank.")
        return name

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return _clean_phone(value)

    @field_validator("requested_date")
    @classmethod
    def validate_requested_date(cls, value: date) -> date:
        if value < venue_today():
            raise ValueError("Requested date cannot be in the past.")
        return value

    @field_validator("start_time")
    @classmethod
    def validate_start_time(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("Use venue-local time without a timezone offset.")
        if not _is_valid_start_time(value):
            raise ValueError("Start time must be between 1:00 PM and 3:00 AM.")
        return value

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_window_within_venue_hours(self) -> "BookingCreateRequest":
        _validate_window_fits_hours(self.start_time, self.duration_hours)
        return self


class BookingUpdateRequest(BaseModel):
    management_token: str = Field(min_length=32, max_length=128)
    requested_date: date | None = None
    start_time: time | None = None
    duration_hours: int | None = Field(default=None, ge=1, le=12)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("requested_date")
    @classmethod
    def validate_requested_date(cls, value: date | None) -> date | None:
        if value is not None and value < venue_today():
            raise ValueError("Requested date cannot be in the past.")
        return value

    @field_validator("start_time")
    @classmethod
    def validate_start_time(cls, value: time | None) -> time | None:
        if value is None:
            return None
        if value.tzinfo is not None:
            raise ValueError("Use venue-local time without a timezone offset.")
        if not _is_valid_start_time(value):
            raise ValueError("Start time must be between 1:00 PM and 3:00 AM.")
        return value

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class BookingCancelRequest(BaseModel):
    management_token: str = Field(min_length=32, max_length=128)


class BookingItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    station_id: str
    station_name: str
    quantity: int
    unit_price: int
    line_total: int


class BookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_code: str
    customer_name: str
    phone: str
    requested_date: date
    start_time: time
    duration_hours: int
    status: Literal["confirmed", "cancelled"]
    display_status: Literal["confirmed", "cancelled", "completed"] | None = None
    notes: str | None
    currency: str
    total_amount: int
    created_at: datetime
    updated_at: datetime
    items: list[BookingItemResponse]


class BookingListResponse(BaseModel):
    bookings: list[BookingResponse]
    total: int


class CustomerBookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    reference_code: str
    requested_date: date
    start_time: time
    duration_hours: int
    status: Literal["confirmed", "cancelled"]
    currency: str
    total_amount: int
    created_at: datetime
    updated_at: datetime
    items: list[BookingItemResponse]


class CustomerBookingCreateResponse(CustomerBookingResponse):
    management_token: str


class CustomerBookingListResponse(BaseModel):
    bookings: list[CustomerBookingResponse]
    total: int


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=50)
    duration_hours: int = Field(default=1, ge=1, le=12)


class ChatResponse(BaseModel):
    reply: str
    items: list[Item] = Field(default_factory=list)
    not_available: list[str] = Field(default_factory=list)


class ChatAPIResponse(BaseModel):
    reply: str
    items: list[Item]
    not_available: list[str]
    estimate: PriceEstimate


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    database_connected: bool
    database_message: str
    assistant_configured: bool


class AdminLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class AdminStatsResponse(BaseModel):
    total: int
    confirmed: int
    cancelled: int
    completed: int
    today: int
    upcoming: int
    confirmed_revenue: int
    currency: str = "PKR"
