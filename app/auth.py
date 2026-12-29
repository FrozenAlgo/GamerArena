from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time

from fastapi import HTTPException, Request, status

from app.config import settings

SESSION_COOKIE = "ga_admin_session"
ISSUER = "gamerarena-admin"
MAX_LOGIN_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 300
MAX_CHAT_REQUESTS = 20
CHAT_RATE_WINDOW_SECONDS = 300
MAX_BOOKING_LOOKUPS = 30
BOOKING_LOOKUP_WINDOW_SECONDS = 300

_ephemeral_secret = secrets.token_urlsafe(48)


def _signing_key() -> bytes:
    return (settings.session_secret or _ephemeral_secret).encode("utf-8")


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = 4 - len(text) % 4
    if padding != 4:
        text += "=" * padding
    return base64.urlsafe_b64decode(text.encode("ascii"))


def _sign(payload: bytes) -> bytes:
    return hmac.new(_signing_key(), payload, hashlib.sha256).digest()


def create_session_token(username: str) -> tuple[str, int]:
    """Return (token, ttl_seconds). Token is an HMAC-signed JSON payload."""
    ttl_seconds = settings.admin_session_ttl_minutes * 60
    expires_at = int(time.time()) + ttl_seconds
    payload = json.dumps(
        {"iss": ISSUER, "sub": username, "exp": expires_at, "jti": secrets.token_hex(8)},
        separators=(",", ":"),
    ).encode("utf-8")
    body = _b64encode(payload)
    signature = _b64encode(_sign(body.encode("utf-8")))
    return f"{body}.{signature}", ttl_seconds


def verify_session_token(token: str) -> str | None:
    """Verify an admin session token and return the username, or None."""
    try:
        body, signature = token.split(".", 1)
    except ValueError:
        return None
    expected_signature = _b64encode(_sign(body.encode("utf-8")))
    if not hmac.compare_digest(expected_signature.encode("ascii"), signature.encode("ascii")):
        return None
    try:
        payload = json.loads(_b64decode(body))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("iss") != ISSUER:
        return None
    expires_at = payload.get("exp")
    if not isinstance(expires_at, int) or expires_at <= int(time.time()):
        return None
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        return None
    return username


def authenticate_admin(username: str, password: str) -> bool:
    if not settings.admin_password:
        return False
    username_ok = hmac.compare_digest(
        username.encode("utf-8"), settings.admin_username.encode("utf-8")
    )
    password_ok = hmac.compare_digest(
        password.encode("utf-8"), settings.admin_password.encode("utf-8")
    )
    return username_ok and password_ok


# Brute-force protection (in-memory, per client identifier).
_attempts_lock = threading.Lock()
_failed_attempts: dict[str, list[float]] = {}
_chat_attempts_lock = threading.Lock()
_chat_attempts: dict[str, list[float]] = {}
_booking_lookup_lock = threading.Lock()
_booking_lookup_attempts: dict[str, list[float]] = {}


def _prune(identifier: str, now: float) -> list[float]:
    attempts = _failed_attempts.get(identifier, [])
    return [t for t in attempts if now - t < LOGIN_LOCKOUT_SECONDS]


def check_login_rate_limit(identifier: str) -> None:
    with _attempts_lock:
        now = time.time()
        attempts = _prune(identifier, now)
        if len(attempts) >= MAX_LOGIN_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Please try again later.",
            )
        _failed_attempts[identifier] = attempts


def record_failed_login(identifier: str) -> None:
    with _attempts_lock:
        attempts = _prune(identifier, time.time())
        attempts.append(time.time())
        _failed_attempts[identifier] = attempts


def clear_failed_logins(identifier: str) -> None:
    with _attempts_lock:
        _failed_attempts.pop(identifier, None)


def check_chat_rate_limit(identifier: str) -> None:
    now = time.time()
    with _chat_attempts_lock:
        attempts = [
            timestamp
            for timestamp in _chat_attempts.get(identifier, [])
            if now - timestamp < CHAT_RATE_WINDOW_SECONDS
        ]
        if len(attempts) >= MAX_CHAT_REQUESTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many chat requests. Try again later.",
            )
        attempts.append(now)
        _chat_attempts[identifier] = attempts


def check_booking_lookup_rate_limit(identifier: str) -> None:
    now = time.time()
    with _booking_lookup_lock:
        attempts = [
            timestamp
            for timestamp in _booking_lookup_attempts.get(identifier, [])
            if now - timestamp < BOOKING_LOOKUP_WINDOW_SECONDS
        ]
        if len(attempts) >= MAX_BOOKING_LOOKUPS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many reservation lookups. Try again later.",
            )
        attempts.append(now)
        _booking_lookup_attempts[identifier] = attempts


def extract_session_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        return token
    custom = request.headers.get("x-admin-token")
    if custom:
        return custom.strip()
    return None


def require_admin(request: Request) -> str:
    """Dependency that requires a valid admin session (cookie or Bearer token)."""
    if not settings.admin_login_enabled or not settings.admin_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Admin login is not configured. Set ADMIN_PASSWORD and "
                "SESSION_SECRET; in production, SESSION_SECRET must be at least "
                "32 characters."
            ),
        )
    token = extract_session_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    username = verify_session_token(token)
    if username is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return username
