-- Content-addressed local vectors; no catalog or user-state mutation.
CREATE TABLE semantic_vectors (
 model text NOT NULL,
 model_digest text NOT NULL,
 input_version text NOT NULL,
 kind text NOT NULL CHECK(kind IN ('event','interest')),
 content_hash text NOT NULL,
 input_text text NOT NULL,
 embedding double precision[] NOT NULL CHECK(cardinality(embedding)=1024),
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(model,model_digest,input_version,kind,content_hash)
);
CREATE TABLE semantic_event_bindings (
 experience_key text NOT NULL,
 model text NOT NULL,
 model_digest text NOT NULL,
 input_version text NOT NULL,
 kind text NOT NULL DEFAULT 'event' CHECK(kind='event'),
 content_hash text NOT NULL,
 source_hash text NOT NULL,
 event_ids uuid[] NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(experience_key,model,model_digest,input_version),
 FOREIGN KEY(model,model_digest,input_version,kind,content_hash)
 REFERENCES semantic_vectors(model,model_digest,input_version,kind,content_hash)
);
