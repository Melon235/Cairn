CREATE TABLE IF NOT EXISTS cairn_v1.archive_jobs (
  store_id text NOT NULL,
  archive_id text NOT NULL,
  sequence_id bigserial NOT NULL UNIQUE,
  pin jsonb NOT NULL,
  state text NOT NULL CHECK (state IN (
      'REQUESTED','PINNED','BUILDING','VERIFYING','VERIFIED','PUBLISHED','FAILED'
  )),
  attempts integer NOT NULL DEFAULT 0,
  verified_digest text,
  last_error text,
  PRIMARY KEY (store_id,archive_id)
);
CREATE TABLE IF NOT EXISTS cairn_v1.archive_requests (
  store_id text NOT NULL, key_digest text NOT NULL, archive_id text NOT NULL,
  PRIMARY KEY (store_id,key_digest),
  FOREIGN KEY (store_id,archive_id) REFERENCES cairn_v1.archive_jobs(store_id,archive_id)
);
CREATE TABLE IF NOT EXISTS cairn_v1.archive_catalog (
  store_id text NOT NULL, archive_id text NOT NULL, container_sha256 text NOT NULL,
  published_at timestamptz NOT NULL, scheduled_at timestamptz NOT NULL,
  PRIMARY KEY (store_id,archive_id),
  FOREIGN KEY (store_id,archive_id) REFERENCES cairn_v1.archive_jobs(store_id,archive_id)
);
CREATE TABLE IF NOT EXISTS cairn_v1.archive_events (
  event_id bigserial PRIMARY KEY, store_id text NOT NULL, archive_id text NOT NULL,
  event text NOT NULL, recorded_at timestamptz NOT NULL, error_code text,
  FOREIGN KEY (store_id,archive_id) REFERENCES cairn_v1.archive_jobs(store_id,archive_id)
);
CREATE INDEX IF NOT EXISTS archive_job_order ON cairn_v1.archive_jobs(store_id,sequence_id);
CREATE INDEX IF NOT EXISTS archive_events_by_job ON cairn_v1.archive_events(store_id,archive_id,event_id);
