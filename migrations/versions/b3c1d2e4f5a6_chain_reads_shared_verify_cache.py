"""chain reads: verify cache shared by every server instance

Revision ID: b3c1d2e4f5a6
Revises: a80fa43ed70b
Create Date: 2026-12-17 08:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b3c1d2e4f5a6'
down_revision = 'a80fa43ed70b'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('chain_reads',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('network', sa.String(length=20), nullable=False),
    sa.Column('contract_id', sa.String(length=56), nullable=False),
    sa.Column('chain_key', sa.String(length=140), nullable=False),
    sa.Column('record', sa.JSON(), nullable=True),
    sa.Column('read_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('network', 'contract_id', 'chain_key', name='uq_chain_read')
    )


def downgrade():
    op.drop_table('chain_reads')
