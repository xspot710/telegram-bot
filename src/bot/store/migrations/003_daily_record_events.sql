CREATE TABLE IF NOT EXISTS daily_record_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  telegram_user_id INTEGER NOT NULL,
  record_key TEXT NOT NULL,
  record_value TEXT NOT NULL,
  record_ts INTEGER NOT NULL,
  created_at_ts INTEGER NOT NULL,
  FOREIGN KEY (telegram_user_id) REFERENCES users(telegram_user_id)
);

CREATE INDEX IF NOT EXISTS idx_daily_record_events_user_ts
ON daily_record_events(telegram_user_id, record_ts);

INSERT INTO daily_record_events (
  telegram_user_id,
  record_key,
  record_value,
  record_ts,
  created_at_ts
)
SELECT
  telegram_user_id,
  record_key,
  record_value,
  created_at_ts,
  created_at_ts
FROM daily_records
WHERE NOT EXISTS (
  SELECT 1
  FROM daily_record_events e
  WHERE e.telegram_user_id = daily_records.telegram_user_id
    AND e.record_key = daily_records.record_key
    AND e.record_value = daily_records.record_value
    AND e.created_at_ts = daily_records.created_at_ts
);
