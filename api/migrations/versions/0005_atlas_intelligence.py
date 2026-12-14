"""Cria tabelas de conversas, mensagens, auditoria de uso/custos e feedback do Atlas Intelligence (Sprint 5 / EP-11).

Revision ID: 0005_atlas_intelligence
Revises: 0004_atlas_analytics_indicators
Create Date: 2026-12-14
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0005_atlas_intelligence"
down_revision: Union[str, Sequence[str], None] = "0004_atlas_analytics_indicators"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS atlas_meta.ai_conversations (
            conversation_id    UUID PRIMARY KEY,
            user_id            TEXT NOT NULL DEFAULT 'anonymous',
            title              TEXT,
            territory_context  JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS atlas_meta.ai_messages (
            message_id           UUID PRIMARY KEY,
            conversation_id      UUID NOT NULL REFERENCES atlas_meta.ai_conversations (conversation_id) ON DELETE CASCADE,
            role                 TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
            content              TEXT NOT NULL,
            structured_response  JSONB,
            tool_calls           JSONB NOT NULL DEFAULT '[]'::jsonb,
            evidence_verified    BOOLEAN,
            correlation_id       TEXT,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS atlas_meta.ai_usage_logs (
            usage_id             UUID PRIMARY KEY,
            conversation_id      UUID REFERENCES atlas_meta.ai_conversations (conversation_id) ON DELETE SET NULL,
            message_id           UUID REFERENCES atlas_meta.ai_messages (message_id) ON DELETE SET NULL,
            model                TEXT NOT NULL,
            input_tokens         INTEGER NOT NULL DEFAULT 0,
            output_tokens        INTEGER NOT NULL DEFAULT 0,
            total_tokens         INTEGER NOT NULL DEFAULT 0,
            estimated_cost_usd   NUMERIC(10, 6) NOT NULL DEFAULT 0,
            latency_ms           INTEGER NOT NULL DEFAULT 0,
            tool_calls_count     INTEGER NOT NULL DEFAULT 0,
            status               TEXT NOT NULL DEFAULT 'success' CHECK (status IN ('success', 'error', 'blocked')),
            error_message        TEXT,
            correlation_id       TEXT,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE IF NOT EXISTS atlas_meta.ai_feedback (
            feedback_id          UUID PRIMARY KEY,
            message_id           UUID NOT NULL REFERENCES atlas_meta.ai_messages (message_id) ON DELETE CASCADE,
            rating               SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
            comment              TEXT,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS idx_ai_messages_conv_created
            ON atlas_meta.ai_messages (conversation_id, created_at ASC);
        CREATE INDEX IF NOT EXISTS idx_ai_usage_created
            ON atlas_meta.ai_usage_logs (created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ai_usage_conv
            ON atlas_meta.ai_usage_logs (conversation_id);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS atlas_meta.ai_feedback;
        DROP TABLE IF EXISTS atlas_meta.ai_usage_logs;
        DROP TABLE IF EXISTS atlas_meta.ai_messages;
        DROP TABLE IF EXISTS atlas_meta.ai_conversations;
        """
    )
