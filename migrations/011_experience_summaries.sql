CREATE TABLE experience_summaries (
 experience_key text NOT NULL,
 content_hash text NOT NULL,
 model text NOT NULL,
 prompt_version text NOT NULL,
 status text NOT NULL CHECK(status IN ('accepted','rejected','unavailable','invalid')),
 ai_summary text,
 fallback_summary text NOT NULL,
 selection jsonb,
 reason text,
 generated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(experience_key,content_hash,model,prompt_version)
);
