# Portfolio package

**Repository name** `things-to-do-near-me`

**Description** Local event-discovery MVP with a provenance-aware PostgreSQL pipeline, geospatial filtering, and evaluated local AI extraction and recommendations.

**Topics** `data-engineering`, `applied-ai`, `python`, `postgresql`, `fastapi`, `react`, `leaflet`, `geospatial`, `ollama`, `data-provenance`

## Resume bullets

- Built a local event-discovery MVP with FastAPI, PostgreSQL, React, and Leaflet, supporting radius filtering, grouped event dates, saved experiences, and itinerary planning.
- Designed an incremental ingestion pipeline for JSON-LD, ICS, and publisher HTML, using content-addressed snapshots, stable occurrence identities, and evidence-based validation to support deterministic replay.
- Evaluated local Qwen extraction, grounded summaries, and 1,024-dimensional embeddings. Measured Precision@5 of 0.3333 for semantic retrieval versus 0.2333 for the metadata baseline on 12 hand-labeled profiles, and kept metadata ranking as the default after the hybrid matched the baseline.

## Interview talking points

- Walk through one listing from source observation to canonical event. Explain how stable source identity survives a reschedule, how an unchanged replay is recognized, and when exact facts justify a cross-source match.
- Explain how date and venue conflicts move a record to review and why unknown coordinates keep it out of nearby results. Describe the difference between a Census area point and event-level venue evidence.
- Show the model boundary. The model proposes extraction or summary text, and deterministic checks control which claims reach the catalog. Keying output by input content and model revision makes replay measurable.
- Describe the benchmark tradeoff. Semantic retrieval improved a small offline benchmark, while the hybrid did not. The default ranking decision reflects that evidence and the cost of running local inference.
- Demonstrate the synthetic release. PostgreSQL drives Discover, Details, Map, Saved, and Plans. The public checkout requires no operational catalog, publisher archives, provider keys, or model weights.
