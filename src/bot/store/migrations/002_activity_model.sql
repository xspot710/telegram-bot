ALTER TABLE sessions ADD COLUMN parent_session_id INTEGER;

CREATE INDEX IF NOT EXISTS idx_sessions_parent_session_id
ON sessions(parent_session_id);

CREATE TABLE IF NOT EXISTS session_attributes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL,
  attr_key TEXT NOT NULL,
  attr_value TEXT NOT NULL,
  FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_session_attributes_session_key
ON session_attributes(session_id, attr_key);
