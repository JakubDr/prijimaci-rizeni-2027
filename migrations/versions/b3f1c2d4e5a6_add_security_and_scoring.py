"""security tables, audit trail, api tokens, scoring config, versioning

Revision ID: b3f1c2d4e5a6
Revises: 8d42c1a6f901
Create Date: 2026-12-15
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "b3f1c2d4e5a6"
down_revision: str | Sequence[str] | None = "8d42c1a6f901"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _audit_append_only_guard() -> None:
    """Zakáže úpravy a mazání auditních záznamů přímo v databázi PostgreSQL."""
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prz_deny_audit_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $function$
        BEGIN
            RAISE EXCEPTION 'AuditEvent je append-only, UPDATE a DELETE nejsou povoleny.'
                USING ERRCODE = '45000';
        END;
        $function$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_events_append_only
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION prz_deny_audit_mutation();
        """
    )


def upgrade() -> None:
    with op.batch_alter_table("admission_applications") as batch_op:
        batch_op.add_column(
            sa.Column("version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.drop_constraint("ck_admission_applications_status", type_="check")
        batch_op.create_check_constraint(
            "ck_admission_applications_status",
            "status IN ('Podaná', 'Kontrola', 'Přijat/a', 'Nepřijat/a', 'Odvoláno')",
        )

    with op.batch_alter_table("exam_results") as batch_op:
        batch_op.add_column(
            sa.Column("total_points", sa.Integer(), nullable=False, server_default="0")
        )

    op.execute(
        "UPDATE exam_results SET total_points = czech_points + math_points + school_points"
    )

    op.create_table(
        "login_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=32), nullable=False),
        sa.Column("ip_address", sa.String(length=45), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_login_attempts_attempted_at"),
        "login_attempts",
        ["attempted_at"],
        unique=False,
    )
    op.create_index(
        "ix_login_attempts_username_attempted_at",
        "login_attempts",
        ["username", "attempted_at"],
        unique=False,
    )
    op.create_index(
        "ix_login_attempts_ip_attempted_at",
        "login_attempts",
        ["ip_address", "attempted_at"],
        unique=False,
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_username", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("entity", sa.String(length=40), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("action <> ''", name="ck_audit_events_action"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_audit_events_created_at"),
        "audit_events",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_audit_events_entity_entity_id",
        "audit_events",
        ["entity", "entity_id"],
        unique=False,
    )

    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("token_hash <> ''", name="ck_api_tokens_hash"),
        sa.CheckConstraint("name <> ''", name="ck_api_tokens_name"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
        sa.UniqueConstraint("token_hash"),
    )

    op.create_table(
        "scoring_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("czech_max", sa.Integer(), nullable=False),
        sa.Column("math_max", sa.Integer(), nullable=False),
        sa.Column("school_max", sa.Integer(), nullable=False),
        sa.Column("weight_czech", sa.Float(), nullable=False),
        sa.Column("weight_math", sa.Float(), nullable=False),
        sa.Column("weight_school", sa.Float(), nullable=False),
        sa.Column("min_total", sa.Float(), nullable=False),
        sa.Column("tie_breaker", sa.String(length=20), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("czech_max BETWEEN 1 AND 100", name="ck_scoring_config_czech_max"),
        sa.CheckConstraint("math_max BETWEEN 1 AND 100", name="ck_scoring_config_math_max"),
        sa.CheckConstraint("school_max BETWEEN 1 AND 50", name="ck_scoring_config_school_max"),
        sa.CheckConstraint(
            "weight_czech BETWEEN 0.1 AND 10", name="ck_scoring_config_weight_czech"
        ),
        sa.CheckConstraint(
            "weight_math BETWEEN 0.1 AND 10", name="ck_scoring_config_weight_math"
        ),
        sa.CheckConstraint(
            "weight_school BETWEEN 0.1 AND 10", name="ck_scoring_config_weight_school"
        ),
        sa.CheckConstraint("min_total BETWEEN 0 AND 500", name="ck_scoring_config_min_total"),
        sa.CheckConstraint(
            "tie_breaker IN ('submitted_at', 'application_number')",
            name="ck_scoring_config_tie_breaker",
        ),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    scoring = sa.table(
        "scoring_config",
        sa.column("id", sa.Integer),
        sa.column("czech_max", sa.Integer),
        sa.column("math_max", sa.Integer),
        sa.column("school_max", sa.Integer),
        sa.column("weight_czech", sa.Float),
        sa.column("weight_math", sa.Float),
        sa.column("weight_school", sa.Float),
        sa.column("min_total", sa.Float),
        sa.column("tie_breaker", sa.String),
        sa.column("updated_at", sa.DateTime),
    )
    op.bulk_insert(
        scoring,
        [
            {
                "id": 1,
                "czech_max": 50,
                "math_max": 50,
                "school_max": 20,
                "weight_czech": 1.0,
                "weight_math": 1.0,
                "weight_school": 1.0,
                "min_total": 0.0,
                "tie_breaker": "submitted_at",
                "updated_at": datetime(2026, 12, 15, tzinfo=UTC),
            }
        ],
    )

    _audit_append_only_guard()


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_events_append_only ON audit_events")
        op.execute("DROP FUNCTION IF EXISTS prz_deny_audit_mutation()")

    op.drop_table("scoring_config")
    op.drop_table("api_tokens")
    op.drop_index("ix_audit_events_entity_entity_id", table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_created_at"), table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_login_attempts_ip_attempted_at", table_name="login_attempts")
    op.drop_index("ix_login_attempts_username_attempted_at", table_name="login_attempts")
    op.drop_index(op.f("ix_login_attempts_attempted_at"), table_name="login_attempts")
    op.drop_table("login_attempts")

    with op.batch_alter_table("exam_results") as batch_op:
        batch_op.drop_column("total_points")

    with op.batch_alter_table("admission_applications") as batch_op:
        batch_op.drop_constraint("ck_admission_applications_status", type_="check")
        batch_op.create_check_constraint(
            "ck_admission_applications_status",
            "status IN ('Podaná', 'Kontrola', 'Přijat/a', 'Nepřijat/a')",
        )
        batch_op.drop_column("version")
