"""widen exam point boundaries to match scoring configuration

Revision ID: e8a3c5d7b9f1
Revises: d7e9f1a2b3c4
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e8a3c5d7b9f1"
down_revision: str | Sequence[str] | None = "d7e9f1a2b3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("exam_results") as batch_op:
        batch_op.drop_constraint("ck_exam_results_czech_points", type_="check")
        batch_op.drop_constraint("ck_exam_results_math_points", type_="check")
        batch_op.drop_constraint("ck_exam_results_school_points", type_="check")
        batch_op.create_check_constraint(
            "ck_exam_results_czech_points", "czech_points BETWEEN 0 AND 100"
        )
        batch_op.create_check_constraint(
            "ck_exam_results_math_points", "math_points BETWEEN 0 AND 100"
        )
        batch_op.create_check_constraint(
            "ck_exam_results_school_points", "school_points BETWEEN 0 AND 50"
        )


def downgrade() -> None:
    with op.batch_alter_table("exam_results") as batch_op:
        batch_op.drop_constraint("ck_exam_results_czech_points", type_="check")
        batch_op.drop_constraint("ck_exam_results_math_points", type_="check")
        batch_op.drop_constraint("ck_exam_results_school_points", type_="check")
        batch_op.create_check_constraint(
            "ck_exam_results_czech_points", "czech_points BETWEEN 0 AND 50"
        )
        batch_op.create_check_constraint(
            "ck_exam_results_math_points", "math_points BETWEEN 0 AND 50"
        )
        batch_op.create_check_constraint(
            "ck_exam_results_school_points", "school_points BETWEEN 0 AND 20"
        )
