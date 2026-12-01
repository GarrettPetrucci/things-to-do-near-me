CREATE TABLE sources (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    publisher text NOT NULL,
    base_url text NOT NULL UNIQUE,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE ingestion_runs (
    id uuid PRIMARY KEY,
    source_id bigint REFERENCES sources(id),
    input_label text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status text NOT NULL CHECK (status IN ('running','success','failed')),
    records_processed integer NOT NULL DEFAULT 0,
    new_events integer NOT NULL DEFAULT 0,
    updated_events integer NOT NULL DEFAULT 0,
    unchanged_events integer NOT NULL DEFAULT 0,
    duplicate_records integer NOT NULL DEFAULT 0,
    rejected_records integer NOT NULL DEFAULT 0,
    errors jsonb NOT NULL DEFAULT '[]'::jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE events (
    id uuid PRIMARY KEY,
    match_key text UNIQUE,
    title text NOT NULL CHECK (length(trim(title))>0),
    description text,
    category text,
    experience_type text NOT NULL CHECK (experience_type IN ('scheduled','limited_time','ongoing')),
    start_date date,
    end_date date,
    starts_at timestamptz,
    ends_at timestamptz,
    all_day boolean NOT NULL DEFAULT false,
    time_zone text NOT NULL,
    venue text,
    address text,
    city text,
    state text,
    latitude double precision CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision CHECK (longitude BETWEEN -180 AND 180),
    coordinates_evidence jsonb,
    status text NOT NULL CHECK (status IN ('listed','scheduled','tentative','sold_out','canceled')),
    requires_review boolean NOT NULL DEFAULT false,
    review_reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
    first_discovered_at timestamptz NOT NULL,
    last_updated_at timestamptz NOT NULL DEFAULT now(),
    last_verified_at timestamptz,
    facts_hash text NOT NULL,
    CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CHECK (latitude IS NULL OR coordinates_evidence IS NOT NULL),
    CHECK (ends_at IS NULL OR starts_at IS NULL OR ends_at>=starts_at),
    CHECK (end_date IS NULL OR start_date IS NULL OR end_date>=start_date),
    CHECK (experience_type <> 'limited_time' OR (start_date IS NOT NULL AND end_date IS NOT NULL)),
    CHECK (experience_type <> 'scheduled' OR start_date IS NOT NULL)
);

CREATE TABLE event_sources (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL REFERENCES events(id),
    source_id bigint NOT NULL REFERENCES sources(id),
    external_id text NOT NULL,
    occurrence_key text NOT NULL DEFAULT '',
    original_url text NOT NULL,
    collection_method text NOT NULL CHECK (collection_method IN ('automated_connector','research_assisted','manual')),
    independently_refreshable boolean NOT NULL DEFAULT false,
    discovered_at timestamptz NOT NULL,
    last_checked_at timestamptz,
    latest_observed_at timestamptz NOT NULL,
    latest_payload_hash text NOT NULL,
    UNIQUE(source_id,external_id,occurrence_key)
);

CREATE TABLE source_observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_source_id bigint NOT NULL REFERENCES event_sources(id),
    run_id uuid NOT NULL REFERENCES ingestion_runs(id),
    observed_at timestamptz NOT NULL,
    payload_hash text NOT NULL,
    record jsonb NOT NULL,
    evidence jsonb NOT NULL,
    UNIQUE(event_source_id,payload_hash)
);
CREATE INDEX events_start_idx ON events(starts_at);
CREATE INDEX events_category_idx ON events(category);
CREATE INDEX observations_run_idx ON source_observations(run_id);

-- Haversine in miles; strict NULL propagation keeps unknown coordinates unknown.
CREATE FUNCTION distance_miles(lat1 double precision, lon1 double precision,
                               lat2 double precision, lon2 double precision)
RETURNS double precision LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
 SELECT 3958.7613 * 2 * asin(sqrt(least(1.0,
    power(sin(radians(lat2-lat1)/2),2) + cos(radians(lat1))*cos(radians(lat2))*power(sin(radians(lon2-lon1)/2),2))))
$$;

-- No clock-dependent status writes: history stays in events; eligibility is evaluated at query time.
CREATE FUNCTION eligible_event(e events, at_time timestamptz, ongoing_fresh_days integer)
RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT NOT e.requires_review AND e.status <> 'canceled' AND CASE e.experience_type
 WHEN 'scheduled' THEN CASE WHEN e.all_day THEN
      coalesce(e.end_date,e.start_date+1) > (at_time AT TIME ZONE e.time_zone)::date
      ELSE coalesce(e.ends_at > at_time, e.starts_at >= at_time, false) END
 WHEN 'limited_time' THEN (at_time AT TIME ZONE e.time_zone)::date <= e.end_date
 WHEN 'ongoing' THEN e.last_verified_at >= at_time - make_interval(days=>ongoing_fresh_days)
      AND (e.end_date IS NULL OR (at_time AT TIME ZONE e.time_zone)::date <= e.end_date)
 ELSE false END
$$;
