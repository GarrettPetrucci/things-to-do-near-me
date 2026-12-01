CREATE TABLE source_onboarding_previews (
 id uuid PRIMARY KEY,
 mode text NOT NULL CHECK(mode IN ('source','event')),
 source_url text NOT NULL,
 payload jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL DEFAULT now()+interval '1 hour',
 approved_at timestamptz,
 result jsonb
);
