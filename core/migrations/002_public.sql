-- What a copy on the internet needs. Only additions: the version before this one can still run on it, so a deploy
-- can overlap with it, and can be rolled back.
ALTER TABLE call ADD COLUMN visitor  text;                          -- who may see it. NULL: made on this machine
ALTER TABLE call ADD COLUMN shown    boolean NOT NULL DEFAULT false; -- the owner lets every visitor see it
ALTER TABLE call ADD COLUMN cost_usd numeric(10, 5);                 -- NULL until it is known
ALTER TABLE call ADD COLUMN used     jsonb;                          -- tokens, letters and seconds

-- Does the clinic have what the caller was told? Asked once, right after they were told.
ALTER TABLE attempt ADD COLUMN checked_at timestamptz;
ALTER TABLE attempt ADD COLUMN agrees     boolean;

CREATE TABLE alert (
  key     text PRIMARY KEY,  -- one thing that went wrong is one message, however often it is noticed
  at      timestamptz NOT NULL,
  text    text NOT NULL,
  sent_at timestamptz
);
