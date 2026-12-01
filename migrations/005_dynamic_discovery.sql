CREATE TABLE discovered_places (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider text NOT NULL,
    external_id text NOT NULL,
    name text NOT NULL,
    latitude double precision NOT NULL,
    longitude double precision NOT NULL,
    coordinate_precision text NOT NULL,
    official_website text,
    tags jsonb NOT NULL,
    provenance jsonb NOT NULL,
    discovered_at timestamptz NOT NULL,
    last_checked_at timestamptz NOT NULL,
    UNIQUE(provider,external_id)
);
CREATE TABLE discovery_candidates (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canonical_url text NOT NULL UNIQUE,
    source_id bigint REFERENCES sources(id),
    place_id bigint REFERENCES discovered_places(id),
    name text,
    source_category text NOT NULL,
    discovery_method text NOT NULL,
    discovered_from jsonb NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','active','disabled','failed')),
    permission_status text NOT NULL DEFAULT 'unchecked',
    discovered_at timestamptz NOT NULL DEFAULT now(),
    last_attempted_at timestamptz,
    last_successful_at timestamptz,
    last_event_at timestamptz,
    diagnostics jsonb NOT NULL DEFAULT '{}'::jsonb
);
