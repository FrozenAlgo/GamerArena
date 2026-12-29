-- Gaming Arena PostgreSQL Schema
-- Run this directly in psql or pgAdmin if you prefer manual setup.
-- The FastAPI app also runs equivalent table creation automatically on startup.

CREATE TABLE IF NOT EXISTS bookings (
    id SERIAL PRIMARY KEY,
    reference_code VARCHAR(16) NOT NULL UNIQUE,
    customer_name VARCHAR(100) NOT NULL,
    phone VARCHAR(25) NOT NULL,
    requested_date DATE NOT NULL,
    start_time TIME NOT NULL,
    duration_hours INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'confirmed',
    notes TEXT NULL,
    management_token_hash VARCHAR(64) NULL,
    management_token_expires_at TIMESTAMPTZ NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'PKR',
    total_amount INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_bookings_duration_hours CHECK (duration_hours >= 1 AND duration_hours <= 12),
    CONSTRAINT ck_bookings_total_amount CHECK (total_amount >= 0),
    CONSTRAINT ck_bookings_status CHECK (status IN ('confirmed', 'cancelled'))
);

ALTER TABLE bookings
    ADD COLUMN IF NOT EXISTS management_token_hash VARCHAR(64);
ALTER TABLE bookings
    ADD COLUMN IF NOT EXISTS management_token_expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_bookings_date_status
    ON bookings (requested_date, status);

CREATE INDEX IF NOT EXISTS ix_bookings_phone
    ON bookings (phone);

CREATE TABLE IF NOT EXISTS booking_items (
    id SERIAL PRIMARY KEY,
    booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    station_id VARCHAR(50) NOT NULL,
    station_name VARCHAR(80) NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price INTEGER NOT NULL,
    line_total INTEGER NOT NULL,
    CONSTRAINT ck_items_quantity CHECK (quantity >= 1 AND quantity <= 20),
    CONSTRAINT ck_items_unit_price CHECK (unit_price >= 0),
    CONSTRAINT ck_items_line_total CHECK (line_total >= 0)
);

CREATE INDEX IF NOT EXISTS ix_booking_items_booking_id
    ON booking_items (booking_id);

CREATE INDEX IF NOT EXISTS ix_booking_items_booking_station
    ON booking_items (booking_id, station_id);
