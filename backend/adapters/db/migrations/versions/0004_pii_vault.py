"""pii_vault; page text now stored encrypted

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pii_vault",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id",
            sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("placeholder", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("document_id", "placeholder", name="uq_pii_vault_doc_placeholder"),
    )
    op.create_index("ix_pii_vault_document_id", "pii_vault", ["document_id"])
    # Pages read before encryption existed hold plaintext: drop them and queue those
    # bills to be read again, so no raw text stays in clear.
    op.execute(
        "UPDATE jobs SET step = 'read', status = 'queued', attempts = 0 "
        "WHERE document_id IN (SELECT DISTINCT document_id FROM pages)"
    )
    op.execute("UPDATE documents SET status = 'queued' WHERE id IN (SELECT document_id FROM pages)")
    op.execute("DELETE FROM pages")


def downgrade() -> None:
    op.drop_index("ix_pii_vault_document_id", "pii_vault")
    op.drop_table("pii_vault")
