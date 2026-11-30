# TICT Knowledge Database – Web Scraping & Review System

A locally run proof-of-concept system for collecting web content into a structured **TICT Knowledge Database**. The application scrapes public pages, extracts schema-ready records, stages changes for human review, and only writes approved data to the knowledge base with version history.

**Stack:** Python 3.11+, FastAPI, PyMongo (MongoDB), Pydantic, Requests, BeautifulSoup4, and a vanilla HTML/CSS/JavaScript frontend served by FastAPI.

---

## Table of contents

- [Overview](#overview)
- [Key features](#key-features)
- [Project structure](#project-structure)
- [End-to-end process](#end-to-end-process)
  - [1. Configuration and startup](#1-configuration-and-startup)
  - [2. Source submission and source review](#2-source-submission-and-source-review)
  - [3. Scraping a source](#3-scraping-a-source)
  - [4. Fetching and safety controls](#4-fetching-and-safety-controls)
  - [5. Extraction and record mapping](#5-extraction-and-record-mapping)
  - [6. Comparison and change proposals](#6-comparison-and-change-proposals)
  - [7. Proposal review and approval](#7-proposal-review-and-approval)
  - [8. Knowledge storage, versioning, and browsing](#8-knowledge-storage-versioning-and-browsing)
- [Data model (MongoDB collections)](#data-model-mongodb-collections)
- [API overview](#api-overview)
- [User interface guide](#user-interface-guide)
- [Setup and running locally](#setup-and-running-locally)
- [Testing](#testing)
- [Troubleshooting and notes](#troubleshooting-and-notes)

---

## Overview

The system is designed around a **review-first workflow**: scraped content never becomes approved knowledge automatically. Instead:

1. A user submits a source (name + URL).
2. The source request is reviewed and approved/rejected.
3. An approved, enabled source can be scraped.
4. Each scrape extracts content, compares it with existing records, and creates **content change proposals** (`new`, `updated`, `duplicate`, `conflict`).
5. A reviewer approves, rejects, or defers proposals. Only approvable changes (`new`, `updated`) are applied to the knowledge collections, and snapshots are stored in version history.

The extractor is **universal**: it works without manual CSS selectors by detecting the likely TICT record type, deriving identifiers from the URL/context, and extracting readable page content (with fallbacks for WAF/blocked pages).

---

## Key features

- **Simple source onboarding:** submit a source with just a name and public URL.
- **Source governance:** source requests are staged in `source_proposals` and must be approved before appearing in `sources`.
- **Safe scraping:** blocks local/private destinations, respects `robots.txt`, enforces a per-source cooldown (30 seconds), and reports errors explicitly.
- **Resilient fetching:** browser-like headers, redirect handling, WAF/challenge detection, and CloakBrowser stealth Chromium fallback for blocked/thin/challenged responses or known difficult domains (replaces Jina Reader).
- **Universal extraction:** automatic target-collection detection and field extraction (title/name, description/summary/body, identifiers/slugs/order) for whole documents; computes complete readable full-page text (`_full_text`).
- **Schema-driven records:** TICT domain records validated against strict Pydantic models (`categories`, `branches`, `courses`, `coursesSections`).
- **Change detection:** compares scraped records with existing data to classify proposals as `new`, `updated`, `duplicate`, or `conflict`.
- **Human review workflow:** pending-only Review Center with per-item and bulk actions, compare-with-existing details, and reasoned failure feedback.
- **Security review:** source URLs are analyzed with the community-maintained VirusTotal `vt-py` client; approvals require a completed scan with zero malicious/suspicious detections. Configure `VIRUSTOTAL_API_KEY`. VirusTotal receives the public source URL, and scan outages/quota failures are fail-closed as unavailable.
- **Version history:** snapshots saved on approval (including pre-update state for updates) and viewable per knowledge record.
- **Knowledge browsing UI:** search/filter by text, collection, category, and branch; paginated (load more) listings; category and collection color badges for clear visual grouping.
- **Versioned API:** canonical `/api/v1/*` endpoints with legacy `/api/*` compatibility, OpenAPI/Swagger docs at `/docs`.
- **Automated tests:** pytest suite using an in-memory database test double (no running MongoDB or external network required for tests).

---

## Project structure

```
.
├─ .env                       # Local environment configuration (gitignored)
├─ .gitignore
├─ pyproject.toml             # Modern Python packaging + tooling config
├─ Makefile                   # Common dev tasks (install, test, lint, run)
├─ README.md
├─ sample_data/
│  └─ sample_article.html       # Sample HTML used by tests
├─ qa/                         # Playwright QA scripts
│  ├─ qa_dashboard_vt.mjs
│  ├─ qa_knowledge_editor.mjs
│  └─ qa_source_security_review.mjs
├─ tests/
│  ├─ __init__.py
│  ├─ conftest.py
│  ├─ test_approval.py
│  ├─ test_extraction_and_comparison.py
│  ├─ test_knowledge_filters.py
│  ├─ test_sources_and_scraping.py
│  └─ test_virustotal_api.py
└─ backend/
   ├─ __init__.py
   ├─ requirements.txt          # Python dependencies (also in pyproject.toml)
   ├─ cache.py                  # Thread-safe TTL response cache with prefix invalidation
   ├─ main.py                   # FastAPI app, API routes, orchestration, UI serving
   ├─ database.py               # MongoDB connection/init, env loading, in-memory test double
   ├─ scraper.py                # URL safety checks, robots.txt, fetching + fallbacks
   ├─ extractor.py              # HTML/text extraction, collection detection, schema validation
   ├─ comparator.py             # Compare scraped vs existing -> new/updated/duplicate/conflict
   ├─ approval.py               # Sanitize/apply proposals, snapshots, bulk approval logic
   ├─ security_scan.py          # VirusTotal-backed source URL security scans
   └─ static/
      ├─ index.html             # Frontend UI shell
      ├─ app.js                 # Frontend state, API client, rendering and interactions
      ├─ style.css              # Frontend styling
      └─ branding/              # Logo assets served by the UI
```

### Module responsibilities

| Module | Responsibility |
|---|---|
| `backend/main.py` | Defines the FastAPI app (lifespan/init), request models, serialization/helpers, and all route handlers for health, dashboard, sources, source proposals, scraping/runs, content proposals, and knowledge. Mounts `/static` and serves the UI at `/`. |
| `backend/cache.py` | Thread-safe, TTL-based response cache with prefix-aware invalidation. Used by read endpoints to avoid redundant database calls. |
| `backend/database.py` | Loads `.env`, manages the cached MongoDB client/database, initializes collections/schema adjustments/indexes, and provides `MemoryDatabase`/`MemoryCollection` for tests. |
| `backend/scraper.py` | Validates destinations (public only), checks `robots.txt`, fetches pages with browser-like headers, detects WAF/challenges and blocked statuses, applies CloakBrowser stealth Chromium fallback when needed, and returns extracted payloads (including `_raw_html`). |
| `backend/security_scan.py` | Submits source URLs through the VirusTotal `vt-py` SDK and produces explainable accept/flag/unavailable results. |
| `backend/extractor.py` | Normalizes text/slugs, detects target collection and URL-derived context, extracts title/description/body and heading-based sections, produces full readable text, validates records against strict TICT schemas, and computes content hashes. |
| `backend/comparator.py` | Compares a candidate payload against existing records by natural key and similarity to determine `new`, `updated`, `duplicate`, or `conflict`. |
| `backend/approval.py` | Strips internal fields, enforces schema-allowed keys, auto-provisions missing categories/branches/courses where needed, applies approved new/updated proposals, saves version snapshots, and implements bulk approval operations. |
| `backend/static/app.js` | Renders all pages, handles navigation, search/filter/pagination (load more), dialogs (info/full text/version history), and API-driven actions (submit, scrape, edit/toggle/delete, approve/reject/defer). |

---

## End-to-end process

### 1. Configuration and startup

- On import/startup, `database.py` loads environment variables from the project-root `.env` file (without overriding existing environment variables).
- **Configuration:**
  - `MONGODB_URI` (default: `mongodb://localhost:27017`)
  - `MONGODB_DATABASE` (default: `tict_poc`)
  - Newly created API keys are 256-bit random, prefix-free tokens. MongoDB stores a one-way SHA-256 hash for verification and a Fernet-encrypted copy for the dashboard's explicit reveal action. Set `API_KEY_ENCRYPTION_KEY` to a securely backed-up Fernet key; do not lose or expose it, because losing it makes stored keys unreable. Existing `tict_live_` keys remain valid for migration. Send requests with `Authorization: Bearer <api-key>` and use the dashboard or `backend.api_keys` CLI to manage keys.
  - `SCRAPE_INTERVAL_SECONDS` (default: `604800`, or 7 days) controls the repeat interval per source.
  - `SCRAPE_SPREAD_SECONDS` (default: `900`, or 15 minutes) controls how far apart a batch of due sources is started. Scheduled scraping is sequential (one source at a time) to avoid overloading the system; set this to `0` to disable the spread delay.
- `main.py` creates the FastAPI app with a lifespan hook that calls `initialize_database()`:
  - Connects to MongoDB and pings the server (raises a clear `ConnectionError` if unavailable).
  - Relaxes/aligns the `sources` collection validator (to allow `target_collection` to be absent/null for auto-detected sources) when possible.
  - Ensures collections exist and creates required indexes (including unique indexes on natural keys: `category_id`, `branch_id`, `course_id`, `section_id`).
- The app mounts static assets at `/static`, serves the UI at `/`, and exposes versioned routes under `/api/v1` (and legacy `/api`). API endpoints require a key from MongoDB `apiKeys` in `Authorization: Bearer ...`; the UI prompts for it and keeps it in memory for the current page session. The docs/schema are public; API requests they make still require a bearer key.
- **Caching:** read endpoints use `backend/cache.py` — a thread-safe, TTL-based cache (default 30s) with prefix-aware invalidation. Any write operation clears the cache so responses stay consistent.

### 2. Source submission and source review

- **Submit:** `POST /api/v1/sources` with `{ name, url }` (and optional fields). The URL is validated to be public (no localhost/private/reserved/link-local/multicast addresses).
- The backend does **not** create an approved source immediately. It creates a **pending source proposal** in `source_proposals` (and rejects duplicates/already-approved URLs).
- **Review:**
  - `GET /api/v1/source-proposals` lists requests (UI shows pending requests).
  - `POST /api/v1/source-proposals/{id}/approve` validates and copies the request into `sources` (approved/configured), marking the proposal approved.
  - `POST /api/v1/source-proposals/{id}/reject` rejects the request (it never enters `sources`).
  - `POST /api/v1/source-proposals/bulk-approve` approves all pending source requests (with explicit confirmation and per-item failure reporting).
- Only approved records in `sources` are available for scraping/management actions.

### 3. Scraping a source

Triggered by `POST /api/v1/sources/{source_id}/scrape` (UI: Scrape action on an enabled source):

1. **Pre-checks:** source must exist and be enabled. A per-source cooldown is enforced (HTTP 429 if scraped again within 30 seconds).
2. **Run record:** a `scraping_runs` document is created with status `running`.
3. **Fetch + extract:** `scraper.scrape_source()` fetches HTML/content and produces an extracted payload (including `_raw_html`); the payload is stored on the run (`scraped_payload`) so content remains available for later viewing even if later steps fail.
4. **Target determination:** the target collection is derived from the extracted payload’s natural key; the payload is compared against existing records in that collection.
5. **Proposal creation:** a `change_proposals` document is created (if an equivalent pending proposal does not already exist).
6. **Completion:** the run is updated with status, counts, timestamps, and proposal/run links; the source’s `last_scraped_at` is updated. Each scrape produces a single whole-document proposal (pages are not split into separate section records).
7. **Failures:** validation/fetch/processing errors mark the run `failed` with error details and return an appropriate HTTP error (400/502), while preserving any already-stored scraped payload when available.

Related endpoints: `POST /sources/{id}/preview` (extract without storing run/proposals), `POST /sources/{id}/test` (selector/extraction check), `GET /sources/{id}/latest-scrape`, and `GET /scraping-runs`.

### 4. Fetching and safety controls

Implemented in `backend/scraper.py`:

- **Destination safety:** only `http/https` public URLs are allowed. Hostnames resolving to localhost/private/loopback/link-local/reserved/multicast/unspecified addresses are rejected.
- **robots.txt compliance:** robots rules are fetched and cached per origin; disallowed URLs are not scraped. Redirecting robots responses are treated as unsafe; server errors propagate.
- **Direct fetch:** uses browser-like headers and a timeout. Certain HTTP responses (e.g. 401/403/429) are treated as blocked.
- **WAF/challenge detection:** responses containing common challenge/interstitial indicators are treated as unreadable direct content.
- **Fallback (CloakBrowser):** a stealth Chromium browser (CloakBrowser) is attempted when the direct response is blocked, challenged, too thin, or the host is in a known set (e.g. `eur-lex.europa.eu`, `genai.owasp.org`, `owasp.org`). The rendered HTML is passed to the extractor; requires the CloakBrowser package and (for full stealth features) a free license key from cloakbrowser.dev.
- **Result requirement:** scraping fails if no readable content can be obtained.

### 5. Extraction and record mapping

Implemented in `backend/extractor.py`:

- **Target collection detection:** inferred from explicit markers (e.g. `tict:type`/data attributes), URL path patterns (categories/branches/courses/sections), JSON-LD hints, and sensible defaults.
- **Context/identifiers:** derived from URL segments and provided context (e.g. `course_id`, `category_id`, `branch_id`); slug generation is used for stable identifiers when needed.
- **Universal extraction (no manual selectors required):**
  - Title from `h1`, meta/og/twitter/title tags, Jina markdown markers, or URL-derived fallback.
  - Description/summary from meta description/og tags or text fallbacks.
  - Body from common content containers (`article`, `main`, `[role=main]`, content/prose selectors) or the most text-rich node, with non-content elements removed.
  - **Full-page text:** `extract_full_page_text()` produces complete readable text (stripped of HTML/markdown artifacts) and is attached as `_full_text` so the entire document is available for review.
- **Schema validation:** payloads are validated against strict Pydantic models per collection:
  - `categories`: `category_id`, `title`, `description`, `slug`, `created_at`
  - `branches`: `branch_id`, `name`, `description`
  - `courses`: `course_id`, `title`, `category_id`, `branch_id`, `summary`, `content_hash`
  - `coursesSections`: `section_id`, `course_id`, `title`, `body`, `order` (schema supported; scraping stores whole documents and does not auto-split pages into section records)
- Internal/scrape-only fields (`_raw_html`, `_full_text`) are attached for UI/review but excluded from persisted approved knowledge records.

### 6. Comparison and change proposals

Implemented in `backend/comparator.py` and orchestrated in `main.py`:

- Records are matched primarily by **natural key** per collection:
  - `categories` → `category_id`
  - `branches` → `branch_id`
  - `courses` → `course_id`
  - `coursesSections` → `section_id`
- **Outcomes:**
  - `new`: no existing record with the same natural key.
  - `updated`: same natural key exists but comparable fields/hash differ.
  - `duplicate`: same natural key and unchanged comparable content.
  - `conflict`: no same-id match, but a highly similar display/title exists under a different identifier.
- Proposals store `target_collection`, `target_id` (when applicable), `change_type`, `payload`, status, and timestamps. `duplicate` and `conflict` proposals are reviewable but **not auto-applicable**.

### 7. Proposal review and approval

Implemented in `backend/approval.py` and exposed via proposal endpoints/UI:

- **Allowed actions (pending proposals):** approve, reject, defer.
- **Applying changes:** only `new` and `updated` proposals can be applied.
  - Payloads are sanitized: internal fields removed and only schema-allowed keys retained/validated.
  - **Auto-provisioning safeguards:**
    - Courses: missing `category_id`/`branch_id` are provisioned (`uncategorized` / `general` placeholders as needed) before validation/persist.
    - Course sections: a placeholder course stub may be created if the referenced `course_id` does not exist (to allow approved section content to be stored consistently).
  - **New:** inserts the record and saves an initial version snapshot.
  - **Updated:** preserves identity constraints, snapshots previous state if needed, updates the record, and saves a new snapshot/version (category `created_at` is preserved).
- **Bulk operations (explicit confirmation required):**
  - Approve selected pending `new` proposals.
  - Approve all approvable pending content proposals (`new`/`updated`) with per-item success/failure reporting.
  - Approve all pending source requests.
- Failures (validation, missing targets, conflicts/state issues) are reported; non-applicable items remain pending where applicable.

### 8. Knowledge storage, versioning, and browsing

- Approved domain records are stored in `categories`, `branches`, `courses`, and `coursesSections`.
- `versions` stores immutable snapshots (`collection_name`, `document_id`, `version_number`, `snapshot`, `approved_at`).
- **Knowledge API/UI:** list/search records across collections with optional filters (`search`, `target_collection`, `category_id`, `branch_id`) and retrieve per-record version history.
- The UI displays full readable scraped text (preferring `_full_text`), record metadata, and custom version history dialogs.

---

## Data model (MongoDB collections)

| Collection | Purpose | Key fields / notes |
|---|---|---|
| `sources` | Approved/configured scraping sources | `name`, `url`, `enabled`, optional hints/config, `last_scraped_at` |
| `source_proposals` | Submitted source requests awaiting review | `payload` (source data), `status`, `detected_at`, review metadata |
| `categories` | Approved category records | `category_id` (unique), `title`, `description`, `slug`, `created_at` |
| `branches` | Approved branch records | `branch_id` (unique), `name`, `description` |
| `courses` | Approved course records | `course_id` (unique), `title`, `category_id`, `branch_id`, `summary`, `content_hash` |
| `coursesSections` | Approved course section records | `section_id` (unique), `course_id`, `title`, `body`, `order` |
| `change_proposals` | Scraped content proposals for review | `target_collection`, `target_id`, `change_type`, `payload`, `status`, timestamps |
| `versions` | Snapshots of approved knowledge records | `collection_name`, `document_id`, `version_number`, `snapshot`, `approved_at` |
| `scraping_runs` | Scrape execution history and stored results | `source_id`, status/timing, counts, errors, `scraped_payload`, proposal links |

**Notes:** `_full_text` and `_raw_html` are used for scraping/review display but are stripped before persisting approved knowledge records. Scraping creates whole-document records only (no automatic splitting into separate section parts).

---

## API overview

- **Base paths:** `/api/v1` (canonical, documented) and `/api` (legacy compatibility, hidden from schema).
- **Interactive docs:** `/docs` (Swagger UI), `/redoc`, `/openapi.json`.
- **UI:** `/` serves the frontend.

### Main endpoint groups

| Group | Examples |
|---|---|
| Health | `GET /health`, `GET /` |
| Dashboard | `GET /dashboard/stats` |
| Sources | `GET/POST/PUT/DELETE /sources`, `POST /sources/{id}/scrape`, `POST /sources/{id}/preview`, `POST /sources/{id}/test`, `GET /sources/{id}/latest-scrape` |
| Source proposals | `GET /source-proposals`, `POST /source-proposals/{id}/approve`, `POST /source-proposals/{id}/reject`, `POST /source-proposals/bulk-approve` |
| Scraping runs | `GET /scraping-runs`, `GET /scraping-runs/{id}` |
| Content proposals | `GET /proposals`, `GET /proposals/{id}`, `POST /proposals/{id}/approve`, `POST /proposals/{id}/reject`, `POST /proposals/{id}/defer`, `POST /proposals/bulk-approve`, `POST /proposals/bulk-approve-pending` |
| Knowledge | `GET /categories`, `GET /branches`, `GET /knowledge`, `GET /knowledge/{id}`, `GET /knowledge/{id}/versions`, `DELETE /knowledge/{id}` |

Refer to `/docs` for full request/response schemas and parameters.

---

## User interface guide

The UI is a single-page app with the following views:

- **Dashboard:** overview cards and counts for knowledge items, sources, pending reviews/proposals, and recent scraping activity.
- **Sources:** manage approved sources. Submit new source requests (name + URL), search/filter listings, and perform actions per source: info, full text, scrape, edit, enable/disable (clear icon + state color), delete. Paginated with “Load more”.
- **Scraping History:** view recent runs (status, timing, counts, errors), search, and open stored scraped content/details. Paginated.
- **Review Center:** pending-only workflow.
  - **Source requests:** review VirusTotal URL scan verdict, detections, score, and data-sharing scope; approve/reject individually or approve scanned-and-accepted requests.
  - **Content changes:** inspect proposed records (including full content and compare-with-existing), approve/reject/defer individually, or approve all approvable pending changes; results include failure reasons when applicable.
  - Separate search bars and pagination for each section; category/collection badges aid scanning.
- **Knowledge Database:** browse approved records with search and filters (collection/category/branch), category/collection color coding, pagination, per-record version history, and delete actions (with confirmation).

---

## Setup and running locally

### Prerequisites

- Python 3.11+ (recommended) and `pip`
- MongoDB Community Server running locally (or reachable via URI)

### 1. Configure environment

From the project root, create a `.env` file (the repository ships with a `.env` that uses placeholders; replace the VirusTotal key with your own):

Example configuration:
```env
MONGODB_URI=mongodb://localhost:27017
MONGODB_DATABASE=tict_poc
VIRUSTOTAL_API_KEY=your_virustotal_api_key
# Generate once with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
API_KEY_ENCRYPTION_KEY=your_generated_fernet_key
```

Create an application API key after MongoDB is running:

```powershell
python -m backend.api_keys create --name "My integration"
```

Generated keys contain 256 bits of cryptographically secure random data and have no type prefix. The authenticated dashboard can reveal or copy active keys after explicitly requesting them; access requires a valid API key. MongoDB contains an encrypted key plus its one-way lookup hash. Preserve the `API_KEY_ENCRYPTION_KEY` securely in backups: without it, stored keys cannot be decrypted. Send keys with every API request as `Authorization: Bearer <generated-key>`. List metadata with `python -m backend.api_keys list`, and revoke a key with `python -m backend.api_keys revoke <record-id>`. Keep keys and the encryption key private and use HTTPS when the service is exposed beyond localhost. Existing `tict_live_` keys continue to work, but old keys created before encryption was enabled must be rotated to show/recover them.

All API requests (including the legacy `/api` routes) require `Authorization: Bearer <key>`. The key is a shared secret, not individual user accounts or role-based access; use HTTPS when exposed beyond localhost. The root UI and static files remain public, but UI data calls require the key. Source review uses the VirusTotal public API. Configure its separate `VIRUSTOTAL_API_KEY` to enable scans; source URLs are submitted to VirusTotal. If the scan is unavailable (missing key, API quota, network/API error, or incomplete result), the request remains pending and cannot be approved until resubmitted after a successful scan.

### 2. Install dependencies

```powershell
make install
# or
cd backend && python -m pip install -r requirements.txt
```

### 3. Start the application

Run from the project root:

```powershell
make dev
# or
cd backend && python -m uvicorn main:app --reload --port 8001
```

- UI: http://localhost:8001
- API docs: http://localhost:8001/docs (`/redoc`, `/openapi.json` also available)

If port `8001` (or `8000`) is in use, choose another `--port` and open the matching URL.

MongoDB must be reachable at startup; connection issues are reported explicitly (the app does not fall back to temporary storage).

---

## Testing

Run from the project root:

```powershell
make test
# or
python -m pytest -q
```

Or run the full test suite:

```powershell
python -m pytest -q
```

The tests use an in-memory database test double and local sample data, so they do not require a running MongoDB instance or external network access. Coverage includes extraction/schema behavior, comparison outcomes, approval/versioning rules, and key API/source/proposal flows.

---

## Troubleshooting and notes

- **MongoDB connection errors:** ensure the MongoDB service is running and `MONGODB_URI`/`MONGODB_DATABASE` in `.env` are correct.
- **`Document failed validation` when approving/creating sources:** restart the backend so startup can apply the relaxed `sources` validator for auto-detected sources.
- **Stale UI after changes:** ensure only one backend instance is running (port bind errors like `Errno 10048` indicate another instance) and hard-refresh the browser (Ctrl+F5).
- **Scrape blocked by safety rules:** local/private-network URLs are rejected; URLs disallowed by `robots.txt` will not be scraped.
- **429 "Please wait before scraping this source again":** each source has a 30-second scrape cooldown.
- **Blocked/WAF-protected sites:** the scraper attempts direct fetch first and may fall back to the CloakBrowser stealth Chromium; some sites may still be unavailable if no readable content can be obtained. CloakBrowser requires a (free) license key for full stealth features.
- **Proposals not auto-applied:** `duplicate` and `conflict` proposals cannot be applied automatically and must be handled manually (e.g. reject/defer or resolve underlying data).
- **Knowledge total/count:** the Knowledge view loads all matching records for accurate totals and paginates client-side ("Load more").
- **Cache:** read endpoints cache responses for 30 seconds. Any mutating operation (submit, approve, reject, defer, scrape, update, delete) clears the cache so the UI stays consistent. To force fresh data, refresh the page or use the Refresh button.

---
