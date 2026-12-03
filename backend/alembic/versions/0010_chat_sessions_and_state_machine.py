"""add chat_sessions and chat_flow_states tables for isolated sessions and state machine

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_sessions",
        sa.Column("session_id", sa.String(120), primary_key=True),
        sa.Column("phone", sa.String(20), nullable=False, server_default=""),
        sa.Column("messages", sa.JSON(), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_chat_sessions_phone", "chat_sessions", ["phone"])
    op.create_index("ix_chat_sessions_last_activity_at", "chat_sessions", ["last_activity_at"])

    op.create_table(
        "chat_flow_states",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("chat_id", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False, server_default=""),
        sa.Column("flow_type", sa.String(24), nullable=False),
        sa.Column("state", sa.String(48), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="activo"),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("chat_id", "flow_type", name="uq_chat_flow_state_chat_flow"),
    )
    op.create_index("ix_chat_flow_states_chat_id", "chat_flow_states", ["chat_id"])
    op.create_index("ix_chat_flow_states_phone", "chat_flow_states", ["phone"])
    op.create_index("ix_chat_flow_states_flow_type", "chat_flow_states", ["flow_type"])
    op.create_index("ix_chat_flow_states_state", "chat_flow_states", ["state"])
    op.create_index("ix_chat_flow_states_status", "chat_flow_states", ["status"])
    op.create_index("ix_chat_flow_states_updated_at", "chat_flow_states", ["updated_at"])


def downgrade() -> None:
    op.drop_table("chat_flow_states")
    op.drop_table("chat_sessions")
