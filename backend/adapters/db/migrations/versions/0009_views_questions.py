"""report/Ask views (confirmed, non-personal fields only) and the questions log

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

J = "json_extract(b.fields_json, '$.{}')"

VIEWS = {
    "v_bills": """
        SELECT b.id AS bill_id, b.doc_type, b.vendor, b.platform, b.bill_no, b.gstin,
               b.bill_date, strftime('%Y-%m', b.bill_date) AS bill_month,
               b.subtotal AS subtotal_paise, b.fees AS fees_paise, b.tax AS tax_paise,
               b.discount AS discount_paise, b.total AS total_paise,
               (SELECT COUNT(*) FROM checks c WHERE c.document_id = b.document_id
                  AND c.result = 'fail' AND c.dismissed = 0) AS open_problems
        FROM bills b""",
    "v_fees": f"""
        SELECT b.id AS bill_id, b.platform, b.vendor, b.bill_date,
               strftime('%Y-%m', b.bill_date) AS bill_month,
               {J.format('packaging_fee')} AS packaging_paise,
               {J.format('delivery_fee')} AS delivery_fee_paise,
               {J.format('delivery_fee_gst')} AS delivery_fee_gst_paise,
               {J.format('platform_fee')} AS platform_fee_paise,
               {J.format('platform_fee_gst')} AS platform_fee_gst_paise,
               (SELECT COALESCE(SUM(json_extract(e.value, '$.amount')), 0)
                  FROM json_each(b.fields_json, '$.extra_charges') e) AS extra_charges_paise,
               {J.format('food_gst')} AS food_gst_paise
        FROM bills b WHERE b.doc_type = 'food_delivery'""",
    "v_tax": f"""
        SELECT b.id AS bill_id, b.doc_type, b.vendor, b.gstin, b.bill_no, b.bill_date,
               strftime('%Y-%m', b.bill_date) AS bill_month,
               b.subtotal AS taxable_paise,
               COALESCE({J.format('cgst')}, 0) AS cgst_paise,
               COALESCE({J.format('sgst')}, 0) AS sgst_paise,
               COALESCE({J.format('igst')}, 0) AS igst_paise,
               b.tax AS gst_paise
        FROM bills b""",
    "v_vendors": """
        SELECT b.vendor, b.doc_type, MAX(b.gstin) AS gstin, COUNT(*) AS bills,
               SUM(b.total) AS total_paise, CAST(ROUND(AVG(b.total)) AS INTEGER) AS avg_paise,
               SUM(b.tax) AS tax_paise, MIN(b.bill_date) AS first_date, MAX(b.bill_date) AS last_date
        FROM bills b GROUP BY b.vendor, b.doc_type""",
    "v_issues": """
        SELECT b.id AS bill_id, b.vendor, b.platform, b.bill_no, b.bill_date,
               strftime('%Y-%m', b.bill_date) AS bill_month, c.rule_id, c.result, c.message,
               CASE WHEN c.dismissed = 1 THEN 'resolved' ELSE 'open' END AS status
        FROM checks c JOIN bills b ON b.document_id = c.document_id
        WHERE c.result IN ('warn', 'fail')""",
}


def upgrade() -> None:
    for name, sql in VIEWS.items():
        op.execute(f"CREATE VIEW {name} AS {sql}")
    op.create_table(
        "questions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("resolved", sa.Text(), nullable=False),
        sa.Column("route", sa.String(16), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("feedback", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("questions")
    for name in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {name}")
