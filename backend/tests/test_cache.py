"""Tests for the answer cache: key scoping, TTL, invalidation, and /ask wiring."""

from datetime import datetime, timedelta, timezone

import pytest

from app.services.cache_service import (
    QueryCache,
    build_scope,
    extract_source_document_ids,
    is_low_confidence,
    make_cache_key,
    normalize_question,
    should_cache,
)
from app.services.rag_pipeline import is_chunk_permitted, matches_department_filter

SOURCES_A = [{"document_id": "doc-a", "title": "A", "snippet": "..."}]
SOURCES_AB = [{"document_id": "doc-a"}, {"document_id": "doc-b"}, {"document_id": "doc-a"}]


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


# ── Normalisation & key ─────────────────────────────────────────────────────

def test_normalize_question_lowercases_trims_and_collapses_whitespace():
    assert normalize_question("  What IS   the\tLeave\n Policy? ") == "what is the leave policy?"
    assert normalize_question(None) == ""


def test_same_question_variants_share_a_key():
    scope = build_scope("student", "Engineering")
    assert make_cache_key("What is the leave policy?", scope) == make_cache_key("  what is THE leave   policy? ", scope)


def test_key_differs_by_role_department_and_filter():
    q = "what is the leave policy?"
    keys = {
        make_cache_key(q, build_scope("student", "Engineering")),
        make_cache_key(q, build_scope("lecturer", "Engineering")),
        make_cache_key(q, build_scope("student", "HR")),
        make_cache_key(q, build_scope("student", "Engineering", "Finance")),
        make_cache_key(q, build_scope("admin", "Operations")),
    }
    assert len(keys) == 5


def test_all_admins_share_scope_and_filter_all_equals_none():
    assert build_scope("admin", "HR") == build_scope("ADMIN", "Finance", "Legal")
    assert build_scope("student", "Engineering", None) == build_scope("student", "Engineering", "All")


def test_extract_source_document_ids_dedupes_and_sorts():
    assert extract_source_document_ids(SOURCES_AB) == ["doc-a", "doc-b"]
    assert extract_source_document_ids([{"document_id": None}, {}]) == []


# ── Cacheability ────────────────────────────────────────────────────────────

def test_should_cache_rules():
    assert should_cache("Answer [A, Page 1]", SOURCES_A, had_error=False, has_history=False)
    assert not should_cache("Answer", SOURCES_A, had_error=True, has_history=False)
    assert not should_cache("Answer", SOURCES_A, had_error=False, has_history=True)
    assert not should_cache("Answer", [], had_error=False, has_history=False)
    assert not should_cache(
        "I don't have enough information to answer that based on the provided documents.",
        SOURCES_A, had_error=False, has_history=False,
    )


def test_is_low_confidence():
    assert is_low_confidence("anything", [])
    assert not is_low_confidence("The policy says 12 days.", SOURCES_A)


# ── Store: get / set / TTL / hit count ──────────────────────────────────────

def test_set_then_get_increments_hit_count(fake_db):
    cache = QueryCache(ttl_hours=24, enabled=True)
    key = make_cache_key("q", "role=admin")
    assert cache.get(fake_db, key) is None
    assert cache.set(fake_db, key, "Q", "role=admin", "answer", SOURCES_AB)

    row = cache.get(fake_db, key)
    assert row["answer"] == "answer"
    assert row["source_document_ids"] == ["doc-a", "doc-b"]
    cache.get(fake_db, key)
    assert fake_db.tables["query_cache"][0]["hit_count"] == 2


def test_entry_expires_after_ttl(fake_db):
    clock = Clock()
    cache = QueryCache(ttl_hours=2, enabled=True, now_fn=clock)
    cache.set(fake_db, "k", "Q", "s", "answer", SOURCES_A)

    clock.now += timedelta(hours=1, minutes=59)
    assert cache.get(fake_db, "k") is not None
    clock.now += timedelta(minutes=2)
    assert cache.get(fake_db, "k") is None


