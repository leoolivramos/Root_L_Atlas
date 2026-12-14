"""Baseline do schema atlas (v1 existente via infra/postgres/init.sql).

Revision ID: 0001_baseline_atlas
Revises:
Create Date: 2026-12-14
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0001_baseline_atlas"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Garante schemas fundamentais sem alterar tabelas legadas já criadas pelo init.sql
    op.execute("CREATE SCHEMA IF NOT EXISTS atlas;")
    op.execute("CREATE SCHEMA IF NOT EXISTS atlas_meta;")


def downgrade() -> None:
    # Baseline não remove o schema atlas para evitar perda acidental de dados legados
    pass
