# Things to Do Near Me

**A full-stack, data engineering and applied AI project for discovering events and planning local experiences.**

Finding something to do nearby often means checking several calendars, then working out whether the date, venue, and distance are reliable. This app brings eligible experiences into one searchable list and map. You can compare dates, save a specific performance, hide results, and organize an itinerary.

The MVP runs on one computer with one profile. The release demo uses original fictional listings, coordinates, saved cards, and plans.

![Discover showing category illustrations and synthetic Willow Glen experiences](docs/screenshots/discover.png)

<p>
  <img src="docs/screenshots/details.png" width="67%" alt="Event details for the fictional Juniper Jazz Sessions">
  <img src="docs/screenshots/mobile.png" width="24%" alt="Discover in a single-column mobile layout">
</p>

| Explore the interface | |
| --- | --- |
| [Event details](docs/screenshots/details.png) | [Interactive map](docs/screenshots/map.png) |
| [Saved experiences](docs/screenshots/saved.png) | [Plans](docs/screenshots/plans.png) |
| [Mobile Discover](docs/screenshots/mobile.png) | [Portfolio notes](docs/PORTFOLIO.md) |

## Engineering at a glance

- **Data engineering:** source-specific parsing, incremental PostgreSQL upserts, schema migrations, deduplication and explicit source/location provenance.
- **Applied AI:** optional local Qwen extraction and summarization, grounded validation, and a documented embedding recommendation benchmark.
- **Product:** FastAPI, React, Vite and Leaflet for list/map discovery, saved experiences and itineraries.
- **Verification:** offline replays, synthetic demo data and repeatable tests; the recommendation experiments are not presented as deployed performance.

## Architecture

```mermaid
flowchart LR
    A["Permitted publisher calendars"] --> B["Bounded fetch and snapshot cache"]
    B --> C["Structured parsers and scoped page readers"]
    B -. "Optional prose extraction" .-> D["Local Ollama"]
    D --> E["Evidence validation and review"]
    C --> E
    E --> F["Incremental canonical upsert"]
    F --> G[("PostgreSQL")]
    H["Synthetic demo seed"] --> G
    G --> I["FastAPI on loopback"]
    I --> J["React · Vite · Leaflet"]
    J --> K["Discover · Map · Saved · Plans"]
    G -. "Explicit local batches" .-> L["Summaries and embedding benchmarks"]
    L -. "Validated output and cached vectors" .-> G
```

| Layer | Technology |
| --- | --- |
| UI | React 19, Vite 8, Leaflet, responsive CSS |
| API | Python 3.11, FastAPI, Uvicorn, Pydantic |
| Data | PostgreSQL 17, psycopg, SQL constraints and checksummed migrations |
| Acquisition and geography | JSON-LD, ICS, scoped HTML, local Census Gazetteer index, optional local OSM extract via pyosmium |
| Applied AI | Optional Ollama, Qwen2.5 extraction and summarization, Qwen3 embeddings |
| Verification | unittest, Node test runner, jsdom, Chrome, Vite build |

## Data engineering

- **Acquisition and refresh.** Source checks include access policy, request budgets, pacing, and bounded reads. Responses are cached with retrieval time and content hash for offline replay. The refresh coordinator chooses enableable connectors with observed coverage inside the search area, serializes runs, and records per-source outcomes. Source omission is insufficient evidence to cancel or delete an event.
- **Validation and deduplication.** Timezone-aware dates, explicit uncertainty, and coordinate provenance determine eligibility. Stable source identity uses publisher, external ID, and occurrence key. Cross-source matching requires exact normalized title, start time, venue, and address. The UI groups qualifying occurrences conservatively and keeps the chosen performance ID in Saved.
- **PostgreSQL.** Thirteen migrations cover canonical events, source identities and observations, ingestion runs, location evidence, image permissions, user state, itineraries, discovery jobs, summaries, embeddings, and onboarding. Unchanged records replay without material updates. User state references canonical records while plan snapshots preserve the selected facts.
- **Geospatial filtering.** A confirmed origin and Haversine distance define a hard straight-line radius. Missing coordinates keep a record out of nearby results. The Leaflet map groups exact coordinate pairs and can apply a smaller temporary area within the global radius. Census results are representative points.

## Applied AI