def test_ttl_defaults_to_settings_value():
    assert QueryCache().ttl_hours == 24.0


def test_purge_expired_removes_only_expired(fake_db):
    clock = Clock()
    cache = QueryCache(ttl_hours=1, enabled=True, now_fn=clock)
    cache.set(fake_db, "old", "Q1", "s", "a", SOURCES_A)
    clock.now += timedelta(hours=2)
    cache.set(fake_db, "new", "Q2", "s", "a", SOURCES_A)
    assert cache.purge_expired(fake_db) == 1
    assert [r["cache_key"] for r in fake_db.tables["query_cache"]] == ["new"]


def test_disabled_cache_is_a_no_op(fake_db):
    cache = QueryCache(enabled=False)
    assert not cache.set(fake_db, "k", "Q", "s", "a", SOURCES_A)
    assert cache.get(fake_db, "k") is None


def test_db_errors_fail_open():
    class Broken:
        def table(self, name):
            raise RuntimeError("db down")

    cache = QueryCache(enabled=True)
    assert cache.get(Broken(), "k") is None
    assert cache.set(Broken(), "k", "Q", "s", "a", SOURCES_A) is False
    assert cache.invalidate_document(Broken(), "doc-a") == 0


# ── Invalidation ────────────────────────────────────────────────────────────

def test_invalidate_document_removes_only_entries_citing_it(fake_db):
    cache = QueryCache(enabled=True)
    cache.set(fake_db, "k1", "Q1", "s", "a", [{"document_id": "doc-a"}])
    cache.set(fake_db, "k2", "Q2", "s", "a", [{"document_id": "doc-a"}, {"document_id": "doc-b"}])
    cache.set(fake_db, "k3", "Q3", "s", "a", [{"document_id": "doc-c"}])

    assert cache.invalidate_document(fake_db, "doc-a") == 2
    assert [r["cache_key"] for r in fake_db.tables["query_cache"]] == ["k3"]


# ── RBAC helpers used by the pipeline (scope must match what is cached) ─────

@pytest.mark.parametrize("meta,role,dept,expected", [
    ({"allowed_roles": "All", "allowed_departments": "All", "department": "HR"}, "student", "Engineering", True),
    ({"allowed_roles": "All", "allowed_departments": "HR", "department": "HR"}, "student", "Engineering", False),
    ({"allowed_roles": "All", "allowed_departments": "HR", "department": "HR"}, "employee", "HR", True),
    ({"allowed_roles": "lecturer", "allowed_departments": "All"}, "student", "Engineering", False),
    ({"allowed_roles": "lecturer,staff", "allowed_departments": "All"}, "staff", None, True),
    ({"allowed_roles": "lecturer", "allowed_departments": "HR"}, "admin", None, True),
    # stale is_public flag must not grant access
    ({"allowed_departments": "Finance", "department": "Finance", "is_public": True}, "employee", "HR", False),
    ({"allowed_departments": "Finance", "department": "General"}, "employee", "HR", True),
    ({"allowed_departments": "Finance", "department": "Finance"}, "employee", None, False),
])
def test_is_chunk_permitted(meta, role, dept, expected):
    assert is_chunk_permitted(meta, role, dept) is expected


def test_department_filter_narrows_but_keeps_org_wide_docs():
    assert matches_department_filter({"department": "HR"}, None)
    assert matches_department_filter({"department": "HR", "allowed_departments": "HR"}, "HR")
    assert not matches_department_filter({"department": "Finance", "allowed_departments": "Finance"}, "HR")
    assert matches_department_filter({"department": "General", "allowed_departments": "All"}, "HR")


# ── /api/chat/ask integration (cache hit/miss + query_events logging) ───────

