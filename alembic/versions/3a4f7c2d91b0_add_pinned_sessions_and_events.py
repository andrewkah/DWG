"""Add pinned sessions, execution events, and idempotency records.

Revision ID: 3a4f7c2d91b0
Revises: 2e6ef0df4ac0
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "3a4f7c2d91b0"
down_revision: str | Sequence[str] | None = "2e6ef0df4ac0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workflow_versions",
        sa.Column("external_id", sa.String(length=128), nullable=True),
    )
    op.execute("UPDATE workflow_versions SET external_id = id::text")
    op.alter_column("workflow_versions", "external_id", nullable=False)
    op.create_unique_constraint(
        "uq_workflow_versions_external_id",
        "workflow_versions",
        ["external_id"],
    )

    op.create_table(
        "sessions",
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("workflow_version_id", sa.String(length=128), nullable=False),
        sa.Column("current_state_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("collected_data", sa.JSON(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["workflow_version_id"],
            ["workflow_versions.external_id"],
        ),
        sa.PrimaryKeyConstraint("session_id"),
    )
    op.create_index("idx_sessions_workflow_version", "sessions", ["workflow_version_id"])
    op.create_index("idx_sessions_status", "sessions", ["status"])

    op.create_table(
        "execution_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.session_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_execution_events_session",
        "execution_events",
        ["session_id", "created_at"],
    )

    op.create_table(
        "idempotency_records",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("scope", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.JSON(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.session_id"]),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("idx_idempotency_expiry", "idempotency_records", ["expires_at"])

    op.drop_constraint("submissions_session_id_key", "submissions", type_="unique")
    op.alter_column(
        "submissions",
        "session_id",
        existing_type=sa.UUID(),
        type_=sa.String(length=255),
        postgresql_using="session_id::text",
        nullable=False,
    )
    op.create_foreign_key(
        "fk_submissions_session",
        "submissions",
        "sessions",
        ["session_id"],
        ["session_id"],
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    op.drop_constraint("fk_submissions_session", "submissions", type_="foreignkey")
    op.alter_column(
        "submissions",
        "session_id",
        existing_type=sa.String(length=255),
        type_=sa.UUID(),
        postgresql_using="session_id::uuid",
        nullable=False,
    )
    op.create_unique_constraint("submissions_session_id_key", "submissions", ["session_id"])

    op.drop_index("idx_idempotency_expiry", table_name="idempotency_records")
    op.drop_table("idempotency_records")
    op.drop_index("idx_execution_events_session", table_name="execution_events")
    op.drop_table("execution_events")
    op.drop_index("idx_sessions_status", table_name="sessions")
    op.drop_index("idx_sessions_workflow_version", table_name="sessions")
    op.drop_table("sessions")
    op.drop_constraint("uq_workflow_versions_external_id", "workflow_versions", type_="unique")
    op.drop_column("workflow_versions", "external_id")
