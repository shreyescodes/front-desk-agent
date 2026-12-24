-- Signing in: patients, whom the front desk invites, and the front desk's own staff (server/accounts.py).
-- Only additions: the version before this one can still run on it.

CREATE TABLE account (
  id           text PRIMARY KEY,
  role         text NOT NULL CHECK (role IN ('admin', 'patient')),
  email        text NOT NULL UNIQUE,            -- lower case
  password     text NOT NULL,                   -- scrypt, never the password itself
  patient_id   int UNIQUE,                      -- the clinic's patient. Only a patient has one
  made_at      timestamptz NOT NULL,
  disabled_at  timestamptz,
  failed       int NOT NULL DEFAULT 0,          -- wrong passwords in a row
  locked_until timestamptz,
  CHECK ((role = 'patient') = (patient_id IS NOT NULL))
);

CREATE TABLE invite (
  token      text PRIMARY KEY,                  -- SHA-256 of what is in the link, never the link itself
  role       text NOT NULL CHECK (role IN ('admin', 'patient')),
  patient_id int,
  made_by    text REFERENCES account (id),      -- NULL: made on the server's own machine (tools/admin.py)
  made_at    timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  used_at    timestamptz,
  CHECK ((role = 'patient') = (patient_id IS NOT NULL))
);

CREATE TABLE session (
  token      text PRIMARY KEY,                  -- SHA-256 of the cookie
  account_id text NOT NULL REFERENCES account (id),
  made_at    timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  ended_at   timestamptz
);

-- Who signed in, who looked at whose records, and who changed what. Ids only: no name, birth date, phone
-- number or email (R9).
CREATE TABLE audit (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at         timestamptz NOT NULL,
  account_id text REFERENCES account (id),
  action     text NOT NULL,
  target     text NOT NULL DEFAULT ''
);
CREATE INDEX audit_at ON audit (at);
