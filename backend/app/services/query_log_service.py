"""Writes one `query_events` row per /api/chat/ask request.

Never raises: logging must not affect the user's request.
"""

import logging
from typing import Optional

logger = logging.getLogger(__name__)

TABLE = "query_events"


def classify_error(error: Optional[str]) -> Optional[str]:
    """Map a raw error string to a coarse category (raw text is never stored)."""
    if not error:
        return None
    e = str(error).lower()
    if "resource_exhausted" in e or "429" in e or "quota" in e or "rate" in e:
        return "rate_limit"
    if "timeout" in e or "timed out" in e or "deadline" in e:
        return "timeout"
    if "chroma" in e or "retriev" in e:
        return "retrieval_error"
    return "llm_error"


def log_query_event(
    supabase,
    *,
    user_id: Optional[str],
    user_role: Optional[str],
    user_department: Optional[str],
    department_filter: Optional[str],
    question: str,
    cache_hit: bool,
    latency_ms: int,
    had_error: bool,
    error_type: Optional[str] = None,
    source_count: int = 0,
    low_confidence: bool = False,
    message_id: Optional[str] = None,
    tokens_in: int = 0,
    tokens_out: int = 0,
    estimated_cost_usd: float = 0.0,
) -> None:
    row = {
        "message_id": message_id,
        "user_id": user_id,
        "user_role": user_role,
        "user_department": user_department,
        "department_filter": department_filter,
        "question": (question or "")[:500],
        "cache_hit": bool(cache_hit),
        "latency_ms": int(latency_ms or 0),
        "had_error": bool(had_error),
        "error_type": error_type,
        "source_count": int(source_count or 0),
        "low_confidence": bool(low_confidence),
        "tokens_in": int(tokens_in or 0),
        "tokens_out": int(tokens_out or 0),
        "estimated_cost_usd": round(float(estimated_cost_usd or 0.0), 6),
    }
    try:
        supabase.table(TABLE).insert(row).execute()
        logger.info(
            f"[QueryEvent] cache={'HIT' if cache_hit else 'MISS'} latency={row['latency_ms']}ms "
            f"error={row['had_error']} sources={row['source_count']}"
        )
    except Exception as e:
        logger.warning(f"[QueryEvent] failed to log query event: {e}")
