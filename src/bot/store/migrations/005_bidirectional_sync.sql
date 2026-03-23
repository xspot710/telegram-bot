ALTER TABLE sessions ADD COLUMN sync_id TEXT;
UPDATE sessions
SET sync_id = 'session-' || id
WHERE sync_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_sync_id
ON sessions(sync_id);

ALTER TABLE daily_record_events ADD COLUMN sync_id TEXT;
ALTER TABLE daily_record_events ADD COLUMN updated_at_ts INTEGER;
UPDATE daily_record_events
SET sync_id = 'daily-record-event-' || id
WHERE sync_id IS NULL;
UPDATE daily_record_events
SET updated_at_ts = created_at_ts
WHERE updated_at_ts IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_daily_record_events_sync_id
ON daily_record_events(sync_id);

CREATE TABLE IF NOT EXISTS sync_tombstones (
  entity_type TEXT NOT NULL,
  sync_id TEXT NOT NULL,
  user_key TEXT NOT NULL,
  deleted_at_ts INTEGER NOT NULL,
  PRIMARY KEY (entity_type, sync_id)
);

CREATE INDEX IF NOT EXISTS idx_sync_tombstones_user
ON sync_tombstones(user_key, entity_type);
