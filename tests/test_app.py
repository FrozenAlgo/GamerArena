from __future__ import annotations

import json
import unittest
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import normalize_database_url, settings as app_settings, venue_today
from app.db import Base, get_db, init_db
from app.main import _steam_game_artwork_url, app
from app.models import Booking
from app.services.assistant import build_system_prompt, test_parse_helper


class GamingArenaAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.test_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.test_engine)
        self.TestingSession = sessionmaker(
            bind=self.test_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

        def override_get_db():
            session = self.TestingSession()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)
        self.today = venue_today()
        self.tomorrow = (self.today + timedelta(days=1)).isoformat()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.test_engine.dispose()

    def test_database_url_normalization(self) -> None:
        self.assertEqual(
            normalize_database_url("postgres://u:p@host:5432/db"),
            "postgresql+psycopg://u:p@host:5432/db",
        )
        self.assertEqual(
            normalize_database_url("postgresql://u:p@host:5432/db"),
            "postgresql+psycopg://u:p@host:5432/db",
        )
        self.assertEqual(
            normalize_database_url("postgresql+psycopg://u:p@host:5432/db"),
            "postgresql+psycopg://u:p@host:5432/db",
        )

    def test_game_artwork_uses_matching_steam_result(self) -> None:
        image_url = "https://shared.akamai.steamstatic.com/store_item_assets/example.jpg"
        response = Mock()
        response.json.return_value = {
            "items": [
                {
                    "name": "ELDEN RING NIGHTREIGN",
                    "tiny_image": "https://shared.akamai.steamstatic.com/wrong.jpg",
                },
                {"name": "ELDEN RING", "tiny_image": image_url},
            ]
        }
        _steam_game_artwork_url.cache_clear()
        try:
            with patch("app.main.requests.get", return_value=response):
                self.assertEqual(_steam_game_artwork_url("Elden Ring"), image_url)
            response.json.return_value = {
                "items": [
                    {
                        "name": "Minecraft Dungeons",
                        "tiny_image": "https://shared.akamai.steamstatic.com/wrong.jpg",
                    }
                ]
            }
            with patch("app.main.requests.get", return_value=response):
                self.assertIsNone(_steam_game_artwork_url("Minecraft"))
        finally:
            _steam_game_artwork_url.cache_clear()

    def test_game_artwork_endpoint_redirects_and_rejects_unknown_titles(self) -> None:
        image_url = "https://shared.akamai.steamstatic.com/store_item_assets/example.jpg"
        with patch("app.main._steam_game_artwork_url", return_value=image_url):
            response = self.client.get(
                "/api/game-artwork",
                params={"title": "Elden Ring"},
                follow_redirects=False,
            )
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers["location"], image_url)

        with patch("app.main._steam_game_artwork_url") as artwork_lookup:
            response = self.client.get(
                "/api/game-artwork",
                params={"title": "Unlisted game"},
            )
        self.assertEqual(response.status_code, 404)
        artwork_lookup.assert_not_called()

    def test_existing_database_gets_management_key_columns(self) -> None:
        legacy_engine = create_engine("sqlite://")
        try:
            with legacy_engine.begin() as connection:
                connection.exec_driver_sql(
                    """
                    CREATE TABLE bookings (
                        id INTEGER PRIMARY KEY,
                        reference_code VARCHAR(16) NOT NULL,
                        customer_name VARCHAR(100) NOT NULL,
                        phone VARCHAR(25) NOT NULL,
                        requested_date DATE NOT NULL,
                        start_time TIME NOT NULL,
                        duration_hours INTEGER NOT NULL,
                        status VARCHAR(20) NOT NULL,
                        notes TEXT,
                        currency VARCHAR(10) NOT NULL,
                        total_amount INTEGER NOT NULL,
                        created_at DATETIME NOT NULL,
                        updated_at DATETIME NOT NULL
                    )
                    """
                )
            connected, _ = init_db(legacy_engine)
            self.assertTrue(connected)
            with legacy_engine.connect() as connection:
                columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        "PRAGMA table_info(bookings)"
                    )
                }
            self.assertIn("management_token_hash", columns)
            self.assertIn("management_token_expires_at", columns)
        finally:
            legacy_engine.dispose()

    def test_production_launcher_disables_reload_and_uses_configured_host(self) -> None:
        import run

        from app.config import settings

        production_settings = replace(
            settings,
            app_env="production",
            host="0.0.0.0",
            port=8080,
        )
        with patch("run.settings", production_settings):
            with patch("run.uvicorn.run") as runner:
                run.main()
        runner.assert_called_once_with(
            "app.main:app",
            host="0.0.0.0",
            port=8080,
            reload=False,
        )

    def test_frontend_and_catalog(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("GamerArena", home.text)
        self.assertIn("Your next game night starts here.", home.text)
        self.assertIn("Bitcount+Single", home.text)
        self.assertIn("Google+Sans+Code", home.text)
        self.assertIn("Montserrat", home.text)
        self.assertIn('id="agentFab"', home.text)
        self.assertIn('id="agentPanel"', home.text)
        self.assertIn('id="closeAgentBtn"', home.text)
        self.assertIn('aria-expanded="false"', home.text)
        self.assertNotIn('id="assistantModel"', home.text)
        self.assertNotIn('id="bookingAssistant"', home.text)
        self.assertIn('class="hero-art"', home.text)
        self.assertNotIn('data-tab="assistant"', home.text)

        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertNotIn("assistant_model", health.json())

        admin = self.client.get("/admin")
        self.assertEqual(admin.status_code, 200)
        self.assertIn("Sign in to manage bookings", admin.text)
        self.assertIn("admin-rail-nav", admin.text)
        for section in ("statsGrid", "filterForm", "bookingsTable"):
            self.assertIn(f'href="#{section}"', admin.text)
            self.assertIn(f'id="{section}"', admin.text)
        self.assertIn("Command center", admin.text)
        self.assertIn("Confirmed booking value", admin.text)
        self.assertNotIn("Revenue on hold", admin.text)
        for marker in (
            "availabilityExplorer",
            "filterRef",
            "filterManagementKey",
            "rescheduleModalBackdrop",
            "receiptModalBackdrop",
            "mobile-bottom-nav",
        ):
            self.assertIn(marker, home.text)
        self.assertNotIn('id="filterPhone"', home.text)

        css = self.client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("--zone-ps5", css.text)
        self.assertIn("--surface: #080a0f", css.text)
        self.assertIn("--primary: #ff3b4e", css.text)
        self.assertIn("--font-bitcount:", css.text)
        self.assertIn("--font-montserrat:", css.text)
        self.assertIn("--font-sanscode:", css.text)
        self.assertIn("@media (max-width: 520px)", css.text)

        js = self.client.get("/static/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("/api/bookings/estimate", js.text)
        self.assertIn("management_token: managementToken", js.text)
        self.assertIn("station-specs", js.text)

        res = self.client.get("/api/games")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["currency"], "PKR")
        self.assertEqual(len(data["games"]), 5)
        self.assertEqual(len(data["game_titles"]), 20)
        self.assertEqual(len(data["game_library"]), 20)

        missing_page = self.client.get("/definitely-not-a-page")
        self.assertEqual(missing_page.status_code, 404)
        self.assertIn("This page isn't in the arena", missing_page.text)

        missing_api = self.client.get("/api/definitely-not-an-endpoint")
        self.assertEqual(missing_api.status_code, 404)
        self.assertEqual(missing_api.json(), {"detail": "Not Found"})

        if app_settings.disable_docs:
            docs = self.client.get("/docs")
            self.assertEqual(docs.status_code, 403)
            self.assertIn("API documentation isn't available", docs.text)

    def test_bookings_date_filter_and_reschedule_conflict(self) -> None:
        day_two = (self.today + timedelta(days=2)).isoformat()

        b1 = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Player One",
                "phone": "03001112222",
                "requested_date": self.tomorrow,
                "start_time": "18:00",
                "duration_hours": 2,
                "items": [{"name": "vr", "quantity": 3}],
            },
        )
        self.assertEqual(b1.status_code, 201, b1.text)
        ref1 = b1.json()["reference_code"]

        b2 = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Player Two",
                "phone": "03003334444",
                "requested_date": day_two,
                "start_time": "18:00",
                "duration_hours": 2,
                "items": [{"name": "vr", "quantity": 1}],
            },
        )
        self.assertEqual(b2.status_code, 201, b2.text)
        ref2 = b2.json()["reference_code"]

        missing_lookup = self.client.get(
            "/api/bookings", params={"requested_date": self.tomorrow}
        )
        self.assertEqual(missing_lookup.status_code, 400)

        only_tomorrow = self.client.get(
            "/api/bookings", params={"reference_code": ref1}
        )
        self.assertEqual(only_tomorrow.status_code, 200)
        self.assertEqual(only_tomorrow.json()["total"], 1)
        self.assertEqual(only_tomorrow.json()["bookings"][0]["reference_code"], ref1)

        # Trying to reschedule b2 onto b1's full VR slot returns 409 Conflict.
        conflict_patch = self.client.patch(
            f"/api/bookings/{ref2}",
            json={
                "management_token": b2.json()["management_token"],
                "requested_date": self.tomorrow,
                "start_time": "18:00",
            },
        )
        self.assertEqual(conflict_patch.status_code, 409)

    def test_estimate_merges_aliases_and_rejects_invalid(self) -> None:
        res = self.client.post(
            "/api/bookings/estimate",
            json={
                "duration_hours": 2,
                "items": [
                    {"name": "PS5", "quantity": 1},
                    {"name": "VR", "quantity": 1},
                ]
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        line_totals = {line["name"]: line["line_total"] for line in data["lines"]}
        self.assertEqual(line_totals, {"ps5": 1000, "vr": 700})
        self.assertEqual(data["total"], 1700)
        self.assertEqual(len(data["lines"]), 2)

        aliases = self.client.post(
            "/api/bookings/estimate",
            json={
                "items": [
                    {"name": "PS5", "quantity": 2},
                    {"name": "PlayStation 5", "quantity": 1},
                    {"name": "VR", "quantity": 1},
                ]
            },
        )
        self.assertEqual(aliases.status_code, 200)
        self.assertEqual(aliases.json()["total"], 2200)
        self.assertEqual(len(aliases.json()["lines"]), 2)

        bad = self.client.post(
            "/api/bookings/estimate",
            json={"items": [{"name": "bowling", "quantity": 1}]},
        )
        self.assertEqual(bad.status_code, 422)

    def test_booking_prices_are_server_calculated_and_repriced_on_duration_change(self) -> None:
        created = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Price Test",
                "phone": "03001234567",
                "requested_date": self.tomorrow,
                "start_time": "18:00",
                "duration_hours": 1,
                "total_amount": 1,
                "items": [{"name": "ps5", "quantity": 1}],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        booking = created.json()
        self.assertEqual(created.headers.get("cache-control"), "no-store")
        self.assertEqual(len(booking["reference_code"].split("-", 1)[1]), 12)
        self.assertEqual(booking["total_amount"], 500)
        self.assertEqual(booking["items"][0]["line_total"], 500)

        updated = self.client.patch(
            f"/api/bookings/{booking['reference_code']}",
            json={
                "management_token": booking["management_token"],
                "duration_hours": 2,
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["total_amount"], 1000)
        self.assertEqual(updated.json()["items"][0]["line_total"], 1000)

    def test_customer_cancel_and_reschedule_require_private_management_key(self) -> None:
        created = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Phone Test",
                "phone": "0300-1234567",
                "requested_date": self.tomorrow,
                "start_time": "18:00",
                "items": [{"name": "vr", "quantity": 1}],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        booking = created.json()
        reference_code = booking["reference_code"]
        management_token = booking["management_token"]
        other_booking = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Other Reservation",
                "phone": "03005556666",
                "requested_date": self.tomorrow,
                "start_time": "18:00",
                "items": [{"name": "xbox", "quantity": 1}],
            },
        )
        self.assertEqual(other_booking.status_code, 201, other_booking.text)
        other_management_token = other_booking.json()["management_token"]
        self.assertNotIn("phone", booking)
        self.assertNotIn("customer_name", booking)
        self.assertNotIn("notes", booking)
        session = self.TestingSession()
        try:
            row = session.query(Booking).filter_by(
                reference_code=reference_code
            ).one()
            self.assertEqual(len(row.management_token_hash), 64)
            self.assertNotEqual(row.management_token_hash, management_token)
            self.assertIsNotNone(row.management_token_expires_at)
        finally:
            session.close()

        public_receipt = self.client.get(f"/api/bookings/{reference_code}")
        self.assertEqual(public_receipt.status_code, 200)
        self.assertEqual(public_receipt.headers.get("cache-control"), "no-store")
        self.assertNotIn("phone", public_receipt.json())
        self.assertNotIn("customer_name", public_receipt.json())
        self.assertNotIn("notes", public_receipt.json())
        self.assertNotIn("management_token", public_receipt.json())
        listed_receipt = self.client.get(
            "/api/bookings", params={"reference_code": reference_code}
        )
        self.assertEqual(listed_receipt.status_code, 200)
        self.assertNotIn(
            "management_token", listed_receipt.json()["bookings"][0]
        )

        missing_management_key = self.client.patch(
            f"/api/bookings/{reference_code}", json={"notes": "change"}
        )
        self.assertEqual(missing_management_key.status_code, 422)
        wrong_management_key = self.client.patch(
            f"/api/bookings/{reference_code}",
            json={
                "management_token": other_management_token,
                "notes": "change",
            },
        )
        self.assertEqual(wrong_management_key.status_code, 403)

        missing_cancel_key = self.client.post(
            f"/api/bookings/{reference_code}/cancel"
        )
        self.assertEqual(missing_cancel_key.status_code, 422)
        wrong_cancel_key = self.client.post(
            f"/api/bookings/{reference_code}/cancel",
            json={"management_token": other_management_token},
        )
        self.assertEqual(wrong_cancel_key.status_code, 403)
        session = self.TestingSession()
        try:
            row = session.query(Booking).filter_by(
                reference_code=reference_code
            ).one()
            row.management_token_expires_at = datetime.now(timezone.utc) - timedelta(
                seconds=1
            )
            session.commit()
        finally:
            session.close()
        expired_key = self.client.post(
            f"/api/bookings/{reference_code}/cancel",
            json={"management_token": management_token},
        )
        self.assertEqual(expired_key.status_code, 403)
        session = self.TestingSession()
        try:
            row = session.query(Booking).filter_by(
                reference_code=reference_code
            ).one()
            row.management_token_expires_at = datetime.now(timezone.utc) + timedelta(
                days=1
            )
            session.commit()
        finally:
            session.close()
        matched_cancel = self.client.post(
            f"/api/bookings/{reference_code}/cancel",
            json={"management_token": management_token},
        )
        self.assertEqual(matched_cancel.status_code, 200, matched_cancel.text)
        session = self.TestingSession()
        try:
            row = session.query(Booking).filter_by(
                reference_code=reference_code
            ).one()
            self.assertIsNone(row.management_token_hash)
            self.assertIsNone(row.management_token_expires_at)
        finally:
            session.close()

    def test_booking_crud_availability_and_midnight_overlap(self) -> None:
        # Create a late-night booking crossing midnight (23:30 -> 01:30) for all 3 VR pods.
        create = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Ali Raza",
                "phone": "0300-1234567",
                "requested_date": self.tomorrow,
                "start_time": "23:30",
                "duration_hours": 2,
                "notes": "Birthday squad",
                "items": [{"name": "vr", "quantity": 3}],
            },
        )
        self.assertEqual(create.status_code, 201, create.text)
        booking = create.json()
        ref = booking["reference_code"]
        self.assertTrue(ref.startswith("GA-"))
        self.assertEqual(booking["total_amount"], 2100)
        self.assertEqual(booking["status"], "confirmed")

        # Availability at 00:30 (overlaps 23:30-01:30) shows 0 VR pods free.
        avail = self.client.post(
            "/api/bookings/availability",
            json={
                "requested_date": self.tomorrow,
                "start_time": "00:30",
                "duration_hours": 1,
            },
        )
        self.assertEqual(avail.status_code, 200)
        vr_slot = next(s for s in avail.json()["stations"] if s["station_id"] == "vr")
        self.assertEqual(vr_slot["reserved"], 3)
        self.assertEqual(vr_slot["available"], 0)

        # Overbooking the overlapping slot returns 409 Conflict.
        conflict = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Sara Khan",
                "phone": "0311-9876543",
                "requested_date": self.tomorrow,
                "start_time": "00:30",
                "duration_hours": 1,
                "items": [{"name": "vr", "quantity": 1}],
            },
        )
        self.assertEqual(conflict.status_code, 409)

        # Lookup & filter.
        fetched = self.client.get(f"/api/bookings/{ref}")
        self.assertEqual(fetched.status_code, 200)
        self.assertNotIn("notes", fetched.json())

        filtered = self.client.get("/api/bookings", params={"reference_code": ref})
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.json()["total"], 1)

        phone_lookup = self.client.get(
            "/api/bookings", params={"phone": "03001234567"}
        )
        self.assertEqual(phone_lookup.status_code, 400)

        # Reschedule to an open time and update notes.
        patched = self.client.patch(
            f"/api/bookings/{ref}",
            json={
                "management_token": booking["management_token"],
                "start_time": "15:00",
                "notes": "Moved to afternoon",
            },
        )
        self.assertEqual(patched.status_code, 200)
        self.assertNotIn("notes", patched.json())
        session = self.TestingSession()
        try:
            row = session.query(Booking).filter_by(reference_code=ref).one()
            self.assertEqual(row.notes, "Moved to afternoon")
        finally:
            session.close()

        # Cancel frees up VR capacity immediately.
        cancelled = self.client.post(
            f"/api/bookings/{ref}/cancel",
            json={"management_token": booking["management_token"]},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], "cancelled")

        # Modifying a cancelled booking fails cleanly.
        edit_cancelled = self.client.patch(
            f"/api/bookings/{ref}",
            json={"management_token": booking["management_token"], "notes": "Nope"},
        )
        self.assertEqual(edit_cancelled.status_code, 403)

    def test_booking_validation_rejects_closed_hours(self) -> None:
        bad = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Test User",
                "phone": "03001234567",
                "requested_date": self.tomorrow,
                "start_time": "09:00",
                "duration_hours": 1,
                "items": [{"name": "ps5", "quantity": 1}],
            },
        )
        self.assertEqual(bad.status_code, 422)

    def test_past_start_times_return_validation_errors(self) -> None:
        created = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Future Booking",
                "phone": "03001234567",
                "requested_date": self.tomorrow,
                "start_time": "18:00",
                "items": [{"name": "ps5", "quantity": 1}],
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        booking = created.json()

        with patch(
            "app.services.bookings.venue_now",
            return_value=datetime.combine(
                self.today, time(20, 0), tzinfo=timezone.utc
            ),
        ):
            availability = self.client.post(
                "/api/bookings/availability",
                json={
                    "requested_date": self.today.isoformat(),
                    "start_time": "18:00",
                    "duration_hours": 1,
                },
            )
            self.assertEqual(availability.status_code, 422)

            create_past = self.client.post(
                "/api/bookings",
                json={
                    "customer_name": "Past Booking",
                    "phone": "03005556666",
                    "requested_date": self.today.isoformat(),
                    "start_time": "18:00",
                    "items": [{"name": "xbox", "quantity": 1}],
                },
            )
            self.assertEqual(create_past.status_code, 422)

            reschedule_past = self.client.patch(
                f"/api/bookings/{booking['reference_code']}",
                json={
                    "management_token": booking["management_token"],
                    "requested_date": self.today.isoformat(),
                    "start_time": "18:00",
                },
            )
            self.assertEqual(reschedule_past.status_code, 422)

    def test_booking_window_cannot_extend_past_closing_time(self) -> None:
        bad = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Night Owl",
                "phone": "03009998888",
                "requested_date": self.tomorrow,
                "start_time": "02:00",
                "duration_hours": 2,
                "items": [{"name": "ps5", "quantity": 1}],
            },
        )
        self.assertEqual(bad.status_code, 422, bad.text)

        bad_avail = self.client.post(
            "/api/bookings/availability",
            json={
                "requested_date": self.tomorrow,
                "start_time": "02:00",
                "duration_hours": 2,
            },
        )
        self.assertEqual(bad_avail.status_code, 422, bad_avail.text)

    def test_different_operating_days_do_not_conflict(self) -> None:
        b1 = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Night One",
                "phone": "03001111111",
                "requested_date": self.tomorrow,
                "start_time": "01:00",
                "duration_hours": 1,
                "items": [{"name": "vr", "quantity": 3}],
            },
        )
        self.assertEqual(b1.status_code, 201, b1.text)

        b2 = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Night Two",
                "phone": "03002222222",
                "requested_date": (self.today + timedelta(days=2)).isoformat(),
                "start_time": "01:00",
                "duration_hours": 1,
                "items": [{"name": "vr", "quantity": 1}],
            },
        )
        # Same early-morning time on a different operating day is fine.
        self.assertEqual(b2.status_code, 201, b2.text)

    def test_admin_session_auth(self) -> None:
        from app.config import settings as config_settings

        patched = replace(
            config_settings,
            admin_username="admin",
            admin_password="secret123",
            session_secret="test-session-secret-long-enough-for-production",
            admin_session_ttl_minutes=60,
        )
        past_booking = self.client.post(
            "/api/bookings",
            json={
                "customer_name": "Past Booking",
                "phone": "03001234567",
                "requested_date": self.tomorrow,
                "start_time": "18:00",
                "items": [{"name": "ps5", "quantity": 1}],
            },
        )
        self.assertEqual(past_booking.status_code, 201, past_booking.text)
        session = self.TestingSession()
        try:
            row = session.query(Booking).filter_by(
                reference_code=past_booking.json()["reference_code"]
            ).one()
            row.requested_date = self.today - timedelta(days=1)
            row.start_time = time(18, 0)
            session.commit()
        finally:
            session.close()

        with patch("app.auth.settings", patched), patch("app.main.settings", patched):
            # Admin endpoints reject unauthenticated requests.
            anon = self.client.get("/api/admin/bookings")
            self.assertEqual(anon.status_code, 401)

            bad = self.client.post(
                "/api/admin/login",
                json={"username": "admin", "password": "wrong"},
            )
            self.assertEqual(bad.status_code, 401)

            ok = self.client.post(
                "/api/admin/login",
                json={"username": "admin", "password": "secret123"},
            )
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertIn("ga_admin_session", ok.cookies)

            me = self.client.get("/api/admin/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["username"], "admin")

            listed = self.client.get("/api/admin/bookings")
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(listed.json()["bookings"][0]["phone"], "03001234567")
            completed = self.client.get(
                "/api/admin/bookings", params={"status": "completed"}
            )
            self.assertEqual(completed.status_code, 200)
            self.assertEqual(completed.json()["bookings"][0]["display_status"], "completed")
            stats = self.client.get("/api/admin/stats")
            self.assertEqual(stats.status_code, 200)
            self.assertEqual(stats.json()["completed"], 1)

            admin_cancel = self.client.post(
                f"/api/admin/bookings/{past_booking.json()['reference_code']}/cancel"
            )
            self.assertEqual(admin_cancel.status_code, 200, admin_cancel.text)

            logout = self.client.post("/api/admin/logout")
            self.assertEqual(logout.status_code, 200)

            me_after = self.client.get("/api/admin/me")
            self.assertEqual(me_after.status_code, 401)

        for disabled_settings in (
            replace(patched, session_secret=None),
            replace(patched, admin_password=None),
            replace(patched, app_env="production", session_secret="too-short"),
        ):
            with patch("app.auth.settings", disabled_settings), patch(
                "app.main.settings", disabled_settings
            ):
                disabled_login = self.client.post(
                    "/api/admin/login",
                    json={"username": "admin", "password": "secret123"},
                )
                self.assertEqual(disabled_login.status_code, 503)

        production_settings = replace(patched, app_env="production")
        with patch("app.auth.settings", production_settings), patch(
            "app.main.settings", production_settings
        ):
            production_login = self.client.post(
                "/api/admin/login",
                json={"username": "admin", "password": "secret123"},
            )
            self.assertEqual(production_login.status_code, 200, production_login.text)
            self.assertIn("secure", production_login.headers["set-cookie"].lower())

            session_token = production_login.cookies["ga_admin_session"]
            production_me = self.client.get(
                "/api/admin/me",
                headers={"Authorization": f"Bearer {session_token}"},
            )
            self.assertEqual(production_me.status_code, 200, production_me.text)

    def test_assistant_prompt_and_response_normalization(self) -> None:
        prompt = build_system_prompt()
        self.assertIn("PlayStation 5", prompt)
        self.assertIn("Valorant", prompt)
        self.assertNotIn("{available_titles}", prompt)

        fenced = """```json
        {"reply": "Added PC gaming. Bowling is unavailable.", "items": [{"name": "PC", "quantity": 1}, {"name": "bowling", "quantity": 1}], "not_available": []}
        ```"""
        parsed = test_parse_helper(fenced)
        self.assertEqual(len(parsed.items), 1)
        self.assertEqual(parsed.items[0].name, "pc gaming")
        self.assertIn("bowling", parsed.not_available)

    def test_chat_endpoint_with_mocked_gemini(self) -> None:
        mock_reply = json.dumps(
            {
                "reply": "Sure! 2 PS5 and 1 VR comes to 2,700 PKR.",
                "items": [
                    {"name": "PS5", "quantity": 2},
                    {"name": "vr", "quantity": 1},
                ],
                "not_available": ["bowling"],
            }
        )
        with patch(
            "app.main.respond",
            return_value=test_parse_helper(mock_reply),
        ):
            res = self.client.post(
                "/api/chat",
                json={
                    "messages": [{"role": "user", "content": "2 PS5, 1 VR, 1 bowling"}],
                    "duration_hours": 2,
                },
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["estimate"]["total"], 2700)
        self.assertEqual(data["not_available"], ["bowling"])

        bad_role = self.client.post(
            "/api/chat",
            json={"messages": [{"role": "assistant", "content": "Hi"}]},
        )
        self.assertEqual(bad_role.status_code, 422)

    def test_chat_endpoint_rate_limit(self) -> None:
        answer = test_parse_helper(
            json.dumps({"reply": "Ready.", "items": [], "not_available": []})
        )
        client = TestClient(app, client=("203.0.113.17", 8000))
        with patch("app.main.respond", return_value=answer):
            for _ in range(20):
                result = client.post(
                    "/api/chat",
                    json={"messages": [{"role": "user", "content": "Hello"}]},
                )
                self.assertEqual(result.status_code, 200, result.text)

            limited = client.post(
                "/api/chat",
                json={"messages": [{"role": "user", "content": "Hello"}]},
            )
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(
            limited.json()["detail"],
            "Too many chat requests. Try again later.",
        )


if __name__ == "__main__":
    unittest.main()
