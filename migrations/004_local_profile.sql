CREATE TABLE local_profiles (
    id uuid PRIMARY KEY,
    display_name text NOT NULL,
    preferences jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO local_profiles(id,display_name,preferences) VALUES
('00000000-0000-0000-0000-000000000001','Local explorer',
'{"location":"Mendham, New Jersey","latitude":40.76729,"longitude":-74.597766,"radius":20,"interests":[]}'::jsonb);

CREATE TABLE profile_event_state (
    profile_id uuid NOT NULL REFERENCES local_profiles(id),
    group_key text NOT NULL,
    saved_event_id uuid REFERENCES events(id),
    hidden boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(profile_id,group_key)
);
CREATE TABLE profile_interactions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    profile_id uuid NOT NULL REFERENCES local_profiles(id),
    group_key text NOT NULL,
    event_id uuid REFERENCES events(id),
    action text NOT NULL CHECK(action IN ('save','unsave','hide','restore')),
    reverses_id bigint UNIQUE REFERENCES profile_interactions(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX profile_interactions_group_idx ON profile_interactions(profile_id,group_key,id DESC);
