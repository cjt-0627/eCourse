"""store the grade weights an owner fills in for a course"""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    if "grade_weights" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "grade_weights",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("owner_id", sa.String(length=36), sa.ForeignKey("owners.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_course_id", sa.String(length=36), sa.ForeignKey("course_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_key", sa.String(length=560), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_course_id", "item_key"),
    )
    op.create_index("ix_grade_weights_owner_id", "grade_weights", ["owner_id"])


def downgrade():
    op.drop_table("grade_weights")
