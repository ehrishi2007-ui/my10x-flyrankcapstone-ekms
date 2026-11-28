"""The core RAG pipeline using LangChain and Google Gemini."""

import re
import time
import logging
from typing import List, Dict, Any, Optional

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import settings
from app.services.chroma_service import chroma_service

logger = logging.getLogger(__name__)

DEFAULT_SYSTEM_PROMPT = """You are a helpful, professional enterprise knowledge assistant.
Use ONLY the provided context documents to answer the user's question accurately.
If the context does not contain sufficient information to answer, say "I don't have enough information to answer that based on the provided documents."
Do not extrapolate or use outside knowledge.
Always cite your sources using the format [Document Name, Page X] when referencing facts.
Keep your answers clear, concise, structured, and professional. Avoid unnecessary wordiness."""

_PUBLIC_DEPARTMENTS = ("All", "General")
# Public Gemini Flash-Lite pricing reference (USD per 1M tokens)
_INPUT_COST_PER_1M = 0.075
_OUTPUT_COST_PER_1M = 0.30


def _extract_token_usage(response) -> Dict[str, Any]:
    """Extract input/output tokens from LangChain AIMessage and estimate USD cost."""
    meta = getattr(response, "usage_metadata", None)
    if not meta and hasattr(response, "response_metadata"):
        meta = (response.response_metadata or {}).get("usage_metadata")
    meta = meta or {}
    tokens_in = int(meta.get("input_tokens") or meta.get("prompt_token_count") or 0)
    tokens_out = int(meta.get("output_tokens") or meta.get("candidates_token_count") or 0)
    est_cost = round((tokens_in * _INPUT_COST_PER_1M + tokens_out * _OUTPUT_COST_PER_1M) / 1_000_000, 6)
    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "estimated_cost_usd": est_cost,
    }


def _as_list(value) -> List[str]:
    """Chroma stores list metadata as comma-separated strings; normalise to a list."""
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


def is_chunk_permitted(meta: Dict[str, Any], user_role: Optional[str], user_department: Optional[str]) -> bool:
    """Role + department access check for a retrieved chunk.

    Mirrors the rule used by GET /documents/{id}/file, so the chat assistant can
    never cite a document the user could not open directly. The stored
    `is_public` flag is intentionally not trusted (legacy syncs set it to True
    for every chunk); it is recomputed from department metadata instead.
    """
    if user_role == "admin":
        return True

    allowed_roles = _as_list(meta.get("allowed_roles", "All"))
    if allowed_roles and "All" not in allowed_roles and user_role not in allowed_roles:
        return False

    doc_dept = meta.get("department") or "All"
    allowed_depts = _as_list(meta.get("allowed_departments", "All"))
    if not allowed_depts:
        return True
    if any(d in allowed_depts for d in _PUBLIC_DEPARTMENTS) or doc_dept in _PUBLIC_DEPARTMENTS:
        return True
    if user_department and (user_department in allowed_depts or user_department == doc_dept):
        return True
    return False


def matches_department_filter(meta: Dict[str, Any], department_filter: Optional[str]) -> bool:
    """Optional UI filter: keep the chosen department's documents plus org-wide ones."""
    if not department_filter or department_filter == "All":
        return True
    doc_dept = meta.get("department") or "All"
    allowed_depts = _as_list(meta.get("allowed_departments", "All"))
    return doc_dept == department_filter or department_filter in allowed_depts or doc_dept in _PUBLIC_DEPARTMENTS


