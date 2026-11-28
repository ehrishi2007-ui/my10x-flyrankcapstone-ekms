-- ============================================================
-- 013_query_events_tokens.sql
-- Adds LLM token usage and estimated USD cost tracking to
-- query_events so cost-per-query and cache savings are logged.
-- ============================================================

ALTER TABLE query_events
    ADD COLUMN IF NOT EXISTS tokens_in          INT DEFAULT 0,
    ADD COLUMN IF NOT EXISTS tokens_out         INT DEFAULT 0,
    ADD COLUMN IF NOT EXISTS estimated_cost_usd NUMERIC(10, 6) DEFAULT 0;
