CREATE TABLE event_location_observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL REFERENCES events(id),
    checked_at timestamptz NOT NULL,
    latitude double precision NOT NULL CHECK(latitude BETWEEN -90 AND 90),
    longitude double precision NOT NULL CHECK(longitude BETWEEN -180 AND 180),
    evidence jsonb NOT NULL,
    evidence_hash text NOT NULL,
    UNIQUE(event_id,evidence_hash)
);
