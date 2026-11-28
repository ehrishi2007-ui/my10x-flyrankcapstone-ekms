-- EKMS combined Supabase migrations (001 through 013)
-- Paste once into the Supabase SQL Editor.

-- ============================================================
-- 001_create_tables.sql
-- ============================================================

-- profiles (extends auth.users)
CREATE TABLE profiles (
    id UUID REFERENCES auth.users(id) PRIMARY KEY,
    display_name TEXT NOT NULL,
    role TEXT DEFAULT 'employee' CHECK (role IN ('employee', 'admin')),
    department TEXT CHECK (department IN ('HR','Engineering','Finance','Legal','Operations')),
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- documents
CREATE TABLE documents (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL CHECK (file_type IN ('pdf', 'txt')),
    file_size_bytes BIGINT,
    storage_path TEXT NOT NULL,
    department TEXT,
    tags TEXT[] DEFAULT '{}',
    uploaded_by UUID REFERENCES auth.users(id),
    allowed_departments TEXT[] DEFAULT '{All}',
    processing_status TEXT DEFAULT 'pending' CHECK (processing_status IN ('pending','processing','completed','failed')),
    chunk_count INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- conversations
CREATE TABLE conversations (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    title TEXT DEFAULT 'New Chat',
    is_bookmarked BOOLEAN DEFAULT false,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

-- chat_messages
CREATE TABLE chat_messages (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    conversation_id UUID REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    sources JSONB DEFAULT '[]',
    response_time_ms INT,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- feedback
CREATE TABLE feedback (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    message_id UUID REFERENCES chat_messages(id) ON DELETE CASCADE,
    user_id UUID REFERENCES auth.users(id),
    rating TEXT CHECK (rating IN ('helpful', 'not_helpful')),
    comment TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- settings (key-value for AI config)
CREATE TABLE settings (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,
    value TEXT NOT NULL,
    updated_by UUID REFERENCES auth.users(id),
    updated_at TIMESTAMPTZ DEFAULT now()
);

-- announcements
CREATE TABLE announcements (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT,
    created_by UUID REFERENCES auth.users(id),
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Indexes for performance
CREATE INDEX idx_conversations_user_id ON conversations(user_id);
CREATE INDEX idx_chat_messages_conversation_id ON chat_messages(conversation_id);
CREATE INDEX idx_documents_department ON documents(department);

-- Full-text search for documents
ALTER TABLE documents ADD COLUMN fts tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(filename, ''))) STORED;
CREATE INDEX idx_documents_fts ON documents USING GIN (fts);

-- Default settings
INSERT INTO settings (key, value) VALUES 
('system_prompt', 'You are an enterprise knowledge assistant. Answer based on the provided sources.'),
('temperature', '0.3'),
('max_tokens', '512'),
('top_k', '5'),
('citation_format', '[DocName, Page X]')
ON CONFLICT (key) DO NOTHING;

-- ============================================================
-- 002_rls_policies.sql
-- ============================================================

-- Enable RLS on all tables
ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE announcements ENABLE ROW LEVEL SECURITY;

-- Profiles: users read own profile; admins read all
CREATE POLICY "Users can read own profile" ON profiles FOR SELECT 
USING (auth.uid() = id);

CREATE POLICY "Admins can read all profiles" ON profiles FOR SELECT 
USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

-- Documents: employees read docs for their dept or 'All'; admins read/write all
CREATE POLICY "Employees can read department documents" ON documents FOR SELECT
USING (
    'All' = ANY(allowed_departments) OR 
    (SELECT department FROM profiles WHERE id = auth.uid()) = ANY(allowed_departments) OR
    EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin')
);

CREATE POLICY "Admins can insert documents" ON documents FOR INSERT
WITH CHECK (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

CREATE POLICY "Admins can update documents" ON documents FOR UPDATE
USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

CREATE POLICY "Admins can delete documents" ON documents FOR DELETE
USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

-- Conversations: users CRUD own conversations only
CREATE POLICY "Users can manage own conversations" ON conversations FOR ALL
USING (auth.uid() = user_id)
WITH CHECK (auth.uid() = user_id);

-- Chat Messages: users CRUD messages in own conversations
CREATE POLICY "Users can manage messages in own conversations" ON chat_messages FOR ALL
USING (EXISTS (SELECT 1 FROM conversations c WHERE c.id = chat_messages.conversation_id AND c.user_id = auth.uid()))
WITH CHECK (EXISTS (SELECT 1 FROM conversations c WHERE c.id = chat_messages.conversation_id AND c.user_id = auth.uid()));

-- Feedback: users create own feedback; admins read all
CREATE POLICY "Users can insert own feedback" ON feedback FOR INSERT
WITH CHECK (auth.uid() = user_id);

CREATE POLICY "Users can read own feedback" ON feedback FOR SELECT
USING (auth.uid() = user_id);

CREATE POLICY "Admins can read all feedback" ON feedback FOR SELECT
USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

-- Settings: everyone reads; only admins write
CREATE POLICY "Everyone can read settings" ON settings FOR SELECT
USING (true);

CREATE POLICY "Admins can manage settings" ON settings FOR ALL
USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'))
WITH CHECK (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

-- Announcements: everyone reads; only admins create/delete
CREATE POLICY "Everyone can read announcements" ON announcements FOR SELECT
USING (true);

CREATE POLICY "Admins can manage announcements" ON announcements FOR ALL
USING (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'))
WITH CHECK (EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

-- ============================================================
-- 003_triggers.sql
-- ============================================================

-- Function to handle new user signup
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER SET search_path = public
AS $$
BEGIN
  INSERT INTO public.profiles (id, display_name, role)
  VALUES (NEW.id, COALESCE(NEW.raw_user_meta_data->>'full_name', split_part(NEW.email, '@', 1)), 'employee');
  RETURN NEW;
END;
$$;

-- Trigger to call handle_new_user on auth.users insert
CREATE OR REPLACE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE PROCEDURE public.handle_new_user();

-- Function to auto update updated_at
CREATE OR REPLACE FUNCTION update_modified_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ language 'plpgsql';

-- Trigger for conversations
CREATE TRIGGER update_conversations_modtime
    BEFORE UPDATE ON conversations
    FOR EACH ROW EXECUTE PROCEDURE update_modified_column();

-- Storage bucket creation for documents
INSERT INTO storage.buckets (id, name, public) VALUES ('documents', 'documents', false)
ON CONFLICT (id) DO NOTHING;

-- Storage policies for documents bucket
CREATE POLICY "Users can read own department files" ON storage.objects FOR SELECT
USING (bucket_id = 'documents');

CREATE POLICY "Admins can upload files" ON storage.objects FOR INSERT
WITH CHECK (bucket_id = 'documents' AND EXISTS (SELECT 1 FROM profiles WHERE id = auth.uid() AND role = 'admin'));

-- ============================================================
-- 004_add_content_type.sql
-- ============================================================

-- Add content_type column to documents table
ALTER TABLE documents 
ADD COLUMN IF NOT EXISTS content_type TEXT DEFAULT 'text_only' 
CHECK (content_type IN ('text_only', 'images_only', 'combination'));

-- ============================================================
-- 005_departments_table.sql
-- ============================================================

-- Create departments table for dynamic department management
CREATE TABLE IF NOT EXISTS departments (
    id UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    color TEXT DEFAULT '#599692',
    description TEXT,
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Remove hardcoded CHECK constraint on profiles.department if it exists
ALTER TABLE profiles DROP CONSTRAINT IF EXISTS profiles_department_check;

-- Seed default departments
INSERT INTO departments (name, color) VALUES
    ('HR', '#f97316'),
    ('Engineering', '#3b82f6'),
    ('Finance', '#22c55e'),
    ('Legal', '#a855f7'),
    ('Operations', '#06b6d4')
ON CONFLICT (name) DO NOTHING;

-- ============================================================
-- 006_flexible_roles.sql
-- ============================================================

-- Drop hardcoded role check constraint on profiles to allow flexible roles
-- (e.g. employee, lecturer, student, staff, admin, etc.)
ALTER TABLE profiles DROP CONSTRAINT IF EXISTS profiles_role_check;

-- ============================================================
-- 007_allowed_roles_and_permissions.sql
-- ============================================================

-- Migration 007: Add allowed_roles to documents and create roles & permissions table

-- 1. Add allowed_roles to documents table
ALTER TABLE documents 
ADD COLUMN IF NOT EXISTS allowed_roles TEXT[] DEFAULT '{All}';

-- 2. Create roles and permissions table for custom role management
CREATE TABLE IF NOT EXISTS role_permissions (
    role_name TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT,
    can_upload BOOLEAN DEFAULT false,
    can_delete BOOLEAN DEFAULT false,
    can_manage_users BOOLEAN DEFAULT false,
    can_manage_departments BOOLEAN DEFAULT false,
    can_manage_settings BOOLEAN DEFAULT false,
    is_custom BOOLEAN DEFAULT false,
    color TEXT DEFAULT 'teal',
    created_at TIMESTAMPTZ DEFAULT now()
);

-- 3. Seed default roles and their permissions
INSERT INTO role_permissions (role_name, display_name, description, can_upload, can_delete, can_manage_users, can_manage_departments, can_manage_settings, is_custom, color)
VALUES
    ('admin', 'Administrator', 'Full institutional and administrative access', true, true, true, true, true, false, 'teal'),
    ('lecturer', 'Lecturer / Faculty', 'Academic faculty with document publishing rights', true, false, false, false, false, false, 'purple'),
    ('student', 'Student', 'Student access to learning materials and query assistant', false, false, false, false, false, false, 'blue'),
    ('employee', 'Employee / Staff', 'General institutional staff member', false, false, false, false, false, false, 'emerald'),
    ('staff', 'Support Staff', 'Departmental support staff with upload access', true, false, false, false, false, false, 'orange')
ON CONFLICT (role_name) DO NOTHING;

-- ============================================================
-- 008_metrics_log.sql
-- ============================================================

-- ============================================================
-- 008_metrics_log.sql
-- Stores one row per assistant message with all evaluation
-- metrics: IR retrieval scores + RAGAS generation scores +
-- system performance.
-- ============================================================

CREATE TABLE IF NOT EXISTS metrics_log (
    id                      UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    message_id              UUID REFERENCES chat_messages(id) ON DELETE CASCADE,
    user_id                 UUID REFERENCES auth.users(id),
    question                TEXT,

    -- ── Retrieval metrics (custom math from similarity scores) ──
    retrieved_chunk_count   INT     DEFAULT 0,
    candidate_count         INT     DEFAULT 0,
    relevance_threshold     FLOAT   DEFAULT 0.5,
    relevant_retrieved      INT     DEFAULT 0,
    precision_at_k          FLOAT,          -- relevant_retrieved / retrieved_chunk_count
    recall_at_k             FLOAT,          -- relevant_retrieved / total relevant in candidate pool
    mrr                     FLOAT,          -- 1 / rank of first relevant chunk
    hit_at_k                BOOLEAN DEFAULT false,  -- any chunk score >= threshold?

    -- ── RAGAS generation metrics (LLM-as-judge) ──
    faithfulness            FLOAT,          -- is answer grounded in context? 0–1
    answer_relevancy        FLOAT,          -- does answer address the question? 0–1
    context_precision       FLOAT,          -- are retrieved chunks relevant? 0–1
    context_relevancy       FLOAT,          -- is context on-topic? 0–1
    ragas_status            TEXT    DEFAULT 'pending',  -- pending | done | failed | not_installed

    -- ── System performance ──
    response_time_ms        INT     DEFAULT 0,
    had_error               BOOLEAN DEFAULT false,

    created_at              TIMESTAMPTZ DEFAULT now()
);

-- Indexes for fast dashboard queries
CREATE INDEX IF NOT EXISTS idx_metrics_log_created_at
    ON metrics_log(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_metrics_log_user_id
    ON metrics_log(user_id);

CREATE INDEX IF NOT EXISTS idx_metrics_log_message_id
    ON metrics_log(message_id);

-- RLS: backend uses the service_role key (bypasses RLS by default).
-- Enable RLS so direct client access is restricted.
ALTER TABLE metrics_log ENABLE ROW LEVEL SECURITY;

-- Admins can read all rows via direct client (e.g. Supabase Studio)
CREATE POLICY "Admins can read metrics_log"
    ON metrics_log FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM profiles
            WHERE profiles.id = auth.uid()
              AND profiles.role = 'admin'
        )
    );

-- ============================================================
-- 009_query_cache_and_events.sql
-- ============================================================

-- ============================================================
-- 009_query_cache_and_events.sql
-- 1. query_cache  : role/department-scoped answer cache with TTL
--                   and document-based invalidation.
-- 2. query_events : one row per /api/chat/ask request (cache hit/miss,
--                   latency, errors, role/department snapshot) used by
--                   the weekly digest. Written by the backend only.
-- ============================================================

-- ── 1. Answer cache ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS query_cache (
    cache_key            TEXT PRIMARY KEY,            -- sha256(version | access scope | normalized question)
    normalized_question  TEXT        NOT NULL,
    scope                TEXT        NOT NULL,        -- e.g. "role=student|dept=engineering|filter=all"
    answer               TEXT        NOT NULL,
    citations            JSONB       DEFAULT '[]',
    source_document_ids  TEXT[]      DEFAULT '{}',    -- documents cited by the answer (for invalidation)
    hit_count            INT         DEFAULT 0,
    created_at           TIMESTAMPTZ DEFAULT now(),
    expires_at           TIMESTAMPTZ NOT NULL,
    last_hit_at          TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_query_cache_expires_at
    ON query_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_query_cache_source_docs
    ON query_cache USING GIN (source_document_ids);

ALTER TABLE query_cache ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Admins can read query_cache"
    ON query_cache FOR SELECT
    TO authenticated
    USING (EXISTS (SELECT 1 FROM profiles WHERE profiles.id = auth.uid() AND profiles.role = 'admin'));

-- ── 2. Per-request query events ─────────────────────────────
CREATE TABLE IF NOT EXISTS query_events (
    id                 UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    message_id         UUID REFERENCES chat_messages(id) ON DELETE SET NULL,
    user_id            UUID,                 -- no FK: demo users are not in auth.users
    user_role          TEXT,                 -- snapshot at query time
    user_department    TEXT,                 -- snapshot at query time
    department_filter  TEXT,
    question           TEXT,                 -- admin-only; used for knowledge-gap analysis
    cache_hit          BOOLEAN DEFAULT false,
    latency_ms         INT     DEFAULT 0,
    had_error          BOOLEAN DEFAULT false,
    error_type         TEXT,                 -- coarse category, never raw error text
    source_count       INT     DEFAULT 0,
    low_confidence     BOOLEAN DEFAULT false,
    created_at         TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_query_events_created_at
    ON query_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_query_events_message_id
    ON query_events(message_id);

ALTER TABLE query_events ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Admins can read query_events"
    ON query_events FOR SELECT
    TO authenticated
    USING (EXISTS (SELECT 1 FROM profiles WHERE profiles.id = auth.uid() AND profiles.role = 'admin'));

-- ============================================================
-- 010_audit_events_and_doc_updated_at.sql
-- ============================================================

-- ============================================================
-- 010_audit_events_and_doc_updated_at.sql
-- 1. documents.updated_at : track document edits/reprocesses so
--                           stale-document (90-day) checks work.
-- 2. audit_events         : security & document lifecycle log
--                           (401 auth rejections, 403 access denied,
--                           uploads, updates, reprocesses, deletes).
-- ============================================================

-- ── 1. documents.updated_at + trigger ───────────────────────
ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT now();

UPDATE documents
    SET updated_at = created_at
    WHERE updated_at IS NULL;

DROP TRIGGER IF EXISTS update_documents_modtime ON documents;
CREATE TRIGGER update_documents_modtime
    BEFORE UPDATE ON documents
    FOR EACH ROW EXECUTE PROCEDURE update_modified_column();

-- ── 2. audit_events ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS audit_events (
    id            UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    event_type    TEXT NOT NULL CHECK (event_type IN (
                      'auth_rejected',
                      'access_denied',
                      'document_upload',
                      'document_update',
                      'document_reprocess',
                      'document_delete'
                  )),
    actor_id      UUID,                   -- no FK: demo users are not in auth.users
    actor_role    TEXT,
    actor_label   TEXT,                   -- display_name or email, for admin audit view only
    resource_type TEXT,                   -- 'auth' | 'endpoint' | 'document'
    resource_id   TEXT,
    resource_name TEXT,
    reason        TEXT,                   -- short safe code/label; never raw tokens or secrets
    created_at    TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_events_created_at
    ON audit_events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_events_event_type
    ON audit_events(event_type);

ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Admins can read audit_events"
    ON audit_events FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM profiles
            WHERE profiles.id = auth.uid()
              AND profiles.role = 'admin'
        )
    );

-- ============================================================
-- 011_reports.sql
-- ============================================================

-- ============================================================
-- 011_reports.sql
-- Stores generated weekly admin digest reports (metrics snapshot,
-- executive summary, HTML content, output paths, delivery status).
-- ============================================================

CREATE TABLE IF NOT EXISTS reports (
    id                UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    week_key          TEXT NOT NULL,
    period_start      TIMESTAMPTZ NOT NULL,
    period_end        TIMESTAMPTZ NOT NULL,
    period_label      TEXT,
    metrics_json      JSONB NOT NULL DEFAULT '{}',
    executive_summary TEXT,
    recommendations   JSONB DEFAULT '[]',
    summary_source    TEXT DEFAULT 'fallback' CHECK (summary_source IN ('gemini', 'fallback')),
    html_path         TEXT,
    pdf_path          TEXT,
    html_content      TEXT,
    email_status      TEXT DEFAULT 'skipped' CHECK (email_status IN ('sent', 'skipped', 'failed')),
    email_recipients  TEXT[] DEFAULT '{}',
    webhook_status    TEXT DEFAULT 'skipped' CHECK (webhook_status IN ('sent', 'skipped', 'failed')),
    created_at        TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_reports_week_key
    ON reports(week_key);
CREATE INDEX IF NOT EXISTS idx_reports_created_at
    ON reports(created_at DESC);

ALTER TABLE reports ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Admins can read reports"
    ON reports FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM profiles
            WHERE profiles.id = auth.uid()
              AND profiles.role = 'admin'
        )
    );

-- ============================================================
-- 012_job_runs.sql
-- ============================================================

-- ============================================================
-- 012_job_runs.sql
-- Tracks scheduled and manual execution of background digest
-- and alert jobs for observability and idempotency.
-- ============================================================

CREATE TABLE IF NOT EXISTS job_runs (
    id           UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    job_name     TEXT NOT NULL,
    run_key      TEXT NOT NULL,
    trigger_type TEXT DEFAULT 'scheduled' CHECK (trigger_type IN ('scheduled', 'manual')),
    status       TEXT NOT NULL CHECK (status IN ('running', 'completed', 'skipped', 'failed')),
    report_id    UUID REFERENCES reports(id) ON DELETE SET NULL,
    details      JSONB DEFAULT '{}',
    error        TEXT,
    started_at   TIMESTAMPTZ DEFAULT now(),
    finished_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_job_runs_job_key_status
    ON job_runs(job_name, run_key, status);
CREATE INDEX IF NOT EXISTS idx_job_runs_started_at
    ON job_runs(started_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_job_runs_completed_key
    ON job_runs(job_name, run_key)
    WHERE status = 'completed';

ALTER TABLE job_runs ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Admins can read job_runs"
    ON job_runs FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM profiles
            WHERE profiles.id = auth.uid()
              AND profiles.role = 'admin'
        )
    );

-- ============================================================
-- 013_query_events_tokens.sql
-- ============================================================

-- ============================================================
-- 013_query_events_tokens.sql
-- Adds LLM token usage and estimated USD cost tracking to
-- query_events so cost-per-query and cache savings are logged.
-- ============================================================

ALTER TABLE query_events
    ADD COLUMN IF NOT EXISTS tokens_in          INT DEFAULT 0,
    ADD COLUMN IF NOT EXISTS tokens_out         INT DEFAULT 0,
    ADD COLUMN IF NOT EXISTS estimated_cost_usd NUMERIC(10, 6) DEFAULT 0;
