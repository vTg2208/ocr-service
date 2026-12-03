"Where local accounts receive their sign-in email."
from alembic import op
import sqlalchemy as sa
revision = '20261203_0022'
down_revision = '20261202_0021'
branch_labels = None
depends_on = None

def upgrade():
    op.add_column('account_credentials', sa.Column('email', sa.String(254), nullable=True))
    op.create_index('uq_account_credentials_email', 'account_credentials', ['email'], unique=True)

def downgrade():
    op.drop_index('uq_account_credentials_email', table_name='account_credentials')
    op.drop_column('account_credentials', 'email')
