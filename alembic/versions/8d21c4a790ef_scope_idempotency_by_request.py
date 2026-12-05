"""Scope idempotency identities and fingerprint requests.

Revision ID: 8d21c4a790ef
Revises: 3a4f7c2d91b0
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8d21c4a790ef"
down_revision: str | Sequence[str] | None = "3a4f7c2d91b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("organizations", "updated_at", server_default=sa.text("now()"))
    op.alter_column("workflows", "updated_at", server_default=sa.text("now()"))
    op.alter_column(
        "idempotency_records",
        "scope",
        existing_type=sa.String(length=64),
        type_=sa.String(length=128),
        existing_nullable=False,
    )
    op.add_column(
        "idempotency_records",
        sa.Column("request_hash", sa.String(length=64), nullable=True),
    )
    op.execute(
        "UPDATE idempotency_records SET request_hash = repeat('0', 64), expires_at = now()"
    )
    op.alter_column("idempotency_records", "request_hash", nullable=False)
    op.drop_constraint("idempotency_records_pkey", "idempotency_records", type_="primary")
    op.create_primary_key(
        "idempotency_records_pkey",
        "idempotency_records",
        ["scope", "key"],
    )


def downgrade() -> None:
    op.drop_constraint("idempotency_records_pkey", "idempotency_records", type_="primary")
    op.create_primary_key("idempotency_records_pkey", "idempotency_records", ["key"])
    op.drop_column("idempotency_records", "request_hash")
    op.alter_column(
        "idempotency_records",
        "scope",
        existing_type=sa.String(length=128),
        type_=sa.String(length=64),
        existing_nullable=False,
    )
    op.alter_column("workflows", "updated_at", server_default=None)
    op.alter_column("organizations", "updated_at", server_default=None)
