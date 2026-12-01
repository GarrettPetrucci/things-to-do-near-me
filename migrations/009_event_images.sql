CREATE TABLE event_images (
    id text PRIMARY KEY,
    publisher text NOT NULL,
    event_url text NOT NULL,
    image_url text,
    alt_text text NOT NULL,
    attribution text,
    source_page_url text NOT NULL,
    verification_status text NOT NULL CHECK(verification_status IN ('missing','permission_pending','validation_pending','rejected','verified')),
    reason text NOT NULL,
    permission jsonb NOT NULL,
    provenance jsonb NOT NULL,
    content_type text,
    display_mode text NOT NULL DEFAULT 'contain' CHECK(display_mode IN ('contain','cover')),
    observed_at timestamptz NOT NULL,
    last_checked_at timestamptz NOT NULL DEFAULT now(),
    metadata_hash text NOT NULL,
    UNIQUE(publisher,event_url)
);
ALTER TABLE events ADD COLUMN image_id text REFERENCES event_images(id);
