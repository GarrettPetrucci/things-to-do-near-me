CREATE TABLE verified_venues (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_base_url text NOT NULL UNIQUE REFERENCES sources(base_url),
    name text NOT NULL,
    address text NOT NULL,
    city text NOT NULL,
    state text NOT NULL,
    latitude double precision NOT NULL CHECK(latitude BETWEEN -90 AND 90),
    longitude double precision NOT NULL CHECK(longitude BETWEEN -180 AND 180),
    evidence jsonb NOT NULL,
    policy jsonb NOT NULL,
    verified_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE event_venue_resolutions (
    event_id uuid PRIMARY KEY REFERENCES events(id),
    venue_id bigint REFERENCES verified_venues(id),
    state text NOT NULL CHECK(state IN ('located','review','rejected')),
    evidence jsonb NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now()
);
