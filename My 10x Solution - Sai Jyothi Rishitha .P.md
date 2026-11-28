# My 10x Solution — Sai Jyothi Rishitha .P

**Project:** Enterprise Knowledge Management System (EKMS) — RAG Assistant & Automated Operations Digest
**Track:** FlyRank Internship · Backend Track · Capstone

> **Project Background:** EKMS began as an academic project covering multi-modal document ingestion, Hybrid RAG (ChromaDB + BM25), RBAC, and an evaluation metrics dashboard. For the **FlyRank Backend AI Engineering Intern Capstone**, I designed and built the complete backend operations layer on top of it: an access-scoped answer cache (`query_cache`), per-query and security audit telemetry (`query_events`, `audit_events`), `APScheduler` weekly digest & daily threshold alert jobs with `job_runs` idempotency, automated `ReportLab` PDF + `matplotlib` HTML report generation and email/webhook delivery, an Admin **Reports** UI tab, and a 58-test offline `pytest` suite.

---

## 1. What Problem Am I Solving?

### The Problem
In organizations and academic institutions, critical policies, handbooks, and standard operating procedures are scattered across dozens of PDFs, Word files, and scanned circulars, making it slow for staff and students to find trustworthy answers. At the same time, teams running an internal AI assistant have no visibility into what questions go unanswered, whether the assistant is hallucinating, how much LLM cost is wasted on repeat questions, or which documents are stale or failing OCR. Without automated monitoring, administrators have to manually inspect raw logs and compile weekly status updates by hand.

### Who Has This Problem
- **Employees, students, and faculty** who need quick, accurate, role-authorized answers with exact page citations instead of digging through folders.
- **Knowledge & system administrators** who maintain document repositories and need weekly quality, adoption, security, and cost visibility.

### My 10x Claim
- **10x faster answers on repeated queries & lookup:** Searching across multi-page policy PDFs manually takes **5–10 minutes** per question; EKMS answers with page citations in **~1.5–5 seconds**, and repeat access-scoped queries served from `query_cache` drop to **~20 ms** (>70x faster than an LLM round-trip) while avoiding redundant Gemini API calls.
- **10x faster weekly reporting:** Compiling adoption, RAG quality, knowledge gaps, document health, and security metrics manually takes **hours**; the scheduled APScheduler pipeline aggregates metrics and generates a ready-to-send PDF & HTML executive digest in **seconds**.

### Explicit Non-Goal
EKMS will **not** build a mobile app, multi-tenant billing/payment system, or an unrestricted autonomous agent that modifies external systems—the assistant is strictly scoped to answering from verified internal documents and generating read-only operational reports.

---

## 2. How Did I Implement My Solution?

### Plain-Language Architecture (5 Core Capstone Features)
1. **Access-Scoped Answer Cache (`query_cache`):** When a user asks a question (`POST /api/chat/ask`), FastAPI normalizes the text and checks `query_cache` using a SHA-256 key built from the **normalized question + user's role, real department, and filter** so cached answers never leak across access boundaries. Cacheable answers expire after `CACHE_TTL_HOURS` (default 24h) and are automatically invalidated whenever a cited document is updated, reprocessed, or deleted.
2. **Per-Query Telemetry, RBAC Enforcement & Security Audit Log (`query_events`, `audit_events`):** Fixed department-level chunk filtering (`is_chunk_permitted`) in `rag_pipeline.py`, logged every `/ask` hit/miss, latency, source count, low-confidence flag, and coarse error category to `query_events`, and recorded HTTP 401 token rejections, HTTP 403 access-denied attempts, and document uploads/updates/reprocesses/deletes with actor attribution in `audit_events`.
3. **Weekly Metrics Aggregation & Knowledge Gap Detection (`digest_metrics_service.py`):** Pure Python/SQL aggregates the last 7 days vs. the previous 7 days across adoption (totals only, no employee PII), knowledge gaps (unanswered/low-confidence & thumbs-down questions with suggested actions), RAG quality thresholds (Faithfulness, Precision@K, error/citation rates), cache savings (`MINUTES_SAVED_PER_QUERY`), document health (most/least retrieved, 90-day staleness, OCR failures), and security counts.
4. **Scheduled Weekly HTML/PDF Digest, Daily Alerts & Delivery (`scheduler_service.py`, `digest_job_service.py`, `report_generator.py`, `report_delivery_service.py`):** `APScheduler` runs inside FastAPI on configurable cron schedules with `job_runs` per-week/day idempotency so reruns never duplicate notifications. Gemini writes a 3–4 sentence executive summary and 2–3 recommendations using *only* the computed metrics (with deterministic fallback), `matplotlib` renders headless PNG trend charts, `ReportLab` builds the PDF alongside self-contained HTML, and optional SMTP/Resend email, Slack/Discord webhooks, and daily threshold alerts deliver updates.
5. **Admin Weekly Digest Reports Tab & History UI (`ReportsPage.jsx`, `/api/admin/reports`):** Admin-only REST endpoints and a React **Reports** tab display scheduler status, archived report highlights, a sandboxed HTML preview modal, PDF/HTML downloads, `job_runs` execution logs, and manual **Run Now** / **Run Past Week** / **Regenerate (No Email)** demo triggers.

