CREATE TABLE profile_experience_seen (
    profile_id uuid NOT NULL REFERENCES local_profiles(id),
    group_key text NOT NULL CHECK(group_key ~ '^[0-9a-f]{32}$'),
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(profile_id,group_key)
);
CREATE TABLE feed_discovery_jobs (
    id uuid PRIMARY KEY,
    profile_id uuid NOT NULL REFERENCES local_profiles(id),
    trigger text NOT NULL CHECK(trigger IN ('manual','automatic')),
    status text NOT NULL CHECK(status IN ('queued','running','completed','failed','canceled')),
    context jsonb NOT NULL,
    progress text NOT NULL DEFAULT 'Queued',
    result jsonb NOT NULL DEFAULT '{}'::jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    deadline_at timestamptz NOT NULL,
    finished_at timestamptz
);
CREATE UNIQUE INDEX one_active_feed_discovery ON feed_discovery_jobs((true)) WHERE status IN ('queued','running');
CREATE INDEX feed_discovery_profile_created ON feed_discovery_jobs(profile_id,created_at DESC);
