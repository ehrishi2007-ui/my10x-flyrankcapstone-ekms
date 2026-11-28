# My 10x Solution — Sai Jyothi Rishitha P

**Project:** Enterprise Knowledge Management System (EKMS) — Operations, Caching & Weekly Digest Layer
**Track:** FlyRank Internship · Backend Track · Capstone

> **Origin:** EKMS began as an academic Hybrid RAG project (multi-modal OCR ingestion, ChromaDB + BM25 retrieval, RBAC, and an evaluation dashboard). For the **FlyRank Backend AI Engineering Intern Capstone**, I built the production backend operations layer on top of it.

---

## 1. The Problem & 10x Claim

### The Problem
Organizations store policies and handbooks across scattered PDFs, Word files, and scanned circulars, making policy lookup slow and error-prone. Teams running an internal RAG assistant also lack visibility into repeat LLM token spend, unanswered knowledge gaps, quality regressions, stale documents, and unauthorized access attempts, forcing admins to inspect raw logs by hand.

### Who Has This Problem
- **Staff, faculty, and students** needing fast, role-authorized answers with page citations.
- **System & knowledge admins** tracking AI quality, token cost, document health, and access security.

### My 10x Claim
Repeat queries served from `query_cache` drop from the measured **4,370 ms** average uncached pipeline latency (53-query baseline) to **~20 ms** (**~218x faster**, avoiding redundant Gemini calls), while scheduled digest generation replaces manual log compilation *(assuming 5 min saved per answered query via `MINUTES_SAVED_PER_QUERY`)*.

### Explicit Non-Goal
EKMS will **not** build a mobile app, multi-tenant billing, or an autonomous agent that mutates external systems—it is strictly scoped to read-only document Q&A and operational reporting.

---

## 2. How I Built It

### 5 Core Capstone Features
1. **Access-Scoped Answer Cache (`query_cache`):** Normalizes questions and hashes them with user role, real department, and filter scope (`cache_service.py`) with 24h TTL and automatic invalidation when cited documents change.
2. **Per-Query Cost & Telemetry Log (`query_events`):** Records cache hit/miss, latency, `tokens_in`, `tokens_out`, `estimated_cost_usd`, source count, low-confidence flag, and coarse error type on every `/ask` request (`query_log_service.py`), paired with department-level chunk filtering (`is_chunk_permitted`).
3. **Weekly Metrics & Knowledge Gap Aggregator (`digest_metrics_service.py`):** Computes 7-day vs. previous-7-day comparisons in Python/SQL across adoption totals (no employee PII), unanswered/thumbs-down gaps with actions, quality thresholds, cache savings, and 90-day stale or failed documents.
4. **Scheduled Weekly HTML/PDF Digest (`scheduler_service.py`, `report_generator.py`):** Runs `APScheduler` inside FastAPI with `job_runs` per-week idempotency, generating Gemini executive summaries (with deterministic fallback), headless `matplotlib` trend charts, and `ReportLab` PDF + HTML reports.
5. **Admin Reports Tab & History UI (`ReportsPage.jsx`, `/api/admin/reports`):** Admin-only API and React UI for viewing scheduler status, browsing archived reports, previewing HTML in a sandboxed modal, downloading PDFs, and triggering **Run Now** / **Run Past Week** demos.

**Extras:** Security audit trail (`audit_events` for HTTP 401/403 and document lifecycle actions), daily quality threshold alerts, and optional SMTP/Resend email & Slack/Discord webhook delivery.

### Concepts Implemented (7/7 Core — 0 Swaps)

| # | Concept | Where It Lives in Code |
| --- | --- | --- |
| 1 | **API endpoints** | `backend/app/routers/` (`chat.py`, `documents.py`, `metrics.py`, `reports.py`) with Pydantic validation & HTTP status codes |
| 2 | **Database** | `supabase/migrations/001`–`013` & `supabase/all_migrations.sql` (PostgreSQL + RLS) |
| 3 | **Authentication** | `backend/app/middleware/auth.py` (Supabase HS256 JWT in production; dev-only demo tokens) & `audit_service.py` |
| 4 | **Background / cron jobs** | FastAPI `BackgroundTasks` (`chat.py`) & `APScheduler` (`scheduler_service.py`, `digest_job_service.py`, `job_runs`) |
| 5 | **Reporting (PDF / email)** | `report_generator.py` (ReportLab PDF + HTML + matplotlib) & `report_delivery_service.py` (SMTP / Resend) |
| 6 | **Caching logic** | `backend/app/services/cache_service.py` (`query_cache` with TTL & document invalidation) |
| 7 | **LLM integration** | `rag_pipeline.py` & `report_generator.py` with JSON validation + token/cost logging (`tokens_in`, `tokens_out`, `estimated_cost_usd`) |

---

## 3. How to Run (Clean Machine)

1. **Database & Free Keys (No Card Required):** Create a free Supabase project and Gemini API key, paste `supabase/all_migrations.sql` once into the Supabase SQL Editor, then add your keys to `backend/.env` and `frontend/.env` (from `.env.example`, keeping `ENVIRONMENT=development` for local demo mode).
2. **Start Everything (One Command):**
   ```powershell
   .\run.ps1    # Windows (or ./run.sh on macOS/Linux)
   ```
   This sets up `.venv`, installs backend/frontend dependencies, seeds demo data (`backend/seed_demo.py`), and starts FastAPI (`:8008`) + Vite (`:5173`).
3. **Run Offline Test Suite (58 tests, no live keys needed):** `cd backend && pytest`
4. **5-Minute Demo Path:** Open `http://localhost:5173` → **Instant Demo (Admin)** → **Ask AI** (ask a question twice to see ~20 ms `cached` hit & `$0` cost) → **AI Metrics** (`/admin/metrics`) → **Reports** (`/admin/reports`) → **Run Now** (or **Run Past Week**) → **View** HTML & download **PDF**.
