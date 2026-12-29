from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
import requests
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import (
    require_admin,
    authenticate_admin,
    create_session_token,
    check_chat_rate_limit,
    check_booking_lookup_rate_limit,
    check_login_rate_limit,
    record_failed_login,
    clear_failed_logins,
)
from app.config import settings, venue_now, venue_today
from app.catalog import GAME_LIBRARY, GAME_TITLES, STATIONS
from app.db import (
    DatabaseUnavailableError,
    check_db_health,
    get_db,
    init_db,
)
from app.models import Booking
from app.schemas import (
    AdminStatsResponse,
    AdminLoginRequest,
    AvailabilityRequest,
    AvailabilityResponse,
    BookingCancelRequest,
    BookingCreateRequest,
    BookingListResponse,
    BookingResponse,
    CustomerBookingCreateResponse,
    CustomerBookingListResponse,
    CustomerBookingResponse,
    BookingUpdateRequest,
    ChatAPIResponse,
    ChatRequest,
    EstimateRequest,
    GameCatalog,
    GameTitleInfo,
    HealthResponse,
    PriceEstimate,
    StationInfo,
)
from app.services.assistant import AssistantConfigurationError, respond
from app.services.bookings import (
    BookingNotFoundError,
    BookingManagementTokenError,
    BookingStateError,
    BookingWindowError,
    CapacityExceededError,
    InvalidStationError,
    calculate_estimate,
    booking_start_is_past,
    create_booking,
    issue_management_token,
    cancel_booking,
    check_availability,
    get_booking_by_reference,
    list_bookings,
    update_booking,
)
logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"
ADMIN_DIR = Path(__file__).resolve().parent / "admin"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if not settings.admin_login_enabled:
        logger.error(
            "Admin login is disabled: configure ADMIN_PASSWORD and SESSION_SECRET. "
            "In production, SESSION_SECRET must be at least 32 characters."
        )
    connected, message = init_db()
    if connected:
        logger.info(message)
    else:
        logger.warning(message)
    yield


app = FastAPI(
    title=f"{settings.venue_name} API",
    description=(
        "Station catalog, booking agent, live floor capacity, "
        "and Lakebase Postgres reservations for GamerArena."
    ),
    version="2.0.0",
    lifespan=lifespan,
    docs_url=None if settings.disable_docs else "/docs",
    redoc_url=None if settings.disable_docs else "/redoc",
    openapi_url=None if settings.disable_docs else "/openapi.json",
)


if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(DatabaseUnavailableError)
async def _handle_db_unavailable(
    _request: Request, exc: DatabaseUnavailableError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": str(exc)},
    )


@app.exception_handler(SQLAlchemyError)
async def _handle_sqlalchemy_error(
    _request: Request, _exc: SQLAlchemyError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "detail": (
                "PostgreSQL is currently unavailable. "
                "Start the database (or run `docker compose up -d`) and check DATABASE_URL in .env."
            )
        },
    )


@app.exception_handler(StarletteHTTPException)
async def _handle_http_exception(
    request: Request, exc: StarletteHTTPException
) -> Response:
    if exc.status_code != status.HTTP_404_NOT_FOUND:
        return await http_exception_handler(request, exc)

    if request.url.path == "/api" or request.url.path.startswith("/api/"):
        return await http_exception_handler(request, exc)

    return FileResponse(
        path=str(STATIC_DIR / "404.html"),
        status_code=status.HTTP_404_NOT_FOUND,
    )


if settings.disable_docs:
    @app.get("/docs", include_in_schema=False)
    @app.get("/docs/", include_in_schema=False)
    @app.get("/redoc", include_in_schema=False)
    @app.get("/redoc/", include_in_schema=False)
    def docs_not_allowed() -> FileResponse:
        return FileResponse(
            path=str(STATIC_DIR / "403.html"),
            status_code=status.HTTP_403_FORBIDDEN,
        )


@app.get("/", include_in_schema=False)
def serve_frontend() -> FileResponse:
    return FileResponse(path=str(STATIC_DIR / "index.html"))


@app.get("/admin", include_in_schema=False)
@app.get("/admin/", include_in_schema=False)
def admin_dashboard() -> FileResponse:
    return FileResponse(path=str(ADMIN_DIR / "index.html"))


