CREATE TABLE IF NOT EXISTS firestore_sync_state (
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  user_key TEXT NOT NULL,
  synced_at_ts INTEGER NOT NULL,
  PRIMARY KEY (entity_type, entity_id)
);

CREATE INDEX IF NOT EXISTS idx_firestore_sync_state_user
ON firestore_sync_state(user_key, entity_type);