class RAGPipeline:
    def __init__(self):
        self._cached_ai_settings: Optional[Dict[str, Any]] = None
        self._settings_cache_time: float = 0.0
        self._settings_ttl: float = 300.0  # Cache settings for 5 minutes to avoid DB round-trips
        # Answer caching lives in app.services.cache_service (DB-backed, access-scoped,
        # invalidated on document changes). The pipeline itself is stateless per query.

    def get_ai_settings(self, supabase_client, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetch AI settings with in-memory caching to eliminate per-request DB round-trips."""
        now = time.time()
        if not force_refresh and self._cached_ai_settings and (now - self._settings_cache_time < self._settings_ttl):
            return dict(self._cached_ai_settings)

        ai_settings = {
            "system_prompt": DEFAULT_SYSTEM_PROMPT,
            "temperature": settings.DEFAULT_TEMPERATURE,
            "max_tokens": 1024,
            "top_k": settings.TOP_K_RESULTS,
            "model_name": settings.GEMINI_MODEL
        }
        try:
            response = supabase_client.table('settings').select('*').execute()
            if response.data:
                settings_map = {item['key']: item['value'] for item in response.data}
                if "system_prompt" in settings_map and settings_map["system_prompt"]:
                    ai_settings["system_prompt"] = settings_map["system_prompt"]
                if "temperature" in settings_map and settings_map["temperature"]:
                    ai_settings["temperature"] = float(settings_map["temperature"])
                if "max_tokens" in settings_map and settings_map["max_tokens"]:
                    ai_settings["max_tokens"] = min(int(settings_map["max_tokens"]), 2048)
                if "top_k" in settings_map and settings_map["top_k"]:
                    ai_settings["top_k"] = int(settings_map["top_k"])
                if "model_name" in settings_map and settings_map["model_name"]:
                    ai_settings["model_name"] = settings_map["model_name"]

            self._cached_ai_settings = dict(ai_settings)
            self._settings_cache_time = now
        except Exception as e:
            logger.warning(f"Could not fetch AI settings from database, using defaults: {e}")

        return ai_settings

    def format_context(self, docs) -> str:
        """Format retrieved LangChain Document objects into a prompt context string."""
        if not docs:
            return "No relevant documents found."
        
        context_blocks = []
        for i, doc in enumerate(docs):
            doc_title = doc.metadata.get("title", doc.metadata.get("document_name", "Document"))
            page_num = doc.metadata.get("page", doc.metadata.get("page_number", 1))
            context_blocks.append(f"--- SOURCE {i+1}: {doc_title} (Page {page_num}) ---\n{doc.page_content}")
        return "\n\n".join(context_blocks)

    def ask(
        self,
        question: str,
        conversation_history: List[Dict[str, str]],
        user_department: str,
        supabase_client,
        user_role: str = "employee",
        department_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute the LangChain RAG pipeline.

        user_department   -- the requesting user's own department (used for access control).
        department_filter -- optional department the user chose to focus on (narrows results only).
        """
        start_time = time.time()

        try:
            # 1. Fetch AI & RAG settings
            ai_settings = self.get_ai_settings(supabase_client)
            
            # 2. Retrieve relevant candidates using LangChain Chroma (with scores for metrics)
            # Retrieve enough candidates to apply accurate permission filtering & deduplication
            target_top_k = int(ai_settings.get("top_k", 5))
            candidate_k = max(target_top_k * 5, 25)
            logger.info(f"Retrieving top {candidate_k} candidates for user_role '{user_role}', user_dept '{user_department}' with model {ai_settings['model_name']} for question: '{question}'")
            # Use hybrid scored search (Dense + BM25) so similarity scores are available for IR metrics
            candidate_docs_with_scores = chroma_service.similarity_search_hybrid_with_relevance_scores(
                query=question,
                k=candidate_k,
                alpha=0.65
            )
            
            # 3. Apply RBAC (Department + Role) filtering in Python & cross-document deduplication
            retrieved_docs = []
            retrieved_docs_with_scores = []   # Post-RBAC docs with their scores (for metrics)
            seen_signatures = set()
            for doc, score in candidate_docs_with_scores:
                meta = doc.metadata or {}

                # RBAC: role + department access, then the optional user-chosen department filter
                if not is_chunk_permitted(meta, user_role, user_department):
                    continue
                if not matches_department_filter(meta, department_filter):
                    continue

                # Relevance score threshold: reject trailing low-relevance noise chunks (score < 0.48)
                if score < 0.48 and len(retrieved_docs) >= 1:
                    continue

                # Cross-document deduplication (prevents duplicate documents from monopolizing top-k)
                cleaned = re.sub(r'\[.*?\]\(.*?\)|!\[.*?\]\(.*?\)|[^a-zA-Z0-9]', '', doc.page_content.lower())
                signature = cleaned[:80]
                if signature and signature in seen_signatures:
                    continue
                if signature:
                    seen_signatures.add(signature)

                retrieved_docs.append(doc)
                retrieved_docs_with_scores.append((doc, score))   # Track score alongside doc
                        
                if len(retrieved_docs) >= target_top_k:
                    break
            
            # 4. Extract structured sources for the frontend
            sources = []
            seen_sources = set()
            for doc in retrieved_docs:
                doc_title = doc.metadata.get("title", doc.metadata.get("document_name", "Document"))
                page_num = doc.metadata.get("page", doc.metadata.get("page_number", 1))
                doc_id = doc.metadata.get("document_id")
                
                dedup_key = f"{doc_title}_{page_num}_{doc.page_content[:40]}"
                if dedup_key not in seen_sources:
                    seen_sources.add(dedup_key)
                    sources.append({
                        "title": doc_title,
                        "document_title": doc_title,
                        "document_id": str(doc_id) if doc_id else None,
                        "page": page_num,
                        "page_number": page_num,
                        "snippet": doc.page_content,
                        "chunk_text": doc.page_content
                    })

            # 5. Format formatted context & conversation history
            formatted_context = self.format_context(retrieved_docs)
            
            history_messages = []
            if conversation_history:
                for msg in conversation_history[-6:]:
                    if msg.get("role") == "user":
                        history_messages.append(HumanMessage(content=msg.get("content", "")))
                    elif msg.get("role") == "assistant":
                        history_messages.append(AIMessage(content=msg.get("content", "")))

            # 6. Compose LangChain Prompt Template
            prompt_template = ChatPromptTemplate.from_messages([
                SystemMessage(content=ai_settings["system_prompt"]),
                ("system", "--- RETRIEVED CONTEXT ---\n{context}\n--- END CONTEXT ---"),
                MessagesPlaceholder("chat_history"),
                ("human", "{question}")
            ])

            # 7. Model fallback list with rapid failover (max_retries=1, timeout=10s)
            primary_model = ai_settings.get("model_name") or settings.GEMINI_MODEL
            candidate_models = []
            for m in [primary_model, "gemini-2.5-flash", "gemini-flash-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash"]:
                if m and m not in candidate_models:
                    candidate_models.append(m)

            response = None
            last_err = None

            for model_to_use in candidate_models:
                try:
                    logger.info(f"Invoking Gemini model: {model_to_use}")
                    llm = ChatGoogleGenerativeAI(
                        model=model_to_use,
                        google_api_key=settings.GEMINI_API_KEY,
                        temperature=ai_settings["temperature"],
                        max_tokens=ai_settings["max_tokens"],
                        max_retries=1,
                        timeout=10.0
                    )
                    chain = prompt_template | llm
                    response = chain.invoke({
                        "context": formatted_context,
                        "chat_history": history_messages,
                        "question": question
                    })
                    if response and response.content:
                        break
                except Exception as model_err:
                    logger.warning(f"Model {model_to_use} failed ({model_err}). Trying fallback model...")
                    last_err = model_err

            if not response or not response.content:
                raise last_err or RuntimeError("All Gemini models failed to generate response")
            
            raw_content = response.content
            if isinstance(raw_content, str):
                answer_text = raw_content
            elif isinstance(raw_content, dict):
                answer_text = raw_content.get("text", str(raw_content))
            elif isinstance(raw_content, list):
                parts = []
                for part in raw_content:
                    if isinstance(part, dict) and "text" in part:
                        parts.append(part["text"])
                    elif isinstance(part, str):
                        parts.append(part)
                    else:
                        parts.append(str(part))
                answer_text = "\n".join(parts)
            else:
                answer_text = str(raw_content)
                
            response_time_ms = int((time.time() - start_time) * 1000)
            usage = _extract_token_usage(response)
            logger.info(
                f"LangChain RAG pipeline finished in {response_time_ms}ms with {len(sources)} sources "
                f"(tokens={usage['tokens_in']}+{usage['tokens_out']}, est_cost=${usage['estimated_cost_usd']:.6f})."
            )

            return {
                "answer": answer_text,
                "sources": sources,
                "response_time_ms": response_time_ms,
                "usage": usage,
                "_metrics_data": {
                    "candidate_docs_with_scores": candidate_docs_with_scores,
                    "retrieved_docs_with_scores": retrieved_docs_with_scores,
                },
            }
            
        except Exception as e:
            logger.error(f"Error in LangChain RAG pipeline: {e}", exc_info=True)
            response_time_ms = int((time.time() - start_time) * 1000)
            return {
                "answer": "An error occurred while trying to process your request. Please try again later.",
                "sources": [],
                "error": str(e),
                "response_time_ms": response_time_ms
            }

# Singleton instance
rag_pipeline = RAGPipeline()

