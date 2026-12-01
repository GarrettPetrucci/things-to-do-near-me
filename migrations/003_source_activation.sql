ALTER TABLE sources ADD COLUMN enabled boolean NOT NULL DEFAULT true;
ALTER TABLE sources ADD COLUMN source_category text;
ALTER TABLE sources ADD COLUMN collection_method text;
ALTER TABLE sources ADD COLUMN last_attempted_refresh timestamptz;
ALTER TABLE sources ADD COLUMN last_successful_refresh timestamptz;
ALTER TABLE sources ADD COLUMN access_limitations text;
ALTER TABLE sources ADD COLUMN collection_statistics jsonb NOT NULL DEFAULT '{}'::jsonb;
UPDATE sources SET enabled=false,access_limitations='Retired from active discovery and default feed by user'
WHERE base_url IN ('https://nycgovparks.org','https://my.princeton.edu');
