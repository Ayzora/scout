"""read_state on evidence, and a verifications table

Two additions, both about the same problem: a citation that looks stronger than it is.

``evidence.read_state`` records whether this session actually opened the page it
cites. A blind test against a Florida register produced six tier-1 citations the
agent never opened -- it took them from a search snippet after the register refused
the page -- and nothing downstream could tell them apart from pages it had read.

``verifications`` keeps the result of reopening every cited page and re-reading the
quote. That check already existed as a command; this is what lets the dashboard show
the number instead of asking people to take it on trust.

Revision ID: b31d7f9a2c84
Revises: 8f2a1c6d4e70
Create Date: 2026-12-03 14:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b31d7f9a2c84"
down_revision: Union[str, Sequence[str], None] = "8f2a1c6d4e70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Left null on existing rows rather than backfilled to "opened". The pages those
    # citations came from may or may not have been read, and the database does not
    # know which -- writing a value in would be inventing the answer this column
    # exists to record.
    op.add_column(
        "evidence", sa.Column("read_state", sa.String(length=16), nullable=True)
    )

    op.create_table(
        "verifications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("company_run_id", sa.Integer(), nullable=False),
        sa.Column("verbatim", sa.Integer(), nullable=True),
        sa.Column("paraphrase", sa.Integer(), nullable=True),
        sa.Column("not_found", sa.Integer(), nullable=True),
        sa.Column("no_quote", sa.Integer(), nullable=True),
        sa.Column("unreachable", sa.Integer(), nullable=True),
        sa.Column("accuracy", sa.Float(), nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("checks", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_run_id"], ["company_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_verifications_company_run_id", "verifications", ["company_run_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_verifications_company_run_id", table_name="verifications")
    op.drop_table("verifications")
    op.drop_column("evidence", "read_state")
