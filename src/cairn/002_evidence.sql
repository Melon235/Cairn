-- A single atomic publication pointer per workspace. The projection can be
-- rebuilt or advanced on a different schedule from evidence maintenance.
CREATE TABLE IF NOT EXISTS cairn_v1.evidence (
  store_id text NOT NULL,
  workspace_id text NOT NULL,
  revision text NOT NULL,
  generation text NOT NULL,
  view_hash text NOT NULL,
  backend text NOT NULL,
  mapping_hash text NOT NULL,
  mapping jsonb NOT NULL,
  published_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, workspace_id)
);
