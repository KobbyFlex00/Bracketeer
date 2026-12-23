"""woogles username and fetched ratings on players

Revision ID: c4d5e6f7a8b9
Revises: b3c1d2e4f5a6
Create Date: 2026-12-23 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4d5e6f7a8b9'
down_revision = 'b3c1d2e4f5a6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('players') as batch_op:
        batch_op.add_column(sa.Column('woogles_username', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('woogles_ratings', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('woogles_fetched_at', sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table('players') as batch_op:
        batch_op.drop_column('woogles_fetched_at')
        batch_op.drop_column('woogles_ratings')
        batch_op.drop_column('woogles_username')
