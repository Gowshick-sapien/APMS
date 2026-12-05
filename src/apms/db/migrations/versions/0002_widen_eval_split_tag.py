"""widen evaluation_reports split_tag column to 64 chars

Revision ID: 0002_widen_eval_split_tag
Revises: 0001_initial_schema
Create Date: 2026-12-05 09:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_widen_eval_split_tag"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("evaluation_reports") as batch_op:
        batch_op.alter_column(
            "split_tag",
            existing_type=sa.String(length=16),
            type_=sa.String(length=64),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("evaluation_reports") as batch_op:
        batch_op.alter_column(
            "split_tag",
            existing_type=sa.String(length=64),
            type_=sa.String(length=16),
            existing_nullable=False,
        )