Structured parsing handles machine-readable sources first. An optional local Qwen2.5 pass proposes fields for prose calendars. Deterministic checks require source-supported quotes, dates, and venue evidence before acceptance. A separate batch workflow validates attendee-facing summaries and preserves source-based text when a proposal fails. Inference does not run to render the event feed.

The frozen recommendation experiment compared explicit metadata matching with 1,024-dimensional Qwen3 embeddings and a hybrid score. Vectors and bindings are keyed by content hash and model revision in PostgreSQL. On 12 example profiles over 40 experiences, macro Precision@5 was **0.2333 metadata**, **0.3333 semantic**, and **0.2333 hybrid**. These are small, hand-labeled benchmark results. The shipped Discover list uses metadata ranking, and hybrid ranking is off.

## Run the synthetic demo

Use Python 3.11, Node 22 LTS with npm, and a local PostgreSQL 17 installation. Create an empty database named `things_to_do_demo` with a local role that owns it. For example, use `createdb -h 127.0.0.1 -U YOUR_LOCAL_ROLE things_to_do_demo` against your development server. Only your own local database connection settings are needed.

From a fresh checkout in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-db.txt -r requirements-web.txt
Copy-Item config/refresh.example.json config/refresh.json
Copy-Item config/event-hubs.example.json config/event-hubs.json
Copy-Item config/geographic-datasets.example.json config/geographic-datasets.json
$env:DATABASE_URL = 'postgresql://YOUR_LOCAL_ROLE:YOUR_LOCAL_PASSWORD@127.0.0.1:5432/things_to_do_demo'
$env:TTDN_DISCOVERY_MODE = 'offline'
$env:TTDN_TICKETMASTER_ENABLED = '0'
$env:TTDN_TICKETMASTER_DEV_PREVIEW = '0'
.\.venv\Scripts\python.exe demo_seed.py
.\.venv\Scripts\python.exe run_web.py backend
```

Use the PostgreSQL port and URL-encoded credentials for your installation. For repeat startup, use the same environment values or copy [the example](.env.example) to the ignored `.env.local` and set your own connection URL. The seeder requires an explicit environment URL, an empty dedicated database, and a loopback connection. It creates dates relative to the day you run it and seeds 18 fictional events, three saved cards, and a sample plan.

In a second terminal:

```powershell
Set-Location frontend
npm ci
$env:VITE_MAP_TILES_ENABLED = 'false'
npm run dev
```

Open **http://127.0.0.1:5173/**. Vite proxies requests to the FastAPI process on **8010**. Try **Discover → Map**, open a marker, then view **Saved** and **Plans**. Demo markers work with the basemap disabled. Optional geography datasets, model weights, provider credentials, and publisher archives are unnecessary for this demo.

## Verification

The release audit ran **169 Python tests**, including the repaired venue-cache cases, **7 frontend test entries**, and the Vite production build. Some historical integration checks use private fixtures and stay in the development workspace. The release checkout has **115 portable Python tests**:

```powershell
New-Item -ItemType Directory -Path data -Force | Out-Null
.\.venv\Scripts\python.exe -m unittest discover -p 'test_*.py'
Set-Location frontend
node --test unified-feed.test.mjs phase3q-session-test.mjs phase4a-ui.mjs
npm run build
```

An isolated browser exercised Discover, Details, marker selection, Saved, Plans, and the single-column mobile layout against the seeded PostgreSQL API.

## MVP boundaries

- Loopback-only, single-profile app. It has no public hosting, account system, or booking flow.
- Coverage depends on permitted, reliable sources. Independent geographic discovery was exercised locally using NJ data. Other regions may have little or no inventory.
- Live Ticketmaster public access is disabled. Its bounded local developer preview was tested with fixtures for the release.
- Event-specific artwork requires explicit permission. The demo uses only original category illustrations and a tile-free map.
- The catalog is grouped in memory for local scale. The embedding results describe a small benchmark.

See the [handoff](docs/HANDOFF.md) for the repository boundary and local runtime details.

## License and attribution

Original project code is available under the [MIT License](LICENSE). Third-party dependencies, model weights, map data and tiles, and externally referenced photos retain their respective licenses and attribution requirements. The [image policy configuration](config/image-permissions.json) records creator, source, license, and change information for approved photo references. The portfolio screenshots use fictional records, original category illustrations, and a tile-free map.
