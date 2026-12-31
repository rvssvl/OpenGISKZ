# AGENTS.md — OpenGISKZ Repository Guide for AI Agents & Contributors

This file is the single source of truth for AI coding agents (Claude Code, Codex, Antigravity, Cursor, Copilot, etc.) and human contributors working on **OpenGISKZ**.

## Mission

OpenGISKZ is a **free, open-source, open-data 3D & last-mile logistics map** for Kazakhstan (Astana Left Bank pilot) built on **OpenStreetMap + Overture Maps**. The goal is accurate door-to-door logistics (entrances, flat ranges, barriers, drop-off points, courtyard driveways/footways, 1st-floor signage) + lightweight parametric 3D facades — with zero corporate lock-in.

## Repository Map

- `backend/app/main.py` — FastAPI API (`/api/buildings`, `/api/layers/*`, `/api/search`, `/api/route`, `/api/last-mile`, `/api/capture`, `/api/moderation/*`, `/api/export/geojson`, `/api/export/osm-change`, `/api/changelog`).
- `backend/app/schemas.py` — Pydantic v2 contracts (`BuildingPassport`, `LastMilePoint`, `ValidationReport`, `CaptureJobStatus`, `PassportVersion`, `PendingSubmission`).
- `backend/app/storage.py` — SQLite persistence (`passports`, `passport_history`, `last_mile_points`, `pending_submissions`, `changelog`, `frame_hashes`) + OSM GeoJSON merging + Kazakh/Russian normalized search + GeoJSON / OsmChange 0.6 (`.osc`) exporters.
- `backend/app/routing.py` — Door-to-door last-mile router (OSRM car leg to drop-off point + local OSM courtyard walkway Dijkstra tail to exact entrance door).
- `backend/app/media.py` — `ffmpeg` sharp-frame extraction (35s / 25s timeout cap), OpenCV face/plate privacy blur, Pillow 1080×1350 "Было → Стало" PNG card generator.
- `backend/app/vlm.py` — Pluggable VLM adapter (`gemini`, `openai`, `openrouter`, plus deterministic `local_color_fallback`).
- `backend/app/validator.py` — Open versioned anti-fake validator (`opengiskz-validator/v1.1`): EXIF GPS/date check, 64-bit H+V `dHash` duplicate guard, geo-distance check, prompt-injection & third-party watermark filter, contributor trust levels, OSM context check.
- `backend/app/queue_worker.py` — Durable SQLite FIFO capture queue worker (limits concurrent `ffmpeg` + VLM jobs, supports both `building` and freeform `last_mile` road/driveway/barrier/entrance captures).
- `backend/app/security.py` — Per-IP rate limiter, daily VLM budget cap, optional `X-Admin-Token` check.
- `bot/bot.py` — Open-source Telegram community intake & peer-moderation bot (location + photo/video + text note -> queue -> Before/After card or Approve/Reject moderation buttons; zero hardcoded tokens).
- `backend/tests/test_api.py` — End-to-end pytest suite.
- `frontend/src/main.ts` — MapLibre GL JS 3D map (OpenFreeMap Dark keyless vector basemap), last-mile layers, courier search, 2-tap pin tool, door-to-door route HUD, Open Data modal.
- `frontend/src/procedural3d.ts` — Dynamic canvas procedural facade textures for digitized buildings.
- `frontend/src/capture.ts` — Mobile 15-second capture drawer (GPS + compass + tap-to-pick + job polling + card viewer).
- `scripts/fetch_astana_osm.py` — Reproducible Overpass fetcher for OSM buildings, ways, entrances, barriers, POIs.
- `data/astana_left_bank_*.geojson` — Cached OSM GeoJSON baseline for the showcase bbox.

## Verification Commands (Run Before Opening Any PR)

```bash
# 1. Backend tests (requires ffmpeg installed and backend/.venv ready)
cd backend && PYTHONPATH=. .venv/bin/pytest -v

# 2. Frontend type-check & production build
cd frontend && npm run build

# 3. Validate Docker Compose schema (if docker is installed)
docker compose config -q
```

## Non-Negotiable Invariants (Do Not Break)

1. **100% Open Data Purity:** Never add scrapers, tiles, panos, or datasets from proprietary maps (2GIS, Yandex Maps, Google Maps/Street View). Use only OpenStreetMap, Overture Maps, KartaView/Mapillary (with proper license), or original community captures.
2. **Privacy First:** Never collect, store, or display intercom/door codes (`домофон`), personal phone numbers, or unblurred street photos. Keep privacy blur enabled on saved frames.
3. **Open Export Compatibility:** Any schema change to passports or last-mile points MUST remain backward-compatible with `GET /api/export/geojson` and valid OsmChange 0.6 XML in `GET /api/export/osm-change` (`.osc`).
4. **Open Anti-Fake Validator:** Validation rules belong in `backend/app/validator.py` with explicit `VALIDATOR_VERSION` and transparent `reasons`. Never silently overwrite a verified building with unverified/conflicting data.
5. **No Secrets or Runtime Artifacts in Git:** Never commit `.env`, `backend/.env`, `data/opengiskz.db`, `data/uploads/`, `data/cards/`, or personal emails/credentials.
6. **Tests Required:** Every new backend endpoint, validator rule, routing rule, or export tag must include an automated test in `backend/tests/test_api.py`.

## Pull Request Expectations

- Keep PRs small, focused on one issue or feature.
- Update `README.md` or `docs/` if you add env vars, endpoints, or CLI scripts.
- Include exact test output (`pytest` and `npm run build`) in the PR description.