@app.get("/api/health", response_model=HealthResponse, tags=["System"])
def health_check() -> HealthResponse:
    db_ok, db_message = check_db_health()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        app=settings.venue_name,
        database_connected=db_ok,
        database_message=db_message,
        assistant_configured=bool(settings.gemini_api_key),
    )


@app.get("/api/games", response_model=GameCatalog, tags=["Catalog"])
def get_catalog() -> GameCatalog:
    return GameCatalog(
        venue_name=settings.venue_name,
        currency="PKR",
        opening_hours=settings.opening_hours_label,
        open_hour=settings.open_hour,
        close_hour=settings.close_hour,
        games=[
            StationInfo(
                id=station.id,
                display_name=station.display_name,
                rate=station.rate,
                currency="PKR",
                billing_unit=station.billing_unit,
                capacity=station.capacity,
                description=station.description,
                accent=station.accent,
                tagline=station.tagline,
            )
            for station in STATIONS
        ],
        game_titles=GAME_TITLES,
        game_library=[
            GameTitleInfo(
                title=game.title,
                genre=game.genre,
                platforms=list(game.platforms),
            )
            for game in GAME_LIBRARY
        ],
    )


STEAM_ARTWORK_ALIASES = {
    "Grand Theft Auto V": ("Grand Theft Auto V Enhanced",),
    "Rainbow Six Siege": ("Tom Clancy's Rainbow Six Siege",),
}


@lru_cache(maxsize=64)
def _steam_game_artwork_url(title: str) -> str | None:
    response = requests.get(
        "https://store.steampowered.com/api/storesearch/",
        params={"term": title, "cc": "us", "l": "english"},
        timeout=(3, 8),
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        return None

    items = payload.get("items")
    if not isinstance(items, list):
        return None

    def normalize_title(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()

    accepted_names = {normalize_title(title)}
    accepted_names.update(
        normalize_title(alias)
        for alias in STEAM_ARTWORK_ALIASES.get(title, ())
    )
    for item in items:
        if not isinstance(item, dict):
            continue
        item_name = item.get("name")
        image_url = item.get("tiny_image")
        if not isinstance(item_name, str) or not isinstance(image_url, str):
            continue

        normalized_name = normalize_title(item_name)
        if normalized_name not in accepted_names:
            continue

        parsed_url = urlparse(image_url)
        if (
            parsed_url.scheme == "https"
            and parsed_url.hostname
            and (
                parsed_url.hostname == "steamstatic.com"
                or parsed_url.hostname.endswith(".steamstatic.com")
            )
        ):
            return image_url
    return None


@app.get("/api/game-artwork", tags=["Catalog"])
def get_game_artwork(title: str = Query(..., min_length=1, max_length=100)) -> Response:
    if title not in GAME_TITLES:
        raise HTTPException(status_code=404, detail="Game not found.")

    try:
        image_url = _steam_game_artwork_url(title)
    except (requests.RequestException, ValueError) as error:
        logger.warning("Steam artwork lookup failed for %s: %s", title, error)
        raise HTTPException(
            status_code=502, detail="Game artwork provider is unavailable."
        ) from error

    if image_url is None:
        raise HTTPException(status_code=404, detail="Artwork is not available.")
    return RedirectResponse(
        image_url,
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/chat", response_model=ChatAPIResponse, tags=["Assistant"])
def chat(payload: ChatRequest, request: Request) -> ChatAPIResponse:
    check_chat_rate_limit(request.client.host if request.client else "unknown")
    if payload.messages[-1].role != "user":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The last message must be from the user.",
        )

    messages = [
        {"role": message.role, "content": message.content}
        for message in payload.messages
    ]
    try:
        answer = respond(messages)
    except AssistantConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except (requests.RequestException, ValidationError, ValueError) as error:
        logger.exception("AI assistant generation failed.")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The AI assistant could not generate a valid response right now.",
        ) from error

    estimate = (
        calculate_estimate(answer.items, payload.duration_hours)
        if answer.items
        else PriceEstimate(currency="PKR", lines=[], total=0)
    )
    return ChatAPIResponse(
        reply=answer.reply,
        items=answer.items,
        not_available=answer.not_available,
        estimate=estimate,
    )


@app.post("/api/bookings/estimate", response_model=PriceEstimate, tags=["Bookings"])
def estimate_booking(payload: EstimateRequest) -> PriceEstimate:
    try:
        return calculate_estimate(payload.items, payload.duration_hours)
    except InvalidStationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@app.post(
    "/api/bookings/availability",
    response_model=AvailabilityResponse,
    tags=["Bookings"],
)
def get_availability(
    payload: AvailabilityRequest,
    db: Session = Depends(get_db),
) -> AvailabilityResponse:
    try:
        return check_availability(
            db,
            payload.requested_date,
            payload.start_time,
            payload.duration_hours,
        )
    except BookingWindowError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


@app.post(
    "/api/bookings",
    response_model=CustomerBookingCreateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Bookings"],
)
def submit_booking(
    payload: BookingCreateRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> CustomerBookingCreateResponse:
    response.headers["Cache-Control"] = "no-store"
    management_token, management_token_hash = issue_management_token()
    try:
        booking = create_booking(
            db, payload, management_token_hash=management_token_hash
        )
    except InvalidStationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    except CapacityExceededError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    except BookingWindowError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    return CustomerBookingCreateResponse(
        **CustomerBookingResponse.model_validate(booking).model_dump(),
        management_token=management_token,
    )


@app.get(
    "/api/bookings",
    response_model=CustomerBookingListResponse,
    tags=["Bookings"],
)
def fetch_bookings(
    request: Request,
    response: Response,
    phone: str | None = None,
    reference_code: str | None = None,
    db: Session = Depends(get_db),
) -> CustomerBookingListResponse:
    response.headers["Cache-Control"] = "no-store"
    if phone and phone.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Phone-number lookup is disabled. Search with a reference code.",
        )
    if not reference_code or not reference_code.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Look up a reservation with its reference code.",
        )
    check_booking_lookup_rate_limit(
        request.client.host if request.client else "unknown"
    )
    try:
        booking = get_booking_by_reference(db, reference_code)
    except BookingNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reservation was not found.",
        ) from error
    return CustomerBookingListResponse(
        bookings=[CustomerBookingResponse.model_validate(booking)],
        total=1,
    )