@pytest.fixture
def client(fake_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.dependencies import get_supabase_client
    from app.routers import chat as chat_router

    calls = {"rag": 0}

    def fake_ask(**kwargs):
        calls["rag"] += 1
        calls["last_kwargs"] = kwargs
        return {
            "answer": "Employees get 12 days of leave [Leave Policy, Page 1]",
            "sources": [{"document_id": "doc-leave", "title": "Leave Policy", "page": 1, "snippet": "12 days"}],
            "response_time_ms": 1500,
            "usage": {"tokens_in": 200, "tokens_out": 50, "estimated_cost_usd": 0.00003},
            "_metrics_data": {"candidate_docs_with_scores": [], "retrieved_docs_with_scores": []},
        }

    monkeypatch.setattr(chat_router.rag_pipeline, "ask", fake_ask)
    monkeypatch.setattr(chat_router.metrics_service, "compute_and_save", lambda **kw: None)
    app.dependency_overrides[get_supabase_client] = lambda: fake_db
    yield TestClient(app), calls
    app.dependency_overrides.clear()


def _ask(tc, token, question, **extra):
    return tc.post("/api/chat/ask", json={"question": question, **extra},
                   headers={"Authorization": f"Bearer {token}"})


def test_ask_miss_then_hit_logs_events(client, fake_db):
    tc, calls = client
    r1 = _ask(tc, "demo-token-student", "What is the leave policy?")
    r2 = _ask(tc, "demo-token-student", "  what is the LEAVE policy?  ")
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["cached"] is False and r2.json()["cached"] is True
    assert r2.json()["answer"] == r1.json()["answer"]
    assert calls["rag"] == 1  # second request avoided the LLM

    # pipeline receives the user's real department, not the "All" bypass
    assert calls["last_kwargs"]["user_department"] == "Engineering"
    assert calls["last_kwargs"]["department_filter"] is None

    events = fake_db.tables["query_events"]
    assert [e["cache_hit"] for e in events] == [False, True]
    assert all(e["user_role"] == "student" and e["source_count"] == 1 for e in events)
    assert events[0]["tokens_in"] == 200 and events[0]["tokens_out"] == 50 and events[0]["estimated_cost_usd"] == 0.00003
    assert events[1]["tokens_in"] == 0 and events[1]["tokens_out"] == 0 and events[1]["estimated_cost_usd"] == 0.0


def test_cached_answer_not_shared_across_roles(client):
    tc, calls = client
    _ask(tc, "demo-token-student", "What is the leave policy?")
    r = _ask(tc, "demo-token-lecturer", "What is the leave policy?")
    assert r.json()["cached"] is False
    assert calls["rag"] == 2


def test_follow_up_questions_bypass_cache(client):
    tc, calls = client
    first = _ask(tc, "demo-token-student", "What is the leave policy?").json()
    # same question again inside the same conversation (history present) -> not served from cache
    r = _ask(tc, "demo-token-student", "What is the leave policy?", conversation_id=first["conversation_id"])
    assert r.json()["cached"] is False
    assert calls["rag"] == 2


def test_document_delete_invalidates_cache(client, fake_db):
    tc, calls = client
    from app.services.cache_service import query_cache

    _ask(tc, "demo-token-student", "What is the leave policy?")
    assert len(fake_db.tables["query_cache"]) == 1
    query_cache.invalidate_document(fake_db, "doc-leave")
    r = _ask(tc, "demo-token-student", "What is the leave policy?")
    assert r.json()["cached"] is False
    assert calls["rag"] == 2


def test_rag_error_is_logged_and_not_cached(client, fake_db, monkeypatch):
    tc, _ = client
    from app.routers import chat as chat_router

    monkeypatch.setattr(chat_router.rag_pipeline, "ask", lambda **kw: {
        "answer": "An error occurred", "sources": [], "error": "429 RESOURCE_EXHAUSTED", "response_time_ms": 10,
    })
    r = _ask(tc, "demo-token-student", "anything")
    assert r.status_code == 200
    assert "query_cache" not in fake_db.tables or not fake_db.tables["query_cache"]
    ev = fake_db.tables["query_events"][-1]
    assert ev["had_error"] is True and ev["error_type"] == "rate_limit" and ev["low_confidence"] is False
