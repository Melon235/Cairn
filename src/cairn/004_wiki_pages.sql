-- One projection of the entire workspace page, including any pending revision.
-- As with records, the store watermark advances in the same transaction.
CREATE TABLE IF NOT EXISTS cairn_v1.wiki_pages (
  store_id text NOT NULL,
  workspace_id text NOT NULL,
  page_id text NOT NULL,
  latest_page_version text NOT NULL,
  page_state jsonb NOT NULL,
  PRIMARY KEY (store_id, workspace_id, page_id)
);
