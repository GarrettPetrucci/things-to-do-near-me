# MVP handoff

This is the release handoff for a completed single-profile Windows-tested MVP. Start with the [README](../README.md) and use a dedicated synthetic database to reproduce the screenshots. The portfolio views came from the app running against that database, with the basemap disabled.

## Maintenance reference

| Area | Entry points |
| --- | --- |
| Local HTTP and user state | `backend/app.py`, `backend/plans.py`, `frontend/src/` |
| Canonical data and schema | `event_db.py`, `migrations/` |
| Incremental refresh and access policy | `refresh_all.py`, `dynamic_discovery.py`, `source_onboarding.py`, `public_fetch.py` |
| Location and image evidence | `venue_resolution.py`, `source_routing.py`, `location_resolution.py`, `event_images.py` |
| Applied AI | `unstructured_events.py`, `experience_summaries.py`, `summary_quality.py`, `backend/semantic.py` |

Applied SQL migrations are checksummed. Keep historical source assertions, event identity, observation hashes, and user state intact during any maintenance. The original workspace database uses PostgreSQL on 55432, while the Vite frontend and API use 5173 and 8010. On that original workspace, `python db_bootstrap.py status` checks its dedicated cluster. The Windows launcher enables the optional local developer preview, so use the direct runner and both Ticketmaster flags set to zero for a provider-free session.

## Repository boundary

The allowlist in `.gitignore` controls publication. The working catalog, user state, source snapshots, raw evidence, logs, local configurations, historical working notes, installed runtimes, dependencies, and models remain in the original workspace. The image policy file records provenance and license references with external URLs. The published screenshots are synthetic and contain original category illustrations.

Some earlier diagnostics depend on private snapshots and the historical database. The public suite uses portable fixtures. The legacy venue policy tests now run on synthetic HTML and matching sidecars. Earlier historical body/sidecar drift can still affect private replay of those snapshots. The runtime checks retain their strict hash validation.

The recommended repository name is `things-to-do-near-me`. The release is prepared locally for owner review. MIT is the proposed license for original code, subject to owner approval. Third-party dependencies and externally referenced photos retain their own terms.
