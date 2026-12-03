# 📚 TICT Knowledge Database

A local proof-of-concept system for scraping public web content into a structured TICT Knowledge Database. It extracts schema-ready records, stages changes for human review, and only writes approved data to the knowledge base — with full version history.

## 🚀 Quick start

Create a `.env` at the project root:

```powershell
MONGODB_URI=mongodb://localhost:27017
MONGODB_DATABASE=tict_poc
VIRUSTOTAL_API_KEY=your_virustotal_api_key
API_KEY_ENCRYPTION_KEY=your_generated_fernet_key
```

Install and run:

```powershell
make install
make dev
```

Or manually:

```powershell
cd backend
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload --port 8001
```

Open the UI at **http://localhost:8001** and API docs at **/docs**.

Create your first API key once MongoDB is running:

```powershell
python -m backend.api_keys create --name "My integration"
```

All API requests require `Authorization: Bearer <key>`. Keep `API_KEY_ENCRYPTION_KEY` backed up — losing it makes stored keys unrecoverable.

## 🧱 Structure

```
.
├── .env              # Local environment config (gitignored)
├── Makefile          # Dev tasks (install, test, lint, run)
├── README.md
├── pyproject.toml    # Python packaging
├── sample_data/      # Test sample HTML
├── tests/            # pytest suite (in-memory DB, no MongoDB needed)
└── backend/
    ├── main.py       # FastAPI app, routes, UI serving
    ├── core/         # database, cache, logging
    ├── auth/         # API key management
    ├── scraping/     # scraper, extractor, scheduler, security scan
    ├── review/       # approval, comparison
    └── static/       # frontend UI (index.html, app.js, style.css)
```

## ⚙️ Workflow

1. **Submit a source** — name + public URL. It goes to `source_proposals` pending review.
2. **Review & approve** — only approved sources in `sources` can be scraped.
3. **Scrape** — content is extracted, compared with existing records, and a change proposal is created (`new`, `updated`, `duplicate`, or `conflict`).
4. **Review proposals** — in the Review Center. Only `new` and `updated` can be applied; approved changes are saved with version snapshots.
5. **Browse knowledge** — across categories, branches, courses, and sections.

## 🧪 Testing

Run from the project root:

```powershell
make test
# or
python -m pytest -q
```

Tests use an in-memory database test double and local sample data — no running MongoDB or external network needed.

## 📝 Notes

- MongoDB must be reachable at startup; the app does not fall back to temporary storage.
- `duplicate` and `conflict` proposals cannot be applied automatically.
- Read endpoints cache for 30 seconds; mutating operations clear the cache.
- Source URLs are checked via VirusTotal if configured; unavailable scans fail closed.
- Local/private URLs and `robots.txt`-disallowed URLs are not scraped.
