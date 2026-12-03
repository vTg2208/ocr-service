"""IoT field sensors and their readings."""
from alembic import op
import sqlalchemy as sa

revision = '20261202_0020'
down_revision = '20261114_0019'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'sensor_devices',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('device_code', sa.String(64), nullable=False),
        sa.Column('display_name', sa.String(200), nullable=False),
        sa.Column('sensor_kind', sa.String(40), nullable=False),
        sa.Column('village_id', sa.Uuid(), sa.ForeignKey('fra_village_profiles.id')),
        sa.Column('claim_id', sa.Uuid(), sa.ForeignKey('fra_claims.id')),
        sa.Column('longitude', sa.Float()),
        sa.Column('latitude', sa.Float()),
        sa.Column('token_hash', sa.String(64), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.Column('synthetic', sa.Boolean(), nullable=False),
        sa.Column('provenance_json', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Uuid(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "sensor_kind IN ('soil_moisture','soil_health','water_quality','groundwater_level','rainfall','weather')",
            name='ck_sensor_devices_kind',
        ),
        sa.UniqueConstraint('device_code', name='uq_sensor_devices_code'),
    )
    op.create_table(
        'sensor_readings',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('device_id', sa.Uuid(), sa.ForeignKey('sensor_devices.id'), nullable=False),
        sa.Column('metric', sa.String(64), nullable=False),
        sa.Column('value', sa.Float(), nullable=False),
        sa.Column('unit', sa.String(32), nullable=False),
        sa.Column('measured_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('quality_flag', sa.String(32), nullable=False),
        sa.Column('idempotency_key', sa.String(128), nullable=False),
        sa.UniqueConstraint('device_id', 'idempotency_key', name='uq_sensor_readings_idempotency'),
    )
    op.create_index('ix_sensor_readings_device_measured', 'sensor_readings', ['device_id', 'measured_at'])


def downgrade():
    op.drop_index('ix_sensor_readings_device_measured', table_name='sensor_readings')
    op.drop_table('sensor_readings')
    op.drop_table('sensor_devices')
