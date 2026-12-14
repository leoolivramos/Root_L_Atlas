"""
api/app/infrastructure/observability.py
=======================================
Logging estruturado e propagação de X-Correlation-ID entre API, consultas e pipelines.
"""
from __future__ import annotations

import contextvars
import sys
import uuid
from typing import Callable

from fastapi import Request, Response
from loguru import logger
from starlette.middleware.base import BaseHTTPMiddleware

CORRELATION_ID_HEADER = "X-Correlation-ID"

_correlation_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id", default="-"
)


def get_correlation_id() -> str:
    """Retorna o correlation_id ativo na requisição/tarefa atual."""
    return _correlation_id_ctx.get()


def configure_logging(level: str = "INFO", log_format: str = "text") -> None:
    """Configura loguru com suporte a logs estruturados JSON e correlation_id."""
    logger.remove()

    def _patcher(record: dict) -> None:
        record["extra"].setdefault("correlation_id", get_correlation_id())

    logger.configure(patcher=_patcher)

    if log_format.strip().lower() == "json":
        logger.add(sys.stderr, level=level.upper(), serialize=True)
    else:
        logger.add(
            sys.stderr,
            level=level.upper(),
            format=(
                "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
                "<level>{level: <8}</level> | "
                "cid=<cyan>{extra[correlation_id]}</cyan> | "
                "{name}:{function}:{line} - <level>{message}</level>"
            ),
        )


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Lê ou gera X-Correlation-ID por requisição e injeta na resposta e nos logs."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        incoming = request.headers.get(CORRELATION_ID_HEADER, "").strip()
        correlation_id = incoming if incoming and len(incoming) <= 128 else str(uuid.uuid4())
        token = _correlation_id_ctx.set(correlation_id)
        request.state.correlation_id = correlation_id
        try:
            response = await call_next(request)
            response.headers[CORRELATION_ID_HEADER] = correlation_id
            return response
        finally:
            _correlation_id_ctx.reset(token)
