CREATE TABLE IF NOT EXISTS call (
  id         text PRIMARY KEY,
  started_at timestamptz NOT NULL,
  ended_at   timestamptz,
  outcome    text
);
CREATE TABLE IF NOT EXISTS attempt (
  id          text PRIMARY KEY,
  call_id     text NOT NULL,
  patient_id  int NOT NULL,
  doctor_id   int NOT NULL,
  doctor_name text NOT NULL,
  starts_at   timestamptz NOT NULL,
  ends_at     timestamptz NOT NULL,
  sent_at     timestamptz NOT NULL,
  settled_at  timestamptz,
  told_at     timestamptz,  -- when the caller had heard "you're booked" to the end
  state       text NOT NULL DEFAULT 'SENT'
              CHECK (state IN ('SENT', 'BOOKED', 'TAKEN', 'REFUSED', 'UNKNOWN', 'NOT_BOOKED'))
);
-- R5 and R6 again, in the one place a bug in our own code cannot argue with.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_attempt_per_call ON attempt (call_id) WHERE state <> 'TAKEN';
CREATE UNIQUE INDEX IF NOT EXISTS one_unresolved_attempt_per_patient
  ON attempt (patient_id) WHERE state IN ('SENT', 'UNKNOWN');
CREATE TABLE IF NOT EXISTS staff_task (
  id         text PRIMARY KEY,  -- the attempt's id, or the call's id when nothing was attempted
  call_id    text NOT NULL,
  text       text NOT NULL,
  updated_at timestamptz NOT NULL,
  done_at    timestamptz  -- when somebody had dealt with it
);
CREATE TABLE IF NOT EXISTS call_event (
  id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  call_id text NOT NULL,
  at      timestamptz NOT NULL,
  kind    text NOT NULL,
  data    jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS call_event_by_call ON call_event (call_id, id);
