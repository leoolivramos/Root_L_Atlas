"""
api/app/interfaces/http/ai_router.py
====================================
Endpoints `/api/v1/ai/*` do Atlas Intelligence (EP-11 / MVP-016 / MVP-017 / MVP-018):
- GET  /api/v1/ai/tools
- POST /api/v1/ai/conversations
- GET  /api/v1/ai/conversations/{conversation_id}
- POST /api/v1/ai/conversations/{conversation_id}/messages
- POST /api/v1/ai/conversations/{conversation_id}/messages/{message_id}/feedback
- GET  /api/v1/ai/usage
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import ORJSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from app.application.intelligence.agent_service import AtlasIntelligenceService
from app.application.intelligence.tool_registry import AtlasToolRegistry
from app.infrastructure.contracts_loader import (
    load_ai_tool_contracts,
    resolve_contracts_dir,
)
from app.infrastructure.intelligence.doc_rag import DocumentKnowledgeBase
from app.infrastructure.metrics import metrics_registry
from app.infrastructure.observability import get_correlation_id
from app.infrastructure.openai.responses_client import OpenAIResponsesClient
from app.infrastructure.security import Role, require_role
from config import settings
from database import get_connection

router = APIRouter(prefix="/ai", tags=["ai"])

# Singleton lazy do serviço (pode ser substituído em testes via `set_ai_service`)
_ai_service: AtlasIntelligenceService | None = None


def _resolve_docs_dir() -> Path:
    candidates = [
        Path("/app/docs"),
        Path(__file__).resolve().parents[4] / "docs",
        Path.cwd() / "docs",
    ]
    for p in candidates:
        if p.exists() and p.is_dir():
            return p
    return Path("docs")


def get_ai_service() -> AtlasIntelligenceService:
    global _ai_service
    if _ai_service is None:
        contracts_dir = resolve_contracts_dir(settings.contracts_dir)
        docs_dir = _resolve_docs_dir()
        _ai_service = AtlasIntelligenceService(
            openai_client=OpenAIResponsesClient(
                api_key=settings.openai_api_key,
                default_model=settings.openai_model,
                max_output_tokens=settings.openai_max_tokens_per_request,
            ),
            tool_registry=AtlasToolRegistry(contracts_dir=contracts_dir),
            doc_rag=DocumentKnowledgeBase(contracts_dir=contracts_dir, docs_dir=docs_dir),
        )
    return _ai_service


def set_ai_service(service: AtlasIntelligenceService | None) -> None:
    """Hook explícito para injeção de mock em testes automatizados."""
    global _ai_service
    _ai_service = service


class CreateConversationRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    territory_context: dict[str, Any] = Field(default_factory=dict)
    user_id: str = Field(default="anonymous", max_length=100)


class SendMessageRequest(BaseModel):
    message: str = Field(..., min_length=2, max_length=4000)
    territory_context: dict[str, Any] | None = None


class FeedbackRequest(BaseModel):
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=1000)


@router.get(
    "/tools",
    summary="Listar catálogo de ferramentas controladas da IA (read-only)",
    response_class=ORJSONResponse,
)
async def list_ai_tools() -> dict[str, Any]:
    contracts_dir = resolve_contracts_dir(settings.contracts_dir)
    tools = load_ai_tool_contracts(contracts_dir)
    return {
        "count": len(tools),
        "tools": tools,
        "correlation_id": get_correlation_id(),
    }


@router.post(
    "/conversations",
    summary="Iniciar nova conversa com o Atlas Intelligence",
    response_class=ORJSONResponse,
)
async def create_conversation(payload: CreateConversationRequest) -> dict[str, Any]:
    conv_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    persisted = False

    try:
        async with get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO atlas_meta.ai_conversations (
                    conversation_id, user_id, title, territory_context, created_at, updated_at
                ) VALUES ($1::uuid, $2, $3, $4::jsonb, $5, $5)
                """,
                conv_id,
                payload.user_id,
                payload.title or "Nova investigação territorial",
                json.dumps(payload.territory_context, ensure_ascii=False),
                now,
            )
            persisted = True
    except Exception as exc:
        logger.debug(f"Conversa criada em modo transitório (sem persistência DB): {exc}")

    return {
        "conversation_id": conv_id,
        "title": payload.title or "Nova investigação territorial",
        "territory_context": payload.territory_context,
        "persisted": persisted,
        "created_at": now.isoformat(),
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/conversations/{conversation_id}",
    summary="Consultar histórico de uma conversa",
    response_class=ORJSONResponse,
)
async def get_conversation(conversation_id: str) -> dict[str, Any]:
    try:
        async with get_connection() as conn:
            conv = await conn.fetchrow(
                """
                SELECT conversation_id::text, user_id, title, territory_context,
                       created_at, updated_at
                FROM atlas_meta.ai_conversations
                WHERE conversation_id::text = $1
                """,
                conversation_id,
            )
            if not conv:
                raise HTTPException(status_code=404, detail=f"Conversa '{conversation_id}' não encontrada")

            msgs = await conn.fetch(
                """
                SELECT message_id::text, role, content, structured_response,
                       tool_calls, evidence_verified, correlation_id, created_at
                FROM atlas_meta.ai_messages
                WHERE conversation_id::text = $1
                ORDER BY created_at ASC
                """,
                conversation_id,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao consultar conversa: {exc}")

    return {
        "conversation": dict(conv),
        "messages": [dict(m) for m in msgs],
        "correlation_id": get_correlation_id(),
    }


@router.post(
    "/conversations/{conversation_id}/messages",
    summary="Enviar pergunta ao Atlas Intelligence e receber resposta estruturada com evidências",
    response_class=ORJSONResponse,
)
async def post_conversation_message(
    conversation_id: str,
    payload: SendMessageRequest,
) -> dict[str, Any]:
    service = get_ai_service()
    cid = get_correlation_id()
    user_msg_id = str(uuid.uuid4())
    asst_msg_id = str(uuid.uuid4())

    history: list[dict[str, str]] = []
    territory_ctx: dict[str, Any] = dict(payload.territory_context or {})
    db_available = False

    # Carrega contexto/histórico se disponível no banco
    try:
        async with get_connection() as conn:
            conv = await conn.fetchrow(
                "SELECT territory_context FROM atlas_meta.ai_conversations WHERE conversation_id::text = $1",
                conversation_id,
            )
            if conv:
                db_available = True
                if not territory_ctx and conv["territory_context"]:
                    raw_ctx = conv["territory_context"]
                    territory_ctx = json.loads(raw_ctx) if isinstance(raw_ctx, str) else dict(raw_ctx)

                prev_msgs = await conn.fetch(
                    """
                    SELECT role, content FROM atlas_meta.ai_messages
                    WHERE conversation_id::text = $1
                    ORDER BY created_at DESC LIMIT 6
                    """,
                    conversation_id,
                )
                history = [{"role": r["role"], "content": r["content"]} for r in reversed(prev_msgs)]

                await conn.execute(
                    """
                    INSERT INTO atlas_meta.ai_messages (
                        message_id, conversation_id, role, content, correlation_id
                    ) VALUES ($1::uuid, $2::uuid, 'user', $3, $4)
                    """,
                    user_msg_id,
                    conversation_id,
                    payload.message,
                    cid,
                )
    except Exception as exc:
        logger.debug(f"Executando conversa sem leitura prévia no DB: {exc}")

    try:
        outcome = await service.ask(
            payload.message,
            territory_context=territory_ctx or None,
            history=history,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        metrics_registry.observe_ai("error", 0, 0.0)
        logger.error(f"[AtlasIntelligence] Falha na execução (cid={cid}): {exc}")
        raise HTTPException(status_code=502, detail=f"Erro ao processar resposta da IA: {exc}")

    metrics_registry.observe_ai(
        outcome.status,
        outcome.input_tokens + outcome.output_tokens,
        outcome.estimated_cost_usd,
    )

    # Persiste resposta do assistente e métricas de uso/custo
    if db_available:
        try:
            async with get_connection() as conn:
                await conn.execute(
                    """
                    INSERT INTO atlas_meta.ai_messages (
                        message_id, conversation_id, role, content,
                        structured_response, tool_calls, evidence_verified, correlation_id
                    ) VALUES ($1::uuid, $2::uuid, 'assistant', $3, $4::jsonb, $5::jsonb, $6, $7)
                    """,
                    asst_msg_id,
                    conversation_id,
                    outcome.structured_response.get("answer", ""),
                    json.dumps(outcome.structured_response, ensure_ascii=False, default=str),
                    json.dumps(outcome.tool_calls, ensure_ascii=False, default=str),
                    outcome.structured_response.get("evidence_verified", True),
                    cid,
                )
                await conn.execute(
                    """
                    INSERT INTO atlas_meta.ai_usage_logs (
                        usage_id, conversation_id, message_id, model,
                        input_tokens, output_tokens, total_tokens, estimated_cost_usd,
                        latency_ms, tool_calls_count, status, error_message, correlation_id
                    ) VALUES ($1::uuid, $2::uuid, $3::uuid, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                    """,
                    str(uuid.uuid4()),
                    conversation_id,
                    asst_msg_id,
                    outcome.model,
                    outcome.input_tokens,
                    outcome.output_tokens,
                    outcome.input_tokens + outcome.output_tokens,
                    outcome.estimated_cost_usd,
                    outcome.latency_ms,
                    len(outcome.tool_calls),
                    outcome.status,
                    outcome.error_message,
                    cid,
                )
                await conn.execute(
                    "UPDATE atlas_meta.ai_conversations SET updated_at = NOW() WHERE conversation_id::text = $1",
                    conversation_id,
                )
        except Exception as exc:
            logger.warning(f"Não foi possível persistir logs de IA no DB: {exc}")

    return {
        "conversation_id": conversation_id,
        "message_id": asst_msg_id,
        "status": outcome.status,
        "response": outcome.structured_response,
        "tool_calls": outcome.tool_calls,
        "usage": {
            "model": outcome.model,
            "input_tokens": outcome.input_tokens,
            "output_tokens": outcome.output_tokens,
            "total_tokens": outcome.input_tokens + outcome.output_tokens,
            "estimated_cost_usd": outcome.estimated_cost_usd,
            "latency_ms": outcome.latency_ms,
        },
        "correlation_id": cid,
    }


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/feedback",
    summary="Registrar feedback de qualidade sobre uma resposta da IA",
    response_class=ORJSONResponse,
)
async def submit_ai_feedback(
    conversation_id: str,
    message_id: str,
    payload: FeedbackRequest,
) -> dict[str, Any]:
    fb_id = str(uuid.uuid4())
    try:
        async with get_connection() as conn:
            await conn.execute(
                """
                INSERT INTO atlas_meta.ai_feedback (feedback_id, message_id, rating, comment)
                VALUES ($1::uuid, $2::uuid, $3, $4)
                """,
                fb_id,
                message_id,
                payload.rating,
                payload.comment,
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Erro ao gravar feedback: {exc}")

    return {
        "feedback_id": fb_id,
        "conversation_id": conversation_id,
        "message_id": message_id,
        "rating": payload.rating,
        "correlation_id": get_correlation_id(),
    }


@router.get(
    "/usage",
    summary="Estatísticas de consumo de tokens, custo estimado e latência da IA",
    response_class=ORJSONResponse,
)
async def get_ai_usage(
    days: int = Query(30, ge=1, le=365),
    _role: Role = require_role(Role.OPERATOR),
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "total_requests": 0,
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "total_tokens": 0,
        "estimated_cost_usd": 0.0,
        "avg_latency_ms": 0.0,
        "total_tool_calls": 0,
        "blocked_requests": 0,
    }
    by_model: list[dict[str, Any]] = []

    try:
        async with get_connection() as conn:
            row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*)::int AS total_requests,
                    COALESCE(SUM(input_tokens), 0)::bigint AS total_input_tokens,
                    COALESCE(SUM(output_tokens), 0)::bigint AS total_output_tokens,
                    COALESCE(SUM(total_tokens), 0)::bigint AS total_tokens,
                    COALESCE(SUM(estimated_cost_usd), 0)::float8 AS estimated_cost_usd,
                    ROUND(COALESCE(AVG(latency_ms), 0)::numeric, 1)::float8 AS avg_latency_ms,
                    COALESCE(SUM(tool_calls_count), 0)::bigint AS total_tool_calls,
                    COUNT(*) FILTER (WHERE status = 'blocked')::int AS blocked_requests
                FROM atlas_meta.ai_usage_logs
                WHERE created_at >= NOW() - ($1 || ' days')::interval
                """,
                str(days),
            )
            if row:
                summary = dict(row)

            m_rows = await conn.fetch(
                """
                SELECT model,
                       COUNT(*)::int AS requests,
                       COALESCE(SUM(total_tokens), 0)::bigint AS tokens,
                       COALESCE(SUM(estimated_cost_usd), 0)::float8 AS cost_usd
                FROM atlas_meta.ai_usage_logs
                WHERE created_at >= NOW() - ($1 || ' days')::interval
                GROUP BY model
                ORDER BY requests DESC
                """,
                str(days),
            )
            by_model = [dict(r) for r in m_rows]
    except Exception as exc:
        logger.debug(f"Tabela atlas_meta.ai_usage_logs ainda indisponível: {exc}")

    return {
        "window_days": days,
        "openai_configured": bool(settings.openai_api_key.strip()),
        "default_model": settings.openai_model,
        "summary": summary,
        "by_model": by_model,
        "correlation_id": get_correlation_id(),
    }
