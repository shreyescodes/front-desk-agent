-- The mock clinic system's own tables. appointment blocks overlaps, appointment_loose allows overbooking.
CREATE EXTENSION IF NOT EXISTS btree_gist;
DROP TABLE IF EXISTS appointment, appointment_loose;
CREATE TABLE appointment (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  provider_id     int NOT NULL,
  patient_id      int NOT NULL,
  starts_at       timestamptz NOT NULL,
  ends_at         timestamptz NOT NULL,
  status          text NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled')),
  idempotency_key text UNIQUE,
  CHECK (ends_at > starts_at),
  CONSTRAINT no_provider_overlap EXCLUDE USING gist
    (provider_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&) WHERE (status = 'booked'),
  CONSTRAINT no_patient_overlap EXCLUDE USING gist
    (patient_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&) WHERE (status = 'booked')
);
CREATE TABLE appointment_loose (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, provider_id int, patient_id int,
  starts_at timestamptz, ends_at timestamptz, status text DEFAULT 'booked', idempotency_key text UNIQUE
);
