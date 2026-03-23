ALTER TABLE sessions ADD COLUMN session_code TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_session_code
ON sessions(session_code);
