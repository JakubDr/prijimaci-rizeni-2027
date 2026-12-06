"""add exam scoring, admitted program and demonstration programs

Revision ID: 8d42c1a6f901
Revises: 5c8e21b3a7d4
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8d42c1a6f901"
down_revision: str | Sequence[str] | None = "5c8e21b3a7d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DEMO_PROGRAMS = [
    {
        "code": "IT-27",
        "name": "Informační technologie",
        "description": "Demonstrační obor – programování, počítačové sítě a správa systémů.",
        "capacity": 30,
        "is_active": True,
    },
    {
        "code": "GD-27",
        "name": "Grafický design",
        "description": "Demonstrační obor – grafika, typografie a vizuální komunikace.",
        "capacity": 24,
        "is_active": True,
    },
    {
        "code": "MT-27",
        "name": "Multimediální tvorba",
        "description": "Demonstrační obor – fotografie, video a digitální média.",
        "capacity": 20,
        "is_active": True,
    },
    {
        "code": "EP-27",
        "name": "Ekonomika a podnikání",
        "description": "Demonstrační obor – ekonomika, účetnictví a podnikatelské základy.",
        "capacity": 26,
        "is_active": True,
    },
    {
        "code": "EL-27",
        "name": "Elektrotechnika",
        "description": "Demonstrační obor – elektronika, automatizace a technická praxe.",
        "capacity": 22,
        "is_active": True,
    },
]


def upgrade() -> None:
    with op.batch_alter_table("admission_applications") as batch_op:
        batch_op.add_column(sa.Column("admitted_program_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_admission_applications_admitted_program_id_study_programs",
            "study_programs",
            ["admitted_program_id"],
            ["id"],
            ondelete="SET NULL",
        )

    op.create_table(
        "exam_results",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("czech_points", sa.Integer(), nullable=False),
        sa.Column("math_points", sa.Integer(), nullable=False),
        sa.Column("school_points", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scored_by_user_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "czech_points BETWEEN 0 AND 50", name="ck_exam_results_czech_points"
        ),
        sa.CheckConstraint(
            "math_points BETWEEN 0 AND 50", name="ck_exam_results_math_points"
        ),
        sa.CheckConstraint(
            "school_points BETWEEN 0 AND 20", name="ck_exam_results_school_points"
        ),
        sa.ForeignKeyConstraint(
            ["application_id"], ["admission_applications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["scored_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("application_id"),
    )

    programs = sa.table(
        "study_programs",
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("description", sa.String),
        sa.column("capacity", sa.Integer),
        sa.column("is_active", sa.Boolean),
    )
    bind = op.get_bind()
    existing_codes = set(
        bind.execute(sa.select(programs.c.code)).scalars().all()
    )
    missing_programs = [
        item for item in DEMO_PROGRAMS if item["code"] not in existing_codes
    ]
    if missing_programs:
        op.bulk_insert(programs, missing_programs)


def downgrade() -> None:
    op.drop_table("exam_results")
    with op.batch_alter_table("admission_applications") as batch_op:
        batch_op.drop_constraint(
            "fk_admission_applications_admitted_program_id_study_programs",
            type_="foreignkey",
        )
        batch_op.drop_column("admitted_program_id")
    # Ukázkové obory záměrně nemažeme: některý z těchto kódů mohl existovat
    # ještě před migrací nebo na něj už mohou odkazovat přihlášky.
