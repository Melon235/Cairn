CREATE SCHEMA IF NOT EXISTS cairn_v1;
CREATE TABLE IF NOT EXISTS cairn_v1.watermarks (
  store_id text PRIMARY KEY,
  project_id text NOT NULL,
  revision text NOT NULL,
  projected_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cairn_v1.records (
  store_id text NOT NULL, channel text NOT NULL, memory_id text NOT NULL,
  record_version text NOT NULL, record jsonb NOT NULL,
  PRIMARY KEY (store_id, channel, memory_id)
);
CREATE TABLE IF NOT EXISTS cairn_v1.edges (
  store_id text NOT NULL, channel text NOT NULL, source_id text NOT NULL,
  edge_type text NOT NULL, target_id text NOT NULL, source_refs jsonb NOT NULL,
  PRIMARY KEY (store_id, channel, source_id, edge_type, target_id),
  FOREIGN KEY (store_id, channel, source_id)
    REFERENCES cairn_v1.records (store_id, channel, memory_id),
  FOREIGN KEY (store_id, channel, target_id)
    REFERENCES cairn_v1.records (store_id, channel, memory_id)
);
CREATE INDEX IF NOT EXISTS edge_target ON cairn_v1.edges (store_id, channel, target_id);
CREATE TABLE IF NOT EXISTS cairn_v1.receipts (
  store_id text NOT NULL, project_id text NOT NULL, key_digest text NOT NULL,
  change_id text NOT NULL, payload_hash text NOT NULL, receipt jsonb NOT NULL,
  PRIMARY KEY (store_id, project_id, key_digest),
  UNIQUE (store_id, project_id, change_id)
);
CREATE TABLE IF NOT EXISTS cairn_v1.outbox (
  store_id text NOT NULL, revision text NOT NULL, queued_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, revision)
);
