<div align="center">

# 🧠 EKMS — Enterprise Knowledge Management System

**Ask questions about your organization's documents and get answers with page-level citations.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL-3ECF8E?logo=supabase&logoColor=white)
![ChromaDB](https://img.shields.io/badge/ChromaDB-Vector_Store-FF6F00)
![Gemini](https://img.shields.io/badge/Google-Gemini-4285F4?logo=google&logoColor=white)

</div>

---

## Overview

EKMS lets you upload your own PDFs, scanned documents, Word files, and images and turns them into a private AI assistant that understands roles and departments. It combines hybrid retrieval (dense vectors + BM25) with Google Gemini, and answers **only** from your verified documents. If the answer isn't in them, it says so instead of guessing.

> **Project Origin & Capstone Submission:** EKMS originally started as an academic project (core Hybrid RAG Q&A, multi-modal Vision OCR ingestion, RBAC, and evaluation dashboard). The production operations layer—access-scoped `query_cache`, per-query & security audit logging (`query_events`, `audit_events`), `APScheduler` cron jobs, `ReportLab` PDF / HTML weekly digest reports with `matplotlib` charts, daily threshold alerts, Admin **Reports** UI, and the 58-test `pytest` suite—was added for the **FlyRank Backend AI Engineering Intern Capstone** (*Your 10x Solution* — see [My 10x Solution - Sai Jyothi Rishitha .P.md](My%2010x%20Solution%20-%20Sai%20Jyothi%20Rishitha%20.P.md)).

## ✨ Features (5 Core Capstone Additions)

Built on top of the base EKMS academic RAG platform, this capstone focuses on **5 core production-operations features**:

1. **Access-Scoped Answer Cache (`query_cache`)**: Normalizes questions (lowercase, trim, whitespace collapse) and keys them by SHA-256 of `(version, role + department + filter scope, question)` with configurable TTL (`CACHE_TTL_HOURS=24`) and automatic invalidation when cited documents are updated, reprocessed, or deleted.
2. **Per-Query Telemetry & Security Audit Logging (`query_events` & `audit_events`)**: Records cache hit/miss, latency, source count, low-confidence flag, and coarse error type on every `/ask` request, logs HTTP 401/403 rejections and document lifecycle actions with actor attribution, and enforces real department-level chunk filtering (`is_chunk_permitted`).
3. **Weekly Metrics Aggregation & Knowledge Gap Detection (`digest_metrics_service.py`)**: Computes 7-day vs. previous-7-day metrics in plain Python/SQL across adoption totals (no individual employee PII), unanswered/low-confidence & thumbs-down knowledge gaps with suggested actions, quality threshold flags, cache time-saved assumptions, 90-day stale/failed documents, and security events.
4. **Scheduled HTML/PDF Digest, Daily Alerts & Delivery (`report_generator.py`, `scheduler_service.py`)**: Runs `APScheduler` cron jobs inside FastAPI with `job_runs` per-week/day idempotency (preventing duplicate sends), generates Gemini executive summaries (with deterministic fallback) + headless `matplotlib` trend charts + `ReportLab` PDF & HTML reports, and optionally sends via SMTP/Resend email & Slack/Discord webhooks.
5. **Admin Weekly Digest Reports Tab & History UI (`ReportsPage.jsx`, `/api/admin/reports`)**: Admin-only API and React UI showing live scheduler status, archived report highlights, sandboxed HTML preview modal, PDF/HTML download, `job_runs` history, and manual **Run Now** / **Run Past Week** / **Regenerate (No Email)** triggers.

## 📸 Screenshots

**Login**
![Login](docs/screenshots/login.png)

**Admin Dashboard**
![Admin Dashboard](docs/screenshots/dashboard.png)

**Document Upload**
![Document Upload](docs/screenshots/documents.png)

**AI Knowledge Assistant**
![AI Knowledge Assistant](docs/screenshots/chatbot.png)

**AI Evaluation Metrics**
![AI Evaluation Metrics](docs/screenshots/eval-metrics.png)
![AI Evaluation Trends](docs/screenshots/eval-trends.png)

**Admin Reports & Weekly Digest**
![Admin Reports Tab](docs/screenshots/admin-reports.jpg)
![Weekly Digest Report Preview](docs/screenshots/weekly-digest-preview.jpg)

> Sample generated PDF export: [weekly_digest_2026-W39.pdf](docs/sample-weekly-digest-2026-W39.pdf)

## 🏗️ Architecture

```mermaid
flowchart LR
    U["React + Vite<br/>(Chat, Metrics & Admin Reports)"] -->|"/api (JWT / RBAC)"| B["FastAPI"]

    subgraph RAG["Query & Retrieval Layer"]
        B --> QC[("query_cache<br/>(TTL + Doc Invalidation)")]
        B --> C[("ChromaDB + BM25")]
        B --> E["all-MiniLM-L6-v2 (local)"]
        B --> G["Google Gemini"]
    end

    subgraph OBS["Telemetry & Audit"]
        B --> QE[("query_events & metrics_log")]
        B --> AE[("audit_events (401/403 & Doc Ops)")]
    end

    subgraph OPS["Operations & Weekly Digest"]
        SCH["APScheduler<br/>(Weekly Digest + Daily Alert)"] --> AGG["Digest Metrics Aggregator<br/>(7d vs Prev 7d SQL/Python)"]
        QE --> AGG
        AE --> AGG
        AGG --> GEN["Report Generator<br/>(Gemini Summary + Matplotlib + ReportLab PDF/HTML)"]
        GEN --> REP[("reports & job_runs<br/>(Idempotent per Week)")]
        GEN --> DEL["Optional Delivery<br/>(SMTP / Resend / Slack / Discord)"]
    end

    B --> DB[("Supabase PostgreSQL + RLS")]
```

| Layer | Technology |
| --- | --- |
| Frontend | React 18, Vite, Tailwind CSS, Recharts |
| Backend | FastAPI, LangChain, APScheduler |
| LLM / Vision | Google Gemini (`gemini-flash-lite-latest` with failover) |
| Retrieval | ChromaDB + `rank-bm25`, `all-MiniLM-L6-v2` embeddings |
| Reporting | ReportLab (PDF), Matplotlib (trend charts), HTML/CSS, SMTP / Resend / Webhooks |
| Database / Auth / Storage | Supabase PostgreSQL + RLS |

### Capstone Concepts Implemented (7/7 Core)

| Concept | Where It Lives in the Code |
| --- | --- |
| **API endpoints** | [`backend/app/routers/`](backend/app/routers) (`chat.py`, `documents.py`, `metrics.py`, `reports.py`, etc.) with Pydantic validation & HTTP status codes |
| **Database** | [`supabase/migrations/`](supabase/migrations) (`001`–`012`: `documents`, `chat_messages`, `query_cache`, `query_events`, `audit_events`, `reports`, `job_runs`) |
| **Authentication** | [`backend/app/middleware/auth.py`](backend/app/middleware/auth.py) & [`audit_service.py`](backend/app/services/audit_service.py) (JWT auth, `require_admin`, RBAC chunk filtering, 401/403 audit log) |
| **Background / cron jobs** | [`scheduler_service.py`](backend/app/services/scheduler_service.py), [`digest_job_service.py`](backend/app/services/digest_job_service.py), & FastAPI `BackgroundTasks` in [`chat.py`](backend/app/routers/chat.py) |
| **Reporting (PDF & email)** | [`report_generator.py`](backend/app/services/report_generator.py) & [`report_delivery_service.py`](backend/app/services/report_delivery_service.py) (ReportLab PDF, HTML, Matplotlib charts, SMTP/Resend) |
| **Caching logic** | [`cache_service.py`](backend/app/services/cache_service.py) (`query_cache` normalized + role/department-scoped TTL cache with document invalidation) |
| **LLM integration** | [`rag_pipeline.py`](backend/app/services/rag_pipeline.py), [`report_generator.py`](backend/app/services/report_generator.py), & [`query_log_service.py`](backend/app/services/query_log_service.py) |

## 📊 Metrics

Live numbers from the admin **AI Evaluation Metrics** dashboard as of **25 October 2026**, covering 53 queries over the last 30 days:

| Retrieval (IR) | Score | Generation (RAGAS) | Score |
| --- | :---: | --- | :---: |
| Precision@K | 84.1% | Faithfulness | 86.7% |
| Recall@K | 75.0% | Answer Relevance | 83.0% |
| MRR | 0.943 | Context Precision | 90.5% |
| Hit@K | 94.3% | Context Relevance | 71.8% |

| Performance | Value |
| --- | :---: |
| Avg latency | 4.37 s (p95 6.28 s) |
| Error rate | 0.0% |

> [!NOTE]
> These scores depend on the documents you upload, so your numbers will differ.

## 🚀 Getting Started

**Prerequisites:** Python 3.11+, Node.js 18+, a Supabase project, and a Gemini API key.

**1. Database.** Run `supabase/migrations/001` through `012` in order in the Supabase SQL editor (`009`–`012` add `query_cache`, `query_events`, `audit_events`, `documents.updated_at`, `reports`, and `job_runs`).

**2. Environment variables.** Copy [`backend/.env.example`](backend/.env.example) to `backend/.env` and fill in your credentials:

`backend/.env`
```env
# Required
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_ANON_KEY=...
SUPABASE_SERVICE_ROLE_KEY=...
SUPABASE_JWT_SECRET=...
GEMINI_API_KEY=...

# Answer cache (optional overrides)
CACHE_ENABLED=true
CACHE_TTL_HOURS=24

# Weekly digest & threshold alerts (optional overrides)
MINUTES_SAVED_PER_QUERY=5
DIGEST_MIN_FAITHFULNESS=0.70
DIGEST_MIN_PRECISION_AT_K=0.50
DIGEST_MAX_ERROR_RATE=0.05
DIGEST_MIN_CITATION_RATE=0.80
DIGEST_STALE_DOCUMENT_DAYS=90
REPORTS_OUTPUT_DIR=generated_reports
APP_BASE_URL=http://localhost:5173

# Scheduler (5-field cron)
SCHEDULER_ENABLED=true
SCHEDULER_TIMEZONE=UTC
WEEKLY_DIGEST_CRON=0 8 * * mon
DAILY_ALERT_ENABLED=true
DAILY_ALERT_CRON=0 9 * * *

# Optional delivery (leave blank to save reports locally/in DB without sending)
REPORT_RECIPIENT_EMAILS=
SMTP_HOST=
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_USE_TLS=true
SMTP_FROM_EMAIL=
RESEND_API_KEY=
WEBHOOK_URL=
```

`frontend/.env`
```env
VITE_SUPABASE_URL=https://your-project.supabase.co
VITE_SUPABASE_ANON_KEY=...
```

**3. Backend**
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8008 --reload
```

**4. Frontend**
```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

> [!NOTE]
> The Vite dev server proxies `/api` to port `8008`. If you use `docker-compose up -d --build` instead (backend on `8000`, ChromaDB on `8001`), update the proxy target in `frontend/vite.config.js`.

**5. Seed demo data (optional on a fresh database).**
```bash
cd backend
python seed_demo.py
```
This populates two sample policy documents, demo query telemetry across 2 weeks, and audit events (only when your database has no query history yet). Or sign in as an admin, open **Documents**, and upload your own PDFs, DOCX, TXT, or images.

## ⏱️ 5-Minute Demo Path

1. Open `http://localhost:5173` and click **Instant Demo -> Admin** (available when `ENVIRONMENT=development`).
2. Open **Ask AI**, ask *"What is the annual leave policy?"*, then ask it a second time—the second response returns from `query_cache` (`cached: true`) without calling Gemini again.
3. Open **AI Metrics** (`/admin/metrics`) to inspect Precision@K, Faithfulness, latency, and throughput.
4. Open **Reports** (`/admin/reports`), click **Run Now** (or **Run Past Week** for historical query data), then click **View** to inspect the HTML digest and **PDF** to download the ReportLab PDF.
5. *(10x impact)* Repeated cached answers drop from multi-second LLM calls (~4–6 s) to ~20 ms, and weekly operations reporting goes from hours of manual log review to a single scheduled/one-click digest.

## 📅 Weekly Operations Digest & How to Trigger

The FastAPI process runs `APScheduler` automatically on startup (`WEEKLY_DIGEST_CRON`, default Mondays `08:00 UTC`, and `DAILY_ALERT_CRON`, default daily `09:00 UTC`). Runs are tracked in `job_runs` and are **idempotent per week/day** so reruns never send duplicate emails or webhooks.

- **From the Admin UI**: Sign in as an admin, open **Reports** (`/admin/reports`), and click **Run Now** (or **Run Past Week** / pick a target date to generate from historical queries; if a report already exists for that ISO week, use **Regenerate (No Email)** to rebuild it for demos without resending notifications). View HTML inline or download the PDF copy.
- **Via API (Admin JWT required)**:
  ```bash
  # Run weekly digest for the current week (skips if already completed this week)
  curl -X POST http://localhost:8008/api/admin/reports/weekly/run \
    -H "Authorization: Bearer <ADMIN_JWT>"

  # Anchor to the latest week with logged activity (useful for demos with past data)
  curl -X POST "http://localhost:8008/api/admin/reports/weekly/run?use_latest_activity=true" \
    -H "Authorization: Bearer <ADMIN_JWT>"

  # Force regenerate for demo (suppresses duplicate email/webhook delivery)
  curl -X POST "http://localhost:8008/api/admin/reports/weekly/run?force=true" \
    -H "Authorization: Bearer <ADMIN_JWT>"

  # Run daily threshold alert check manually
  curl -X POST http://localhost:8008/api/admin/reports/alerts/daily/run \
    -H "Authorization: Bearer <ADMIN_JWT>"
  ```
- **Run tests & frontend build**:
  ```bash
  cd backend && pytest
  cd frontend && npm run build
  ```

## 📁 Project Structure

```
backend/
  app/          FastAPI routers, services, middleware, scheduler
  tests/        Pytest suite (answer cache, digest metrics, report generation, scheduler/API)
  evals/        Offline evaluation runner & golden dataset
  seed_demo.py  One-command demo data seeder for fresh databases
frontend/       React SPA (pages, components, context)
supabase/       SQL migrations (001-012)
docs/           Screenshots & sample generated PDF report
```

## 🔮 Future Ideas

- Multi-channel digest scheduling per department lead
- Exportable CSV/JSON audit trail viewer in the Admin UI
- Automated regression eval gate in CI against `backend/evals/golden_set.json`
