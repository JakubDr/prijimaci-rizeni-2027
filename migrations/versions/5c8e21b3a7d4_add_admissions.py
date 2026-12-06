"""add study programs and admission applications

Revision ID: 5c8e21b3a7d4
Revises: a91f4b65d2c8
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c8e21b3a7d4"
down_revision: str | Sequence[str] | None = "a91f4b65d2c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "study_programs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("capacity > 0", name="ck_study_programs_positive_capacity"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "admission_applications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("application_number", sa.String(length=24), nullable=False),
        sa.Column("school_year", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("admin_note", sa.String(length=1000), nullable=True),
        sa.CheckConstraint(
            "status IN ('Podaná', 'Kontrola', 'Přijat/a', 'Nepřijat/a')",
            name="ck_admission_applications_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("application_number"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_table(
        "application_choices",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("program_id", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.CheckConstraint("priority IN (1, 2)", name="ck_application_choices_priority"),
        sa.ForeignKeyConstraint(
            ["application_id"], ["admission_applications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["program_id"], ["study_programs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("application_id", "priority", name="uq_application_choices_priority"),
        sa.UniqueConstraint("application_id", "program_id", name="uq_application_choices_program"),
    )
    op.create_index(
        op.f("ix_application_choices_application_id"),
        "application_choices",
        ["application_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_application_choices_program_id"),
        "application_choices",
        ["program_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_application_choices_program_id"), table_name="application_choices")
    op.drop_index(op.f("ix_application_choices_application_id"), table_name="application_choices")
    op.drop_table("application_choices")
    op.drop_table("admission_applications")
    op.drop_table("study_programs")
