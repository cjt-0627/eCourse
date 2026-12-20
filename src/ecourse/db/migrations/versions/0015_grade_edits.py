"""let owners change grades and add their own items, not only weights"""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

OLD = sa.table(
    "grade_weights", sa.column("id"), sa.column("owner_id"), sa.column("source_course_id"),
    sa.column("item_key"), sa.column("weight"), sa.column("updated_at", sa.DateTime(timezone=True)),
)
NEW = sa.table(
    "grade_edits", sa.column("id"), sa.column("owner_id"), sa.column("source_course_id"),
    sa.column("item_key"), sa.column("weight"),
    sa.column("created_at", sa.DateTime(timezone=True)), sa.column("updated_at", sa.DateTime(timezone=True)),
)


def upgrade():
    connection = op.get_bind()
    tables = sa.inspect(connection).get_table_names()
    if "grade_edits" not in tables:
        op.create_table(
            "grade_edits",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("owner_id", sa.String(length=36), sa.ForeignKey("owners.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_course_id", sa.String(length=36), sa.ForeignKey("course_sources.id", ondelete="CASCADE"), nullable=False),
            sa.Column("item_key", sa.String(length=560), nullable=False),
            sa.Column("name", sa.String(length=100)),
            sa.Column("weight", sa.Float()),
            sa.Column("grade_text", sa.String(length=80)),
            sa.Column("school_grade_text", sa.Text()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("source_course_id", "item_key"),
        )
        op.create_index("ix_grade_edits_owner_id", "grade_edits", ["owner_id"])
    if "grade_weights" not in tables:
        return
    copied = set()
    for row in connection.execute(sa.select(OLD).order_by(OLD.c.updated_at.desc())).mappings().all():
        # Names are now compared without upper/lower case, so "Midterm" and "midterm" share a key.
        occurrence, _, name = row["item_key"].partition(":")
        item_key = f"{occurrence}:{' '.join(name.split()).casefold()}"
        if (row["source_course_id"], item_key) in copied:
            continue
        copied.add((row["source_course_id"], item_key))
        connection.execute(sa.insert(NEW).values(
            id=row["id"], owner_id=row["owner_id"], source_course_id=row["source_course_id"], item_key=item_key,
            weight=row["weight"], created_at=row["updated_at"], updated_at=row["updated_at"],
        ))
    op.drop_table("grade_weights")


def downgrade():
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
    columns = ["id", "owner_id", "source_course_id", "item_key", "weight", "updated_at"]
    weights = sa.select(*(NEW.c[column] for column in columns)).where(NEW.c.weight.is_not(None), sa.column("name").is_(None))
    op.get_bind().execute(sa.insert(OLD).from_select(columns, weights))
    op.drop_table("grade_edits")
