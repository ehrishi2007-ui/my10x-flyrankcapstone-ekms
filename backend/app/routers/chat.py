import logging
import time
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from pydantic import BaseModel

from app.config import settings
from app.middleware.auth import get_current_user
from app.dependencies import get_supabase_client
from app.models.schemas import (
    ChatRequest, ChatResponse, ConversationSummary,
    ConversationDetail, ConversationRename, MessageResponse,
    EmployeeDashboard
)
from app.services.rag_pipeline import rag_pipeline
from app.services import metrics_service
from app.services.cache_service import (
    query_cache, build_scope, make_cache_key, should_cache, is_low_confidence,
)
from app.services.query_log_service import log_query_event, classify_error

router = APIRouter(tags=["Chat"])
logger = logging.getLogger(__name__)

@router.post("/ask", response_model=ChatResponse)
async def ask_question(
    request: ChatRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """Ask a question to the RAG pipeline (with access-scoped answer cache)."""
    started = time.perf_counter()
    user_id = str(current_user["id"])
    user_role = current_user.get("role", "employee")
    user_dept = current_user.get("department")
    dept_filter = request.department if request.department and request.department != "All" else None
    try:
        conversation_id = request.conversation_id
        
        # If no conversation_id, create a new one
        if not conversation_id:
            conv_resp = supabase.table("conversations").insert({
                "user_id": user_id,
                "title": request.question[:50] + "..." if len(request.question) > 50 else request.question
            }).execute()
            
            if not conv_resp.data:
                raise HTTPException(status_code=500, detail="Failed to create conversation")
            conversation_id = conv_resp.data[0]["id"]
            
        # Fetch conversation history (last 10 messages)
        history_resp = supabase.table("chat_messages").select("*").eq("conversation_id", conversation_id).order("created_at", desc=True).limit(10).execute()
        history = history_resp.data[::-1] if history_resp.data else [] # reverse to chronological

        # Answer cache: key = normalized question + the user's access scope.
        # Follow-up questions (with history) are context-dependent and never cached.
        scope = build_scope(user_role, user_dept, dept_filter)
        cache_key = make_cache_key(request.question, scope)
        answer_started = time.perf_counter()
        cached = query_cache.get(supabase, cache_key) if not history else None

        if cached:
            answer_text = cached.get("answer", "")
            sources = cached.get("citations") or []
            had_error = False
            error_type = None
            metrics_data = {}
            usage = {"tokens_in": 0, "tokens_out": 0, "estimated_cost_usd": 0.0}
            response_time_ms = int((time.perf_counter() - answer_started) * 1000)
        else:
            rag_result = rag_pipeline.ask(
                question=request.question,
                conversation_history=history,
                user_department=user_dept,
                supabase_client=supabase,
                user_role=user_role,
                department_filter=dept_filter,
            )
            answer_text = rag_result.get("answer", "")
            sources = rag_result.get("sources", [])
            response_time_ms = rag_result.get("response_time_ms", 0)
            had_error = bool(rag_result.get("error"))
            error_type = classify_error(rag_result.get("error"))
            usage = rag_result.get("usage") or {"tokens_in": 0, "tokens_out": 0, "estimated_cost_usd": 0.0}
            # Extract metrics data (internal, not returned to user)
            metrics_data = rag_result.get("_metrics_data", {})

            if should_cache(answer_text, sources, had_error, has_history=bool(history)):
                query_cache.set(supabase, cache_key, request.question, scope, answer_text, sources)

        answer_latency_ms = int((time.perf_counter() - answer_started) * 1000)
        
        # Store user message
        supabase.table("chat_messages").insert({
            "conversation_id": str(conversation_id),
            "role": "user",
            "content": request.question
        }).execute()
        
        # Store assistant message
        msg_resp = supabase.table("chat_messages").insert({
            "conversation_id": str(conversation_id),
            "role": "assistant",
            "content": answer_text,
            "sources": sources,
            "response_time_ms": response_time_ms
        }).execute()
        
        # Update conversation updated_at
        supabase.table("conversations").update({"updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", str(conversation_id)).execute()
        
        message_id = msg_resp.data[0]["id"] if msg_resp.data else None

        # Per-request event (cache hit/miss, latency, errors) for ops reporting
        background_tasks.add_task(
            log_query_event,
            supabase,
            user_id=user_id,
            user_role=user_role,
            user_department=user_dept,
            department_filter=dept_filter,
            question=request.question,
            cache_hit=bool(cached),
            latency_ms=answer_latency_ms,
            had_error=had_error,
            error_type=error_type,
            source_count=len(sources),
            low_confidence=(not had_error) and is_low_confidence(answer_text, sources),
            message_id=str(message_id) if message_id else None,
            tokens_in=usage.get("tokens_in", 0),
            tokens_out=usage.get("tokens_out", 0),
            estimated_cost_usd=usage.get("estimated_cost_usd", 0.0),
        )

        # Fire metrics computation as a background task (zero latency impact on user).
        # Skipped for cache hits: the answer was already evaluated when first generated.
        if metrics_data:
            background_tasks.add_task(
                metrics_service.compute_and_save,
                message_id=str(message_id) if message_id else None,
                user_id=user_id,
                question=request.question,
                answer=answer_text,
                candidate_docs_with_scores=metrics_data.get("candidate_docs_with_scores", []),
                retrieved_docs_with_scores=metrics_data.get("retrieved_docs_with_scores", []),
                response_time_ms=response_time_ms,
                had_error=had_error,
                supabase_client=supabase,
            )
        
        return ChatResponse(
            conversation_id=conversation_id,
            message_id=message_id,
            answer=answer_text,
            sources=sources,
            response_time_ms=response_time_ms,
            cached=bool(cached),
        )
    except Exception as e:
        logger.error(f"Error in ask: {str(e)}")
        log_query_event(
            supabase,
            user_id=user_id,
            user_role=user_role,
            user_department=user_dept,
            department_filter=dept_filter,
            question=request.question,
            cache_hit=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            had_error=True,
            error_type="server_error",
        )
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="An error occurred while processing the request.")


@router.get("/conversations", response_model=List[ConversationSummary])
async def list_conversations(
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """List user's conversations."""
    try:
        resp = supabase.table("conversations").select("*, chat_messages(count)").eq("user_id", str(current_user["id"])).order("updated_at", desc=True).execute()
        
        results = []
        for conv in resp.data:
            cm = conv.get("chat_messages")
            if isinstance(cm, list) and len(cm) > 0 and isinstance(cm[0], dict) and "count" in cm[0]:
                message_count = cm[0]["count"]
            elif isinstance(cm, list):
                message_count = len(cm)
            else:
                message_count = 0

            results.append(ConversationSummary(
                id=conv["id"],
                title=conv["title"],
                created_at=conv["created_at"],
                updated_at=conv["updated_at"],
                is_bookmarked=conv.get("is_bookmarked", False),
                message_count=message_count
            ))
        return results
    except Exception as e:
        logger.error(f"Error in list_conversations: {str(e)}")
        if settings.ENVIRONMENT == "development":
            return []
        raise HTTPException(status_code=500, detail="Failed to fetch conversations")

@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """Get conversation details with all messages."""
    try:
        conv_resp = supabase.table("conversations").select("*").eq("id", conversation_id).eq("user_id", current_user["id"]).execute()
        if not conv_resp.data:
            raise HTTPException(status_code=404, detail="Conversation not found")
        
        msg_resp = supabase.table("chat_messages").select("*").eq("conversation_id", conversation_id).order("created_at", desc=False).execute()
        
        return ConversationDetail(
            id=conv_resp.data[0]["id"],
            title=conv_resp.data[0]["title"],
            created_at=conv_resp.data[0]["created_at"],
            updated_at=conv_resp.data[0]["updated_at"],
            is_bookmarked=conv_resp.data[0].get("is_bookmarked", False),
            messages=msg_resp.data
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in get_conversation: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to fetch conversation")

@router.put("/conversations/{conversation_id}/rename", response_model=MessageResponse)
async def rename_conversation(
    conversation_id: str,
    rename_data: ConversationRename,
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """Rename a conversation."""
    try:
        # Check ownership
        conv_resp = supabase.table("conversations").select("id").eq("id", conversation_id).eq("user_id", current_user["id"]).execute()
        if not conv_resp.data:
            raise HTTPException(status_code=404, detail="Conversation not found")
            
        supabase.table("conversations").update({"title": rename_data.title}).eq("id", conversation_id).execute()
        return MessageResponse(message="Conversation renamed successfully", success=True)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error renaming conversation: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to rename conversation")

@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """Delete a conversation."""
    try:
        # Check ownership
        conv_resp = supabase.table("conversations").select("id").eq("id", conversation_id).eq("user_id", current_user["id"]).execute()
        if not conv_resp.data:
            raise HTTPException(status_code=404, detail="Conversation not found")
            
        supabase.table("conversations").delete().eq("id", conversation_id).execute()
        return MessageResponse(message="Conversation deleted", success=True)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting conversation: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to delete conversation")

@router.post("/conversations/{conversation_id}/bookmark")
async def toggle_bookmark(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """Toggle bookmark state of a conversation."""
    try:
        conv_resp = supabase.table("conversations").select("is_bookmarked").eq("id", conversation_id).eq("user_id", current_user["id"]).execute()
        if not conv_resp.data:
            raise HTTPException(status_code=404, detail="Conversation not found")
            
        current_state = conv_resp.data[0].get("is_bookmarked", False)
        new_state = not current_state
        
        supabase.table("conversations").update({"is_bookmarked": new_state}).eq("id", conversation_id).execute()
        return {"is_bookmarked": new_state}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error toggling bookmark: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to toggle bookmark")

@router.get("/dashboard", response_model=EmployeeDashboard)
async def get_dashboard(
    current_user: dict = Depends(get_current_user),
    supabase = Depends(get_supabase_client)
):
    """Get employee dashboard data."""
    try:
        user_id = current_user["id"]
        department = current_user.get("department")
        
        # Recent chats
        recent_chats_resp = supabase.table("conversations").select("*").eq("user_id", user_id).order("updated_at", desc=True).limit(5).execute()
        
        # Bookmarked chats
        bookmarked_chats_resp = supabase.table("conversations").select("*").eq("user_id", user_id).eq("is_bookmarked", True).execute()
        
        # Announcements
        announcements_resp = supabase.table("announcements").select("*").order("created_at", desc=True).execute()
        
        # Recent documents
        if department and current_user.get("role") != "admin":
            doc_query = supabase.table("documents").select("*").overlaps("allowed_departments", [department, "All"])
        else:
            doc_query = supabase.table("documents").select("*")
            
        recent_docs_resp = doc_query.order("created_at", desc=True).limit(5).execute()
        
        return EmployeeDashboard(
            recent_chats=recent_chats_resp.data,
            recent_documents=recent_docs_resp.data,
            bookmarked_chats=bookmarked_chats_resp.data,
            announcements=announcements_resp.data
        )
    except Exception as e:
        logger.error(f"Error in dashboard: {str(e)}")
        if settings.ENVIRONMENT == "development":
            return EmployeeDashboard(
                recent_chats=[],
                recent_documents=[],
                bookmarked_chats=[],
                announcements=[]
            )
        raise HTTPException(status_code=500, detail="Failed to load dashboard")
