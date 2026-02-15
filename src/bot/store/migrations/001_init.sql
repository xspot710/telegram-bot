PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  telegram_user_id INTEGER NOT NULL UNIQUE,
  timezone TEXT NOT NULL,
  created_at_ts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  telegram_user_id INTEGER NOT NULL,
  activity_type_id TEXT NOT NULL,
  status TEXT NOT NULL,
  start_ts INTEGER NOT NULL,
  end_ts INTEGER,
  note TEXT,
  created_at_ts INTEGER NOT NULL,
  updated_at_ts INTEGER NOT NULL,
  FOREIGN KEY (telegram_user_id) REFERENCES users(telegram_user_id)
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_start ON sessions(telegram_user_id, start_ts);

CREATE TABLE IF NOT EXISTS session_segments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  segment_type TEXT NOT NULL,
  start_ts INTEGER NOT NULL,
  end_ts INTEGER,
  note TEXT,
  FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_segments_session_start ON session_segments(session_id, start_ts);

CREATE TABLE IF NOT EXISTS session_tags (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  tag_key TEXT NOT NULL,
  tag_value TEXT NOT NULL,
  FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tags_session_key ON session_tags(session_id, tag_key);

CREATE TABLE IF NOT EXISTS daily_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  telegram_user_id INTEGER NOT NULL,
  record_key TEXT NOT NULL,
  record_value TEXT NOT NULL,
  record_date TEXT NOT NULL,
  created_at_ts INTEGER NOT NULL,
  FOREIGN KEY (telegram_user_id) REFERENCES users(telegram_user_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_daily_records_user_key_date
ON daily_records(telegram_user_id, record_key, record_date);

CREATE TABLE IF NOT EXISTS user_state (
  telegram_user_id INTEGER PRIMARY KEY,
  active_session_id INTEGER,
  last_interaction_ts INTEGER NOT NULL,
  last_prompt_ts INTEGER,
  FOREIGN KEY (active_session_id) REFERENCES sessions(id)
);