"""
api/database.py — Pool de conexões asyncpg nativo para a API FastAPI
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import asyncpg
from loguru import logger

from config import settings

# Pool asyncpg nativo (queries MVT, GeoJSON, analytics e governança)
_pool: asyncpg.Pool | None = None


async def init_db(max_attempts: int = 5, retry_delay: float = 2.0) -> None:
    """Inicializa pool asyncpg com retry para falhas transitórias de inicialização."""
    global _pool

    logger.info("Inicializando pool de conexões PostgreSQL (asyncpg)...")

    dsn = settings.database_url.replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            _pool = await asyncpg.create_pool(
                dsn=dsn,
                min_size=settings.db_pool_min_size,
                max_size=settings.db_pool_max_size,
                max_inactive_connection_lifetime=settings.db_pool_max_inactive_connection_lifetime,
                command_timeout=30.0,
            )
            logger.success("Pool PostgreSQL inicializado.")
            return
        except (OSError, asyncpg.PostgresError) as exc:
            last_exc = exc
            if attempt >= max_attempts:
                break
            wait_s = retry_delay * attempt
            logger.warning(
                f"Falha ao conectar no PostgreSQL (tentativa {attempt}/{max_attempts}): {exc}. "
                f"Tentando novamente em {wait_s:.1f}s..."
            )
            await asyncio.sleep(wait_s)

    assert last_exc is not None
    raise last_exc


async def close_db() -> None:
    """Fecha o pool de conexões."""
    global _pool
    if _pool:
        await _pool.close()
        _pool = None
        logger.info("Pool asyncpg fechado.")


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Pool não inicializado. Chame init_db() primeiro.")
    return _pool


@asynccontextmanager
async def get_connection() -> AsyncGenerator[asyncpg.Connection, None]:
    """Context manager para uma conexão asyncpg do pool."""
    pool = get_pool()
    async with pool.acquire() as conn:
        yield conn
