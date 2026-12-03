"""archived_at on runs

The dashboard could start runs and read them, and nothing could ever clear one away.
Deleting is the wrong default for that: a run costs real money and the findings are
what the money bought. So a run is archived first -- out of the list, still in the
database -- and deleted only from the archive, as a second, separate decision.

Revision ID: 8f2a1c6d4e70
Revises: 566689b1ac88
Create Date: 2026-12-02 11:10:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "8f2a1c6d4e70"
down_revision: Union[str, Sequence[str], None] = "566689b1ac88"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "runs", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_runs_archived_at", "runs", ["archived_at"])


def downgrade() -> None:
    # Everything archived becomes visible again, which is the right way round: a
    # downgrade should not be able to lose a run.
    op.drop_index("ix_runs_archived_at", table_name="runs")
    op.drop_column("runs", "archived_at")
