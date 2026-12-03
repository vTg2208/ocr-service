"""Jurisdiction-scoped reviewer access."""
from alembic import op
import sqlalchemy as sa

revision = '20261202_0021'
down_revision = '20261202_0020'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'user_jurisdictions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('user_id', sa.Uuid(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('district', sa.String(255), nullable=False),
        sa.Column('block', sa.String(255)),
        sa.Column('department', sa.String(64)),
        sa.Column('granted_by', sa.Uuid(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('user_id', 'district', 'block', name='uq_user_jurisdictions_area'),
    )
    op.create_index('ix_user_jurisdictions_user_id', 'user_jurisdictions', ['user_id'])


def downgrade():
    op.drop_index('ix_user_jurisdictions_user_id', table_name='user_jurisdictions')
    op.drop_table('user_jurisdictions')
