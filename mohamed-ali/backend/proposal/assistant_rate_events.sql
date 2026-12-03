-- Same table as rate_limit.DDL (tested on real Postgres). Needed before POST /assistant/ask can run.
CREATE TABLE assistant_rate_events (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    student_id   UUID NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_assistant_rate_events_student_time ON assistant_rate_events (student_id, requested_at);
