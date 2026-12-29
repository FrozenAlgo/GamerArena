from __future__ import annotations

import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import normalize_database_url
from app.db import Base, get_db
from app.main import app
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
        self.tomorrow = (date.today() + timedelta(days=1)).isoformat()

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

    def test_frontend_and_catalog(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn("GamerArena", home.text)
        self.assertIn("agentFab", home.text)
        self.assertNotIn('data-tab="assistant"', home.text)

        admin = self.client.get("/admin")
        self.assertEqual(admin.status_code, 200)
        self.assertIn("Sign in to manage bookings", admin.text)
        for marker in (
            "availabilityExplorer",
            "filterDate",
            "rescheduleModalBackdrop",
            "receiptModalBackdrop",
            "mobile-bottom-nav",
        ):
            self.assertIn(marker, home.text)

        css = self.client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("--zone-ps5", css.text)

        js = self.client.get("/static/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("/api/bookings/estimate", js.text)

        res = self.client.get("/api/games")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["currency"], "PKR")
        self.assertEqual(len(data["games"]), 5)
        self.assertEqual(len(data["game_titles"]), 20)
        self.assertEqual(len(data["game_library"]), 20)

    def test_bookings_date_filter_and_reschedule_conflict(self) -> None:
        day_two = (date.today() + timedelta(days=2)).isoformat()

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
            "/api/bookings",
            params={"requested_date": self.tomorrow, "phone": "03001112222"},
        )
        self.assertEqual(only_tomorrow.status_code, 200)
        self.assertEqual(only_tomorrow.json()["total"], 1)
        self.assertEqual(only_tomorrow.json()["bookings"][0]["reference_code"], ref1)

        # Trying to reschedule b2 onto b1's full VR slot returns 409 Conflict.
        conflict_patch = self.client.patch(
            f"/api/bookings/{ref2}",
            json={"requested_date": self.tomorrow, "start_time": "18:00"},
        )
        self.assertEqual(conflict_patch.status_code, 409)

    def test_estimate_merges_aliases_and_rejects_invalid(self) -> None:
        res = self.client.post(
            "/api/bookings/estimate",
            json={
                "items": [
                    {"name": "PS5", "quantity": 2},
                    {"name": "PlayStation 5", "quantity": 1},
                    {"name": "VR", "quantity": 1},
                ]
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["total"], 3 * 500 + 700)
        self.assertEqual(len(data["lines"]), 2)

        bad = self.client.post(
            "/api/bookings/estimate",
            json={"items": [{"name": "bowling", "quantity": 1}]},
        )
        self.assertEqual(bad.status_code, 422)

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
        self.assertEqual(fetched.json()["notes"], "Birthday squad")

        filtered = self.client.get("/api/bookings", params={"phone": "03001234567"})
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.json()["total"], 1)

        # Partial phone numbers must NOT match (privacy-safe exact lookup).
        partial = self.client.get("/api/bookings", params={"phone": "1234567"})
        self.assertEqual(partial.status_code, 200)
        self.assertEqual(partial.json()["total"], 0)

        # Reschedule to an open time and update notes.
        patched = self.client.patch(
            f"/api/bookings/{ref}",
            json={"start_time": "15:00", "notes": "Moved to afternoon"},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["notes"], "Moved to afternoon")

        # Cancel frees up VR capacity immediately.
        cancelled = self.client.post(f"/api/bookings/{ref}/cancel")
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], "cancelled")

        # Modifying a cancelled booking fails cleanly.
        edit_cancelled = self.client.patch(
            f"/api/bookings/{ref}",
            json={"notes": "Nope"},
        )
        self.assertEqual(edit_cancelled.status_code, 400)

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
                "requested_date": (date.today() + timedelta(days=2)).isoformat(),
                "start_time": "01:00",
                "duration_hours": 1,
                "items": [{"name": "vr", "quantity": 1}],
            },
        )
        # Same early-morning time on a different operating day is fine.
        self.assertEqual(b2.status_code, 201, b2.text)

    def test_admin_session_auth(self) -> None:
        from dataclasses import replace

        from app.config import settings as config_settings

        patched = replace(
            config_settings,
            admin_username="admin",
            admin_password="secret123",
            session_secret="test-session-secret",
            admin_session_ttl_minutes=60,
        )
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
            stats = self.client.get("/api/admin/stats")
            self.assertEqual(stats.status_code, 200)

            logout = self.client.post("/api/admin/logout")
            self.assertEqual(logout.status_code, 200)

            me_after = self.client.get("/api/admin/me")
            self.assertEqual(me_after.status_code, 401)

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
                "reply": "Sure! 2 PS5 and 1 VR comes to 1,700 PKR.",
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
                json={"messages": [{"role": "user", "content": "2 PS5, 1 VR, 1 bowling"}]},
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["estimate"]["total"], 1700)
        self.assertEqual(data["not_available"], ["bowling"])

        bad_role = self.client.post(
            "/api/chat",
            json={"messages": [{"role": "assistant", "content": "Hi"}]},
        )
        self.assertEqual(bad_role.status_code, 422)


if __name__ == "__main__":
    unittest.main()