### Concepts Implemented (All 7 Core Concepts — 0 Swaps Needed)

| # | Program Concept | Implementation in EKMS | Where It Lives in Code |
| --- | --- | --- | --- |
| 1 | **API endpoints** | FastAPI REST API with Pydantic validation & HTTP 400/401/403/404/413/500 handling | `backend/app/routers/` (`chat.py`, `documents.py`, `metrics.py`, `reports.py`) |
| 2 | **Database** | Supabase PostgreSQL with 12 ordered SQL migrations & Row-Level Security | `supabase/migrations/001`–`012` |
| 3 | **Authentication** | Supabase JWT middleware, `require_admin` / `require_upload_permission`, RBAC chunk filtering, & 401/403 audit log | `backend/app/middleware/auth.py`, `backend/app/services/audit_service.py` |
| 4 | **Background / cron jobs** | FastAPI `BackgroundTasks` (RAGAS + event logging) & `APScheduler` cron jobs with idempotent `job_runs` | `backend/app/services/scheduler_service.py`, `digest_job_service.py` |
| 5 | **Reporting — PDF & email** | Self-contained HTML + ReportLab PDF with matplotlib charts, plus SMTP/Resend email & Slack/Discord webhooks | `backend/app/services/report_generator.py`, `report_delivery_service.py` |
| 6 | **Caching logic** | Normalized + access-scoped `query_cache` with configurable TTL & document-level invalidation | `backend/app/services/cache_service.py` |
| 7 | **LLM integration** | Gemini RAG Q&A with citations + Gemini executive summary with strict JSON validation, fallback, & `query_events` cost log | `backend/app/services/rag_pipeline.py`, `report_generator.py`, `query_log_service.py` |

*(Additional capabilities: Hybrid RAG with citations, deterministic `pytest` suite with 58 tests, and React/Vite Admin Reports UI.)*

---

## 3. Steps to Run (Clean Machine)

1. **Database:** Run `supabase/migrations/001` through `012` in order in the Supabase SQL Editor.
2. **Environment:** Copy `backend/.env.example` to `backend/.env` and set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, and `GEMINI_API_KEY` (leave `ENVIRONMENT=development` for instant demo login; SMTP/Resend/Webhook are optional). Create `frontend/.env` with `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY`.
3. **Start Backend & Seed Demo Data:**
   ```bash
   cd backend
   pip install -r requirements.txt
   python seed_demo.py
   uvicorn app.main:app --host 127.0.0.1 --port 8008 --reload
   ```
4. **Start Frontend:**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
5. **Run Automated Tests (no live keys required):**
   ```bash
   cd backend
   pytest
   ```
6. **5-Minute Demo Path:** Open `http://localhost:5173` → click **Instant Demo (Admin)** → open **Ask AI** and ask the same policy question twice (observe `cached` fast hit on the second request) → open **AI Metrics** (`/admin/metrics`) → open **Reports** (`/admin/reports`), click **Run Now** (or **Run Past Week**), preview the HTML report via **View**, and click **PDF** to download the generated digest.