@app.get(
    "/api/bookings/{reference_code}",
    response_model=CustomerBookingResponse,
    tags=["Bookings"],
)
def fetch_booking(
    reference_code: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> CustomerBookingResponse:
    response.headers["Cache-Control"] = "no-store"
    check_booking_lookup_rate_limit(
        request.client.host if request.client else "unknown"
    )
    try:
        booking = get_booking_by_reference(db, reference_code)
    except BookingNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    return CustomerBookingResponse.model_validate(booking)


@app.patch(
    "/api/bookings/{reference_code}",
    response_model=CustomerBookingResponse,
    tags=["Bookings"],
)
def modify_booking(
    reference_code: str,
    payload: BookingUpdateRequest,
    db: Session = Depends(get_db),
) -> CustomerBookingResponse:
    try:
        booking = update_booking(db, reference_code, payload)
    except BookingNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except BookingManagementTokenError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from error
    except BookingStateError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error
    except BookingWindowError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    except CapacityExceededError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    return CustomerBookingResponse.model_validate(booking)


@app.post(
    "/api/bookings/{reference_code}/cancel",
    response_model=CustomerBookingResponse,
    tags=["Bookings"],
)
def cancel_existing_booking(
    reference_code: str,
    payload: BookingCancelRequest,
    db: Session = Depends(get_db),
) -> CustomerBookingResponse:
    try:
        booking = cancel_booking(
            db, reference_code, management_token=payload.management_token
        )
    except BookingNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except BookingManagementTokenError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(error),
        ) from error
    return CustomerBookingResponse.model_validate(booking)


# ---------- Admin endpoints ----------
@app.post("/api/admin/login", tags=["Admin"])
def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    response: Response,
) -> dict:
    client = request.client.host if request.client else "unknown"
    check_login_rate_limit(client)
    if not settings.admin_login_enabled or not settings.admin_password:
        logger.error(
            "Admin login is disabled: configure ADMIN_PASSWORD and SESSION_SECRET. "
            "In production, SESSION_SECRET must be at least 32 characters."
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Admin login is not configured. Set ADMIN_PASSWORD and "
                "SESSION_SECRET; in production, SESSION_SECRET must be at least "
                "32 characters."
            ),
        )
    if not authenticate_admin(payload.username, payload.password):
        record_failed_login(client)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    clear_failed_logins(client)
    token, expires_in = create_session_token(payload.username)
    response.set_cookie(
        key="ga_admin_session",
        value=token,
        max_age=expires_in,
        httponly=True,
        samesite="lax",
        secure=(
            settings.app_env.lower() == "production"
            or request.url.scheme == "https"
        ),
        path="/",
    )
    return {"authenticated": True, "username": payload.username, "expires_in": expires_in}


