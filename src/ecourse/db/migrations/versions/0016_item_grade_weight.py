"""store the grade weight that eeclass shows on homework and quiz pages"""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    tables = inspector.get_table_names()
    if "learning_items" not in tables:
        return
    columns = {column["name"] for column in inspector.get_columns("learning_items")}
    if "grade_weight" in columns:
        return
    op.add_column("learning_items", sa.Column("grade_weight", sa.Float(), nullable=True))
    if "status_checked_at" in columns and {"course_sources", "platform_connections"} <= set(tables):
        # Graded and old work is normally not read again, so it would never get a weight.
        # Forgetting the last check makes the next sync open each eeclass page once more.
        connection.execute(sa.text(
            "UPDATE learning_items SET status_checked_at = NULL WHERE kind IN ('assignment', 'quiz') AND source_course_id IN ("
            "SELECT course_sources.id FROM course_sources JOIN platform_connections "
            "ON platform_connections.id = course_sources.connection_id WHERE platform_connections.platform = 'eeclass')"
        ))


def downgrade():
    # Not a batch rebuild: dropping learning_items would cascade to item_preferences on SQLite.
    op.drop_column("learning_items", "grade_weight")
