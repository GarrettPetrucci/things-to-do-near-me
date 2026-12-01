CREATE TABLE itineraries (
    id uuid PRIMARY KEY,
    profile_id uuid NOT NULL REFERENCES local_profiles(id),
    name text NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 160),
    start_date date NOT NULL,
    end_date date NOT NULL,
    time_zone text NOT NULL DEFAULT 'America/New_York',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK(end_date>=start_date AND end_date-start_date<=365)
);
CREATE TABLE itinerary_items (
    id uuid PRIMARY KEY,
    itinerary_id uuid NOT NULL REFERENCES itineraries(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK(kind IN ('custom','event')),
    event_id uuid REFERENCES events(id) ON DELETE RESTRICT,
    title text NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 200),
    visit_date date NOT NULL,
    slot text NOT NULL CHECK(slot IN ('morning','afternoon','evening','unscheduled')),
    position integer NOT NULL CHECK(position>=0),
    custom_time time,
    location text,
    notes text NOT NULL DEFAULT '',
    status text NOT NULL CHECK(status IN ('tentative','confirmed')),
    event_snapshot jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK((kind='event' AND event_id IS NOT NULL AND event_snapshot IS NOT NULL AND custom_time IS NULL)
       OR (kind='custom' AND event_id IS NULL AND event_snapshot IS NULL))
);
CREATE INDEX itineraries_profile_idx ON itineraries(profile_id,start_date);
CREATE INDEX itinerary_items_day_idx ON itinerary_items(itinerary_id,visit_date,slot,position,id);