@app.post("/api/admin/logout", tags=["Admin"])
def admin_logout(request: Request, response: Response) -> dict:
    token = request.cookies.get("ga_admin_session")
    clear_failed_logins(request.client.host if request.client else "unknown")
    response.delete_cookie(
        key="ga_admin_session",
        path="/",
        samesite="lax",
    )
    return {"authenticated": False}


@app.get("/api/admin/me", tags=["Admin"])
def admin_me(
    username: str = Depends(require_admin),
) -> dict:
    return {"authenticated": True, "username": username}


@app.get(
    "/api/admin/bookings",
    response_model=BookingListResponse,
    tags=["Admin"],
)
def admin_list_bookings(
    db: Session = Depends(get_db),
    phone: str | None = None,
    reference_code: str | None = None,
    booking_status: str | None = Query(default=None, alias="status"),
    requested_date: date | None = None,
    limit: int = 200,
    _admin: str = Depends(require_admin),
) -> BookingListResponse:
    bookings = list_bookings(
        db,
        phone=phone,
        reference_code=reference_code,
        status=booking_status,
        requested_date=requested_date,
        limit=limit,
    )
    now = venue_now().replace(tzinfo=None)
    return BookingListResponse(
        bookings=[
            BookingResponse.model_validate(item).model_copy(
                update={
                    "display_status": (
                        "completed"
                        if item.status == "confirmed"
                        and booking_start_is_past(item, now)
                        else item.status
                    )
                }
            )
            for item in bookings
        ],
        total=len(bookings),
    )


@app.get(
    "/api/admin/bookings/{reference_code}",
    response_model=BookingResponse,
    tags=["Admin"],
)
def admin_get_booking(
    reference_code: str,
    db: Session = Depends(get_db),
    _admin: str = Depends(require_admin),
) -> BookingResponse:
    try:
        booking = get_booking_by_reference(db, reference_code)
    except BookingNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    response = BookingResponse.model_validate(booking)
    response.display_status = (
        "completed"
        if booking.status == "confirmed" and booking_start_is_past(booking)
        else booking.status
    )
    return response


@app.post(
    "/api/admin/bookings/{reference_code}/cancel",
    response_model=BookingResponse,
    tags=["Admin"],
)
def admin_cancel_booking(
    reference_code: str,
    db: Session = Depends(get_db),
    _admin: str = Depends(require_admin),
) -> BookingResponse:
    try:
        booking = cancel_booking(db, reference_code)
    except BookingNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    return BookingResponse.model_validate(booking)


@app.get("/api/admin/stats", response_model=AdminStatsResponse, tags=["Admin"])
def admin_stats(
    db: Session = Depends(get_db),
    _admin: str = Depends(require_admin),
) -> AdminStatsResponse:
    total = db.scalar(select(func.count(Booking.id))) or 0
    confirmed = db.scalar(
        select(func.count(Booking.id)).where(Booking.status == "confirmed")
    ) or 0
    cancelled = db.scalar(
        select(func.count(Booking.id)).where(Booking.status == "cancelled")
    ) or 0
    confirmed_bookings = list(
        db.scalars(select(Booking).where(Booking.status == "confirmed")).all()
    )
    today = venue_today()
    now = venue_now().replace(tzinfo=None)
    today_count = db.scalar(
        select(func.count(Booking.id))
        .where(Booking.status == "confirmed")
        .where(Booking.requested_date == today)
    ) or 0
    completed = sum(booking_start_is_past(item, now) for item in confirmed_bookings)
    upcoming = len(confirmed_bookings) - completed
    revenue = db.scalar(
        select(func.sum(Booking.total_amount)).where(Booking.status == "confirmed")
    ) or 0

    return {
        "total": total,
        "confirmed": confirmed,
        "cancelled": cancelled,
        "completed": completed,
        "today": today_count,
        "upcoming": upcoming,
        "confirmed_revenue": revenue,
        "currency": "PKR",
    }
