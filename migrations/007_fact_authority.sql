-- Stable resolution of equally fresh observations; all losing observations remain in history.
CREATE TABLE event_fact_authority (
    event_id uuid PRIMARY KEY REFERENCES events(id),
    observed_at timestamptz NOT NULL,
    rank_key text NOT NULL
);
