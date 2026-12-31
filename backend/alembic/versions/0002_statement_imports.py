"""statement imports

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "statement_imports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("user_id", "file_hash", name="uq_statement_imports_user_file"),
    )
    op.add_column(
        "transactions",
        sa.Column(
            "import_id",
            sa.Integer(),
            sa.ForeignKey(
                "statement_imports.id", name="fk_transactions_import_id", ondelete="CASCADE"
            ),
            nullable=True,
        ),
    )
    op.create_index("ix_transactions_import_id", "transactions", ["import_id"])
    op.add_column(
        "transactions",
        sa.Column("time_known", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("transactions", "time_known")
    op.drop_index("ix_transactions_import_id", table_name="transactions")
    op.drop_column("transactions", "import_id")
    op.drop_table("statement_imports")
