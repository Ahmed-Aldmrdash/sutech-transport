"""Paste-in for Ali's single initial migration (PDF Backend-Tasks p2: one real migration with all tables).

Not a standalone revision: revision ids and down_revision belong to Ali's migration, so none are set here.
Inside upgrade():
"""
# --- upgrade() ---
op.create_table(
    "assistant_rate_events",
    sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
    sa.Column("student_id", sa.Uuid(), nullable=False),  # no FK on purpose: one row per admitted request
    sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False,
              server_default=sa.text("clock_timestamp()")),
)
op.create_index("ix_assistant_rate_events_student_time", "assistant_rate_events",
                ["student_id", "requested_at"])

# --- downgrade() ---
op.drop_index("ix_assistant_rate_events_student_time", table_name="assistant_rate_events")
op.drop_table("assistant_rate_events")
